from __future__ import annotations

import json
import re
from decimal import Decimal
from typing import Annotated, Any, TypedDict

import sqlglot
from sqlglot import exp
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import tool
from langchain_openai import ChatOpenAI
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.prebuilt import ToolNode, tools_condition
from sqlalchemy import text

from config import settings
from core.db import engine_for
from core.vector_store import similarity_search

BLOCKED_TOKENS = re.compile(r"\b(insert|update|delete|merge|drop|alter|create|truncate|exec(?:ute)?|grant|revoke|deny|backup|restore|into|openrowset)\b", re.IGNORECASE)
OPEN_DOC_PATTERN = re.compile(r"(?:打开|查看|open)\s*[:：]?\s*([A-Za-z0-9][A-Za-z0-9_./-]*)", re.IGNORECASE)
BUSINESS_TABLES = {"ocean_job", "air_job", "invoice"}
COMPANY_PARAM = "company_code"
# Default business filters appended server-side to every reviewed business table.
DEFAULT_FILTERS = {
    "ocean_job": ["status <> '04CAN'", "job_type = '01BOOK'"],
    "air_job": ["status <> '04CAN'", "job_type = 'HAWB'"],
    "invoice": ["status <> 'VOID'"],
}
# Document lookup only excludes cancelled jobs; job_type is not restricted.
OPEN_DOCUMENT_FILTERS = {
    "ocean_job": ["status <> '04CAN'"],
    "air_job": ["status <> '04CAN'"],
    "invoice": ["status <> 'VOID'"],
}


def _row_limit() -> int:
    """Execution-layer row cap, driven by SQL_QUERY_LIMIT."""
    return max(1, settings.sql_query_limit)



def schema_context(question: str) -> str:
    """Use Qdrant only after its local schema index has been explicitly enabled."""
    if settings.enable_schema_rag:
        try:
            docs = similarity_search(question, k=4, collection=settings.qdrant_schema_collection)
            if docs:
                return "\n\n".join(doc.page_content for doc in docs)
        except Exception:
            # An unavailable Hugging Face download must not block SQL queries.
            pass
    return (settings.project_root / "data" / "database_schema.md").read_text(encoding="utf-8")


def _is_company_placeholder(node: Any) -> bool:
    return isinstance(node, (exp.Placeholder, exp.Parameter)) and str(node.this).lower() == COMPANY_PARAM


def _is_company_column(node: Any) -> bool:
    return isinstance(node, exp.Column) and node.name.lower() == "create_company"


def _and_conjuncts(node: Any):
    """Yield the top-level AND operands of a WHERE expression.

    Conditions nested under OR are deliberately not yielded: a company filter
    that only appears in one OR branch does not constrain the whole result set.
    """
    while isinstance(node, exp.Paren):
        node = node.this
    if isinstance(node, exp.And):
        yield from _and_conjuncts(node.this)
        yield from _and_conjuncts(node.expression)
    elif node is not None:
        yield node


def _company_conditions(where: Any) -> tuple[set[str], bool]:
    """Return (table aliases qualified with a company filter, has unqualified filter)."""
    aliases: set[str] = set()
    unqualified = False
    if where is None:
        return aliases, unqualified
    for condition in _and_conjuncts(where.this):
        if not isinstance(condition, exp.EQ):
            continue
        left, right = condition.this, condition.expression
        if _is_company_placeholder(left) and _is_company_column(right):
            column = right
        elif _is_company_placeholder(right) and _is_company_column(left):
            column = left
        else:
            continue
        if column.table:
            aliases.add(column.table.lower())
        else:
            unqualified = True
    return aliases, unqualified


def _direct_tables(select: exp.Select) -> list[exp.Table]:
    """Tables named directly in this SELECT's FROM/JOIN, not in nested subqueries."""
    tables: list[exp.Table] = []
    from_clause = select.args.get("from")
    if from_clause is not None and isinstance(from_clause.this, exp.Table):
        tables.append(from_clause.this)
    for join in select.args.get("joins") or []:
        if isinstance(join.this, exp.Table):
            tables.append(join.this)
    return tables


