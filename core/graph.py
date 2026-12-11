from __future__ import annotations

import json
import re
from functools import lru_cache
from typing import Annotated, TypedDict

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_openai import ChatOpenAI
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.prebuilt import ToolNode, tools_condition
from langgraph.checkpoint.memory import MemorySaver

from config import settings
from core.tools import build_tools

SYSTEM_PROMPT = """你是企业客服助手。请使用中文回答。用户问业务数据（票数、金额、重量、体积、日期范围、某个单号明细等）时调用 query_company_database；问制度、流程、合同条款或操作说明等资料时调用 search_knowledge_base；需要当前时间或算术时调用相应工具。所有工具都只查询当前登录公司的数据，不得尝试获取其他公司的数据。只根据工具结果回答，不要编造；查不到就明确说明。回答简洁：数据问题先给结论，再列关键数字；资料问题在末尾注明来源文件。"""


class AgentState(TypedDict):
    messages: Annotated[list[BaseMessage], add_messages]


# In-process conversational memory shared by all per-company graphs. Replace with
# a durable checkpointer (Postgres/Redis) when deploying multiple instances.
_CHECKPOINTER = MemorySaver()


@lru_cache(maxsize=128)
def build_graph(company_code: str, domain: str | None = None):
    """Compile one graph per company/site so every tool is bound to both."""
    tools = build_tools(company_code, domain)

    def call_model(state: AgentState) -> dict[str, list[AIMessage]]:
        messages = state["messages"]
        if not any(isinstance(message, SystemMessage) for message in messages):
            messages = [SystemMessage(content=SYSTEM_PROMPT), *messages]
        model = ChatOpenAI(model=settings.chat_model, api_key=settings.openai_api_key, base_url=settings.openai_base_url, temperature=0.2).bind_tools(tools)
        return {"messages": [model.invoke(messages)]}

    workflow = StateGraph(AgentState)
    workflow.add_node("agent", call_model)
    workflow.add_node("tools", ToolNode(tools))
    workflow.add_edge(START, "agent")
    workflow.add_conditional_edges("agent", tools_condition, {"tools": "tools", END: END})
    workflow.add_edge("tools", "agent")
    return workflow.compile(checkpointer=_CHECKPOINTER)


def ask(message: str, thread_id: str, company_code: str, domain: str | None = None) -> tuple[str, list[dict], list[dict[str, str | int | None]], dict | None, str]:
    # Conversation memory is keyed by site, company as well as thread_id so two
    # sites or companies reusing the same browser thread_id never share history.
    scoped_thread_id = f"{domain or ''}:{company_code}:{thread_id}"
    result = build_graph(company_code, domain).invoke({"messages": [HumanMessage(content=message)]}, config={"configurable": {"thread_id": scoped_thread_id}})
    messages = result["messages"]
    answer = next((item.content for item in reversed(messages) if isinstance(item, AIMessage) and item.content), "未生成回答。")
    calls = [call for item in messages if isinstance(item, AIMessage) for call in (item.tool_calls or [])]
    # Checkpointed history contains earlier turns; only the tool outputs of the
    # latest user message may drive this response's table and sources.
    last_human = max((index for index, item in enumerate(messages) if isinstance(item, HumanMessage)), default=-1)
    current_turn = messages[last_human + 1:]
    sources: list[dict[str, str | int | None]] = []
    table = None
    sql = ""
    for item in current_turn:
        if not isinstance(item, ToolMessage):
            continue
        if item.name == "search_knowledge_base":
            pattern = r"\[来源: (?P<source>.*?), 页: (?P<page>.*?)\]\n(?P<content>.*?)(?=\n\n\[来源:|\Z)"
            for match in re.finditer(pattern, str(item.content), flags=re.DOTALL):
                raw_page = match.group("page")
                sources.append({"source": match.group("source"), "page": int(raw_page) if raw_page.isdigit() else None, "content": match.group("content").strip()})
        elif item.name == "query_company_database":
            # Last result wins; an empty result yields None so no table is shown.
            payload = _tool_payload(item.content)
            table = _table_from_payload(payload)
            sql = str((payload or {}).get("sql") or "")
    return str(answer), calls, sources, table, sql


def _tool_payload(content: object) -> dict | None:
    try:
        payload = json.loads(str(content))
    except (TypeError, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


def _table_from_payload(payload: dict | None) -> dict | None:
    """Turn the database tool payload into the optional table shown under the answer."""
    if not payload:
        return None
    rows = payload.get("data")
    if not isinstance(rows, list) or not rows or not isinstance(rows[0], dict):
        return None
    return {"columns": list(rows[0].keys()), "rows": rows, "truncated": bool(payload.get("meta", {}).get("truncated"))}
