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
# 打开单号：允许在动词和单号之间出现“发票/海运单/空运单”等限定词。
OPEN_DOC_PATTERN = re.compile(
    r"(?:打开|查看|open)\s*(?:发票号|海运单号|空运单号|发票|invoice|inv|海运单|空运单|海运|空运|作业单|单号|单据|单|ocean|sea|air)?\s*[:：]?\s*([A-Za-z0-9][A-Za-z0-9_./-]*)",
    re.IGNORECASE,
)
# 打开单号时，问题里点名发票就只查 invoice，点名海运/空运就只查 job_status_dates。
INVOICE_DOC_HINTS = re.compile(r"发票|invoice|inv", re.IGNORECASE)
JOB_DOC_HINTS = re.compile(r"海运|空运|ocean|sea|air", re.IGNORECASE)
# ocean_job / air_job 已停用，仅保留在公司隔离校验中，防止模型误用这两张表时绕过公司限制。
BUSINESS_TABLES = {"ocean_job", "air_job", "invoice", "job_status_dates"}
COMPANY_PARAM = "company_code"
# 默认业务过滤：(受约束字段, 规则)。只有本层 WHERE 还没约束该字段（即问题里没描述该维度）时才追加。
# 规则中的 {alias} 占位符会被替换为表别名，用于 ISNULL 这类无法直接加别名前缀的写法。
DEFAULT_FILTERS: dict[str, list[tuple[str, str]]] = {
    "job_status_dates": [
        # jsd_status 大量为 NULL，NULL 视为有效单，只有明确 04CAN 才是取消单。
        ("jsd_status", "ISNULL({alias}.jsd_status, '') <> '04CAN'"),
        ("job_type", "job_type IN ('OE', 'OI', 'AE', 'AI')"),
    ],
    "invoice": [("status", "status <> 'VOID'")],
}
# 打开单号只排除取消单与作废发票，不限制 job_type。
OPEN_DOCUMENT_FILTERS: dict[str, list[tuple[str, str]]] = {
    "job_status_dates": [("jsd_status", "ISNULL({alias}.jsd_status, '') <> '04CAN'")],
    "invoice": [("status", "status <> 'VOID'")],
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


def _where_columns(select: exp.Select, alias: str) -> set[str]:
    """本层 WHERE 已约束的字段名，忽略嵌套子查询与其他别名的同名字段。"""
    where = select.args.get("where")
    if where is None:
        return set()
    names: set[str] = set()
    for column in where.find_all(exp.Column):
        if column.find_ancestor(exp.Select) is not select:
            continue
        if column.table and column.table.lower() != alias.lower():
            continue
        names.add(column.name.lower())
    return names


def apply_default_filters(sql: str, filters: dict[str, list[tuple[str, str]]] = DEFAULT_FILTERS) -> str:
    """Append the default business filters to every scope that reads a business table.

    默认条件只在问题没有描述该维度时生效：本层 WHERE 已经约束了同一字段
    （例如“海运货量”会自带 job_type IN ('OE','OI')）就不再追加默认条件。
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
            described = _where_columns(select, alias)
            for column, rule in rules:
                if column in described:
                    continue
                text_rule = rule.format(alias=alias) if "{alias}" in rule else f"{alias}.{rule}"
                conditions.append(exp.condition(text_rule, dialect="tsql"))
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
            raise ValueError("SQL 必须在每个查询 job_status_dates/invoice 等业务表的 WHERE 中以 create_company = :company_code 限制当前登录公司")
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


def execute_tsql(sql: str, company_code: str, *, filters: dict[str, list[tuple[str, str]]] = DEFAULT_FILTERS, domain: str | None = None) -> dict[str, Any]:
    safe_sql = apply_default_filters(validate_tsql(sql), filters)
    limit = _row_limit()
    engine = engine_for(domain)
    with engine.connect() as connection:
        # company_code is supplied by the authenticated caller, never by the LLM.
        result = connection.execute(text(safe_sql), {"company_code": company_code})
        columns = list(result.keys())
        rows = [dict(row) for row in result.mappings().fetchmany(limit)]
    return {"sql": safe_sql, "columns": columns, "rows": rows, "truncated": len(rows) == limit}


def build_job_document_sql(doc_no: str) -> str:
    """打开单号第一步：按作业单号/子单号/主单号查 job_status_dates。"""
    doc = doc_no.replace("'", "''")
    return f"""SELECT TOP 20 '' AS invoice_no, '' AS invoice_or_cost, '' AS export_import, job_no, job_type, house_no AS 'hbl_no', master_no AS 'mbl_no', 'JOB' AS 'type' FROM job_status_dates
WHERE create_company = :company_code AND (job_no = '{doc}' OR house_no = '{doc}' OR master_no = '{doc}')"""


def build_invoice_document_sql(doc_no: str) -> str:
    """打开单号第二步：作业单没命中时，按发票号查 invoice。"""
    doc = doc_no.replace("'", "''")
    return f"""SELECT TOP 20 invoice_no, invoice_or_cost, invoice_category AS 'export_import', job_no, invoice_or_cost AS 'job_type', house_no AS 'hbl_no', master_no AS 'mbl_no', 'INV' AS 'type' FROM invoice
WHERE create_company = :company_code AND invoice_no = '{doc}'"""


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
        prompt = f"""你是 SQL Server 数据分析助手。当前登录公司编码是 {company_code!r}。根据以下数据库结构生成一条安全、准确的 T-SQL，并且必须调用 run_readonly_tsql 执行它。所有 job_status_dates、invoice 查询必须在 WHERE/JOIN 条件中使用 `create_company = :company_code`；该参数由服务端绑定，禁止写入实际公司编码。禁止解释或编造结果。明细查询用 TOP {_row_limit()} 且不要 SELECT *。ocean_job、air_job 已停用，任何问题都不要查这两张表。\n\n服务端的默认条件只在 SQL 的 WHERE 还没描述该维度时才追加：job_status_dates 追加 `ISNULL(jsd_status,'') <> '04CAN'` 与 `job_type IN ('OE','OI','AE','AI')`，invoice 追加 `[status] <> 'VOID'`。问题里指明了方向时必须自己写 job_type 条件，此时服务端不再追加默认 job_type：海运 `job_type IN ('OE','OI')`、空运 `job_type IN ('AE','AI')`、出口 `job_type IN ('OE','AE')`、进口 `job_type IN ('OI','AI')`；同理问题涉及取消/状态时自行写 jsd_status 条件。\n\n统计票数、货量、收入、成本、利润时，一律查询 job_status_dates，不要再查 ocean_job / air_job。字段口径：日期 `job_date`；job_type 为 OE/OI/AE/AI；柜型列 `container_20`、`container_40`、`container_40hq`、`container_45`、`container_other`；箱量列 `teu`；服务方式 `job_service_type`（FCL/LCL/CON）；KG 列 `lcl_kg`、`con_kg`、`other_kg`；CBM 列 `lcl_cbm`、`con_cbm`、`other_cbm`；柜号 `jsd_container_no`、`jsd_seal_no`、`jsd_container_type`；收入列 `inv_other_charge_inc + total_other_charge_inc`；成本列 `inv_freight_cost + inv_other_charge_cost`；利润列 `total_profit`；代理 `switch_overseas_agent_code`、`switch_overseas_agent_details`；发货人 `shipper_code`、`shipper_name`；收货人 `consignee_code`、`consingee_name`（表内字段名就是 consingee_name）；ETD/ETA `etd_date`、`eta_date`；POL `jsd_pol_code`、`jsd_pol_name`；POD `jsd_pod_code`、`jsd_pod_name`；业务员 `jsd_salesman`。\n\n子单和主单都要出现在统计里：`dates_job_type` 为 '01BOOK'、'HAWB' 是子单，'08VES'、'MAWB' 是主单；除问题明确要求只看某类单据外，不要在 WHERE 里加 `dates_job_type` 条件。货量记录在子单上，所以票数和货量类指标（票数、柜型、箱量/teu、KG、CBM）必须用条件聚合只累计子单，主单行无论有没有值都按 0：票数 `COUNT(CASE WHEN dates_job_type IN ('01BOOK','HAWB') THEN 1 END)`，柜型 `SUM(CASE WHEN dates_job_type IN ('01BOOK','HAWB') THEN container_20 ELSE 0 END)`，箱量 `SUM(CASE WHEN dates_job_type IN ('01BOOK','HAWB') THEN teu ELSE 0 END)`，KG `SUM(CASE WHEN dates_job_type IN ('01BOOK','HAWB') THEN ISNULL(lcl_kg,0) + ISNULL(con_kg,0) + ISNULL(other_kg,0) ELSE 0 END)`，CBM 同理。费用在子单和主单上都有，所以收入、成本、利润直接累计全部行，不加 dates_job_type 条件：收入 `SUM(ISNULL(inv_other_charge_inc,0) + ISNULL(total_other_charge_inc,0))`，成本 `SUM(ISNULL(inv_freight_cost,0) + ISNULL(inv_other_charge_cost,0))`，利润 `SUM(total_profit)`。\n\n当用户要求“打开/查看 <单号>”时，把单号写成 SQL 字符串字面量，不要用 UNION ALL：问题指明发票（例如“打开发票 X”“查看发票号 X”）时只查 invoice（`WHERE create_company = :company_code AND invoice_no = '<DOC>'`）；指明海运/空运时只查 job_status_dates（`WHERE create_company = :company_code AND (job_no = '<DOC>' OR house_no = '<DOC>' OR master_no = '<DOC>')`），查不到就直接回答“没查到 <DOC> 对应的数据”，不要再查 invoice；没有指明时先查 job_status_dates，没有结果再查 invoice。两者都没有结果才回答“没查到 <DOC> 对应的数据”。\n\n工具返回执行结果后，只简短确认，绝不能再次调用工具。\n\n数据库结构：\n{schema_context(question)}"""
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
        doc_no = match.group(1)
        payload: dict[str, Any] | None = None
        # 点名发票只查 invoice；点名海运/空运只查 job_status_dates，不再回退发票；
        # 没指定时先查作业单，查不到再查发票，两步都没有结果才算没查到。
        if INVOICE_DOC_HINTS.search(question):
            builders = (build_invoice_document_sql,)
        elif JOB_DOC_HINTS.search(question):
            builders = (build_job_document_sql,)
        else:
            builders = (build_job_document_sql, build_invoice_document_sql)
        for builder in builders:
            try:
                payload = execute_tsql(builder(doc_no), company_code, filters=OPEN_DOCUMENT_FILTERS, domain=domain)
            except Exception as exc:
                return {"error": str(exc)}
            if payload["rows"]:
                return {"data": payload["rows"], "sql": payload["sql"], "meta": {"total": len(payload["rows"]), "truncated": payload["truncated"]}}
        return {
            "data": [],
            "sql": payload["sql"] if payload else "",
            "meta": {"total": 0, "truncated": False},
            "message": f"没查到 {doc_no} 对应的数据",
        }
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