def apply_default_filters(sql: str, filters: dict[str, list[str]] = DEFAULT_FILTERS) -> str:
    """Append the default business filters to every scope that reads a business table.

    Cancelled/void rows must never leak into statistics, so the conditions are
    injected on the AST instead of relying on the prompt alone. Columns are
    qualified with the table alias to stay unambiguous in joins.
    """
    expression = sqlglot.parse_one(sql, read="tsql")
    injected = False
    for select in expression.find_all(exp.Select):
        conditions: list[exp.Expression] = []
        for table in _direct_tables(select):
            rules = filters.get(table.name.lower())
            if not rules:
                continue
            alias = table.alias_or_name
            conditions.extend(exp.condition(f"{alias}.{rule}", dialect="tsql") for rule in rules)
        if not conditions:
            continue
        injected = True
        combined = conditions[0]
        for condition in conditions[1:]:
            combined = exp.And(this=combined, expression=condition)
        where = select.args.get("where")
        if where is None:
            select.set("where", exp.Where(this=combined))
        else:
            select.set("where", exp.Where(this=exp.And(this=where.this, expression=combined)))
    return expression.sql(dialect="tsql") if injected else sql


def _validate_company_isolation(expression: exp.Expression) -> None:
    """Every SELECT scope that reads a business table must filter by company.

    The check works on the AST so a company literal, a string containing the
    filter text, a filter in an unrelated subquery, or a filter in only one OR
    branch cannot satisfy it.
    """
    checked_scopes = 0
    for select in expression.find_all(exp.Select):
        tables = _direct_tables(select)
        business = [table for table in tables if table.name.lower() in BUSINESS_TABLES]
        if not business:
            continue
        checked_scopes += 1
        aliases, unqualified = _company_conditions(select.args.get("where"))
        if len(tables) == 1:
            covered = unqualified or business[0].alias_or_name.lower() in aliases
        else:
            # With several tables in scope the filter must name the alias, so one
            # company condition cannot be reused to cover a joined business table.
            covered = all(table.alias_or_name.lower() in aliases for table in business)
        if not covered:
            raise ValueError("SQL 必须在每个查询 ocean_job/air_job/invoice 的 WHERE 中以 create_company = :company_code 限制当前登录公司")
    if checked_scopes == 0:
        raise ValueError("SQL 必须包含 create_company = :company_code，以限制为当前登录公司")


def validate_tsql(sql: str) -> str:
    normalized = sql.strip().rstrip(";")
    if not normalized or ";" in normalized or "--" in normalized or "/*" in normalized:
        raise ValueError("仅允许一条无注释的 SQL 语句")
    if BLOCKED_TOKENS.search(normalized):
        raise ValueError("只允许只读 SELECT / CTE 查询")
    try:
        expression = sqlglot.parse_one(normalized, read="tsql")
    except Exception as exc:
        raise ValueError(f"不是有效的 T-SQL: {exc}") from exc
    if expression.find(sqlglot.exp.Select) is None:
        raise ValueError("仅允许 SELECT 或以 WITH 开头的只读查询")
    _validate_company_isolation(expression)
    return normalized


def execute_tsql(sql: str, company_code: str, *, filters: dict[str, list[str]] = DEFAULT_FILTERS, domain: str | None = None) -> dict[str, Any]:
    safe_sql = apply_default_filters(validate_tsql(sql), filters)
    limit = _row_limit()
    engine = engine_for(domain)
    with engine.connect() as connection:
        # company_code is supplied by the authenticated caller, never by the LLM.
        result = connection.execute(text(safe_sql), {"company_code": company_code})
        columns = list(result.keys())
        rows = [dict(row) for row in result.mappings().fetchmany(limit)]
    return {"sql": safe_sql, "columns": columns, "rows": rows, "truncated": len(rows) == limit}


