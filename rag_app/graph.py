from __future__ import annotations

from typing import Annotated, TypedDict

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_openai import ChatOpenAI
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.prebuilt import ToolNode, tools_condition
from langgraph.checkpoint.memory import MemorySaver

from config import settings
from rag_app.tools import TOOLS

SYSTEM_PROMPT = """你是企业知识助手。请使用中文回答。涉及已上传资料的事实时，先调用 search_knowledge_base；涉及时间或计算时调用相应工具。只根据工具返回的资料陈述事实，资料不足时明确说明。回答简洁，并在末尾以“来源：文件名/页码”列出实际使用的资料。"""


class AgentState(TypedDict):
    messages: Annotated[list[BaseMessage], add_messages]


def _model() -> ChatOpenAI:
    return ChatOpenAI(model=settings.chat_model, api_key=settings.openai_api_key, base_url=settings.openai_base_url, temperature=0.2).bind_tools(TOOLS)


def call_model(state: AgentState) -> dict[str, list[AIMessage]]:
    messages = state["messages"]
    if not any(isinstance(message, SystemMessage) for message in messages):
        messages = [SystemMessage(content=SYSTEM_PROMPT), *messages]
    return {"messages": [_model().invoke(messages)]}


def build_graph():
    workflow = StateGraph(AgentState)
    workflow.add_node("agent", call_model)
    workflow.add_node("tools", ToolNode(TOOLS))
    workflow.add_edge(START, "agent")
    workflow.add_conditional_edges("agent", tools_condition, {"tools": "tools", END: END})
    workflow.add_edge("tools", "agent")
    # In-process conversational memory keyed by API thread_id. Replace with a
    # durable checkpointer (Postgres/Redis) when deploying multiple instances.
    return workflow.compile(checkpointer=MemorySaver())


graph = build_graph()


def ask(message: str, thread_id: str) -> tuple[str, list[dict], list[dict[str, str | int | None]]]:
    result = graph.invoke({"messages": [HumanMessage(content=message)]}, config={"configurable": {"thread_id": thread_id}})
    messages = result["messages"]
    answer = next((item.content for item in reversed(messages) if isinstance(item, AIMessage) and item.content), "未生成回答。")
    calls = [call for item in messages if isinstance(item, AIMessage) for call in (item.tool_calls or [])]
    sources: list[dict[str, str | int | None]] = []
    for item in messages:
        if not isinstance(item, ToolMessage) or item.name != "search_knowledge_base":
            continue
        import re
        pattern = r"\[来源: (?P<source>.*?), 页: (?P<page>.*?)\]\n(?P<content>.*?)(?=\n\n\[来源:|\Z)"
        for match in re.finditer(pattern, str(item.content), flags=re.DOTALL):
            raw_page = match.group("page")
            sources.append({"source": match.group("source"), "page": int(raw_page) if raw_page.isdigit() else None, "content": match.group("content").strip()})
    return str(answer), calls, sources
