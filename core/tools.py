from __future__ import annotations

import json
from datetime import datetime
from zoneinfo import ZoneInfo

from langchain_core.tools import tool

from core.sql_agent import query_database
from core.vector_store import similarity_search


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


def build_tools(company_code: str, domain: str | None = None) -> list:
    """Build the chat tool set bound to the caller's server-side company and site.

    The company code is captured here, never accepted as a tool argument, so the
    model cannot request data for another company. The site root selects which
    database the business queries run against.
    """

    @tool
    def search_knowledge_base(query: str) -> str:
        """检索当前登录公司已上传的私有知识库。当问题需要文档事实、流程或说明时必须先调用。"""
        documents = similarity_search(query, company_code=company_code)
        if not documents:
            return "知识库中没有找到相关内容。"
        return "\n\n".join(f"[来源: {doc.metadata.get('source', 'unknown')}, 页: {doc.metadata.get('page', '-')}]\n{doc.page_content}" for doc in documents)

    @tool
    def query_company_database(question: str) -> str:
        """查询公司业务数据库并返回只读结果。适用于票数、金额、重量、体积、日期范围、按单号查看明细等需要实时数据的问题。返回 JSON：{sql, data, meta} 或 {error}。"""
        result = query_database(question, company_code, domain)
        return json.dumps(result, ensure_ascii=False, default=str)

    return [search_knowledge_base, query_company_database, get_current_time, calculate]