def build_open_document_sql(doc_no: str) -> str:
    """Fixed UNION ALL template used to open a document across ocean/air/invoice."""
    doc = doc_no.replace("'", "''")
    return f"""SELECT TOP 20 '' AS invoice_no, '' AS invoice_or_cost, export_import, job_no, job_type, hbl_no, mbl_no, 'SEA' AS 'type' FROM ocean_job
WHERE create_company = :company_code AND (job_no = '{doc}' OR hbl_no = '{doc}' OR mbl_no = '{doc}' OR container_no = '{doc}' OR booking_no = '{doc}')
UNION ALL
SELECT TOP 20 '' AS invoice_no, '' AS invoice_or_cost, export_import, job_no, job_type, hawb_no AS 'hbl_no', mawb_no AS 'mbl_no', 'AIR' AS 'type' FROM air_job
WHERE create_company = :company_code AND (job_no = '{doc}' OR hawb_no = '{doc}' OR mawb_no = '{doc}')
UNION ALL
SELECT TOP 20 invoice_no, invoice_or_cost, invoice_category AS 'export_import', job_no, invoice_or_cost AS 'job_type', house_no AS 'hbl_no', master_no AS 'mbl_no', 'INV' AS 'type' FROM invoice
WHERE create_company = :company_code AND (invoice_no = '{doc}' OR apply_invoice_no = '{doc}')"""


def _json_default(value: object) -> object:
    """Decimal 转数字（避免 json.dumps 输出 '0E-7' 这类字符串），其他类型转字符串。"""
    if isinstance(value, Decimal):
        return float(value)
    return str(value)


class SqlState(TypedDict):
    messages: Annotated[list[BaseMessage], add_messages]


