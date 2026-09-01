from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from langchain_core.tools import tool
from sqlalchemy import create_engine, text

from rag_app.vector_store import similarity_search
from config import settings


@tool
def search_knowledge_base(query: str) -> str:
    """检索已上传的私有知识库。当问题需要文档事实、流程或说明时必须先调用。"""
    documents = similarity_search(query)
    if not documents:
        return "知识库中没有找到相关内容。"
    return "\n\n".join(f"[来源: {doc.metadata.get('source', 'unknown')}, 页: {doc.metadata.get('page', '-')}]\n{doc.page_content}" for doc in documents)


@tool
def get_current_time(timezone: str = "Asia/Shanghai") -> str:
    """获取指定 IANA 时区的当前时间，例如 Asia/Shanghai 或 UTC。"""
    try:
        return datetime.now(ZoneInfo(timezone)).isoformat()
    except Exception:
        return "无效时区。请提供 IANA 时区，例如 Asia/Shanghai。"


@tool
def calculate(expression: str) -> str:
    """计算仅包含数字、括号和 + - * / ** % 的简单数学表达式。"""
    import ast
    import operator

    operators = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv, ast.Pow: operator.pow, ast.Mod: operator.mod, ast.USub: operator.neg, ast.UAdd: operator.pos}

    def evaluate(node: ast.AST) -> float | int:
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return node.value
        if isinstance(node, ast.UnaryOp) and type(node.op) in operators:
            return operators[type(node.op)](evaluate(node.operand))
        if isinstance(node, ast.BinOp) and type(node.op) in operators:
            return operators[type(node.op)](evaluate(node.left), evaluate(node.right))
        raise ValueError("表达式包含不允许的内容")

    try:
        return str(evaluate(ast.parse(expression, mode="eval").body))
    except (SyntaxError, ValueError, ZeroDivisionError) as exc:
        return f"计算失败: {exc}"


@tool
def get_ocean_job_summary(start_date: str, end_date: str, job_type: str | None = None) -> str:
    """查询业务库中海运作业的数量、重量、体积汇总。日期格式为 YYYY-MM-DD；可选 job_type。数据库未配置时不可用。"""
    if not settings.database_url:
        return "业务数据库未配置，无法查询实时业务数据。"
    try:
        params = {"start_date": start_date, "end_date": end_date, "job_type": job_type}
        where = "create_date >= :start_date AND create_date < :end_date"
        if job_type:
            where += " AND job_type = :job_type"
        # SQL is fixed and all model-provided values are bound parameters; the
        # tool deliberately exposes only an aggregate, never arbitrary SQL.
        statement = text(f"""
            SELECT COUNT(*) AS job_count,
                   COALESCE(SUM(total_weight), 0) AS total_weight,
                   COALESCE(SUM(total_cbm), 0) AS total_cbm
            FROM ocean_job
            WHERE {where}
        """)
        with create_engine(settings.database_url, pool_pre_ping=True).connect() as connection:
            row = connection.execute(statement, params).mappings().one()
        return f"海运作业数: {row['job_count']}；总重量: {row['total_weight']}；总体积: {row['total_cbm']}。"
    except Exception as exc:
        return f"业务数据查询失败: {exc}"


TOOLS = [search_knowledge_base, get_current_time, calculate, get_ocean_job_summary]