def build_graph(company_code: str, domain: str | None = None):
    @tool
    def run_readonly_tsql(sql: str) -> str:
        """执行一条只读 SQL Server T-SQL。SQL 必须使用 :company_code 参数限制当前登录公司。"""
        try:
            return json.dumps(execute_tsql(sql, company_code, domain=domain), ensure_ascii=False, default=_json_default)
        except Exception as exc:
            return json.dumps({"error": str(exc), "sql": sql}, ensure_ascii=False)

    def call_model(state: SqlState) -> dict[str, list[AIMessage]]:
        question = next((str(item.content) for item in reversed(state["messages"]) if isinstance(item, HumanMessage)), "")
        prompt = f"""你是 SQL Server 数据分析助手。当前登录公司编码是 {company_code!r}。根据以下数据库结构生成一条安全、准确的 T-SQL，并且必须调用 run_readonly_tsql 执行它。所有 ocean_job、air_job、invoice 查询必须在 WHERE/JOIN 条件中使用 `create_company = :company_code`；该参数由服务端绑定，禁止写入实际公司编码。禁止解释或编造结果。明细查询用 TOP {_row_limit()} 且不要 SELECT *。当用户问“金额”或“总金额”且对象是海运单时，必须 `JOIN invoice`（`invoice.job_no = ocean_job.job_no`），并按 `SUM(invoice.home_amount)` 聚合/排序；同时为 ocean_job 与 invoice 都加当前公司的 create_company 条件。\n\n默认过滤条件由服务端自动追加，无需在 SQL 中重复编写：ocean_job 自动限定 `[status] <> '04CAN' AND job_type = '01BOOK'`；air_job 自动限定 `[status] <> '04CAN' AND job_type = 'HAWB'`；invoice 自动限定 `[status] <> 'VOID'`。\n\n金额口径：收入为 `invoice_or_cost IN ('INV','DN')` 的发票；成本为 `invoice_or_cost IN ('CN','PAY')` 的发票；利润 = 收入 - 成本。问收入、成本或利润时，必须在 invoice 上按 invoice_or_cost 区分，并用条件聚合同时给出收入、成本与利润，例如 `SUM(CASE WHEN invoice_or_cost IN ('INV','DN') THEN home_amount ELSE 0 END) AS income`、`SUM(CASE WHEN invoice_or_cost IN ('CN','PAY') THEN home_amount ELSE 0 END) AS cost`；禁止把收入与成本混在一起直接求和。\n\n当用户要求“打开/查看 <单号>”（例如“打开 APH13080037”）时，必须使用下面的 UNION ALL 模板，将用户提供的单号填入 <DOC>（写成 SQL 字符串字面量，不要使用参数或变量），三个分支的 create_company 都用 :company_code，固定 TOP 20，不允许省略分支、字段或搜索条件：\nSELECT TOP 20 '' AS invoice_no, '' AS invoice_or_cost, export_import, job_no, job_type, hbl_no, mbl_no, 'SEA' AS 'type' FROM ocean_job WHERE create_company = :company_code AND (job_no = '<DOC>' OR hbl_no = '<DOC>' OR mbl_no = '<DOC>' OR container_no = '<DOC>' OR booking_no = '<DOC>')\nUNION ALL\nSELECT TOP 20 '' AS invoice_no, '' AS invoice_or_cost, export_import, job_no, job_type, hawb_no AS 'hbl_no', mawb_no AS 'mbl_no', 'AIR' AS 'type' FROM air_job WHERE create_company = :company_code AND (job_no = '<DOC>' OR hawb_no = '<DOC>' OR mawb_no = '<DOC>')\nUNION ALL\nSELECT TOP 20 invoice_no, invoice_or_cost, invoice_category AS 'export_import', job_no, invoice_or_cost AS 'job_type', house_no AS 'hbl_no', master_no AS 'mbl_no', 'INV' AS 'type' FROM invoice WHERE create_company = :company_code AND (invoice_no = '<DOC>' OR apply_invoice_no = '<DOC>')\n\n工具返回执行结果后，只简短确认，绝不能再次调用工具。\n\n数据库结构：\n{schema_context(question)}"""
        model = ChatOpenAI(model=settings.chat_model, api_key=settings.openai_api_key, base_url=settings.openai_base_url, temperature=0).bind_tools([run_readonly_tsql])
        return {"messages": [model.invoke([SystemMessage(content=prompt), *state["messages"]])]}

    graph = StateGraph(SqlState)
    graph.add_node("agent", call_model)
    graph.add_node("execute_sql", ToolNode([run_readonly_tsql]))
    graph.add_edge(START, "agent")
    graph.add_conditional_edges("agent", tools_condition, {"tools": "execute_sql", END: END})
    graph.add_edge("execute_sql", "agent")
    return graph.compile()


def query_database(question: str, company_code: str, domain: str | None = None) -> dict[str, Any]:
    match = OPEN_DOC_PATTERN.search(question)
    if match:
        try:
            payload = execute_tsql(build_open_document_sql(match.group(1)), company_code, filters=OPEN_DOCUMENT_FILTERS, domain=domain)
        except Exception as exc:
            return {"error": str(exc)}
        return {"data": payload["rows"], "sql": payload["sql"], "meta": {"total": len(payload["rows"]), "truncated": payload["truncated"]}}
    try:
        result = build_graph(company_code, domain).invoke({"messages": [HumanMessage(content=question)]})
    except Exception as exc:
        return {
            "error": "无法连接模型服务，未生成或执行 SQL。请检查 OPENAI_BASE_URL、OPENAI_API_KEY，以及代理/防火墙网络设置。",
            "detail": str(exc),
        }
    outputs = [item for item in result["messages"] if isinstance(item, ToolMessage) and item.name == "run_readonly_tsql"]
    if not outputs:
        return {"error": "模型未生成可执行的 SQL，请换一种问法。"}
    payload = json.loads(str(outputs[-1].content))
    if "error" in payload:
        return {"error": payload["error"], "sql": payload.get("sql", "")}
    return {"data": payload["rows"], "sql": payload["sql"], "meta": {"total": len(payload["rows"]), "truncated": payload["truncated"]}}
