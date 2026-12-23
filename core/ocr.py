"""单据识别（OCR）。

原 ocr 服务的识别逻辑合并进本项目：使用项目统一的 OpenAI 兼容多模态模型，
把图片 / PDF / 文本单证提取成结构化字段（提单、发票、名片等）。
"""
from __future__ import annotations

import base64
import io
import json
import re
from datetime import datetime
from functools import lru_cache
from pathlib import Path

from langchain_core.messages import HumanMessage
from langchain_openai import ChatOpenAI

from config import settings

PROMPTS = {
    "BL": """
提取提单字段，JSON 格式：
- 所有字段值若包含中文，请翻译为英文并保持原意。
- 日期格式：YYYY-MM-DD，如果只有月日，年份默认使用 {CURRENT_YEAR}。

具体字段：
shipper, consignee, notify_party, forwarding_agent（完整文本并保留换行，翻译为英文）
port_of_loading, port_of_discharge, place_of_receipt, place_of_delivery（仅城市名，转换为英文全大写）
vessel（仅船名，若中文则翻译）, voyage（仅航次）
etd, eta（按上述日期格式）
booking_no, file_no, freight_payable_at（ORIGIN/DESTINATION）
service_type（服务方式，如 CFS/CFS, DOOR/DOOR, CY/CY 等）
mode_of_transport（运输方式，如 SEA, Combined transport, Air 等）
terms_of_delivery（贸易术语，如 PREPAID, COLLECT 等）
goods: [{marks_no, seal_no, container_no, description_of_goods, gross_weight, cbm, package, package_unit}] 
只返回 JSON。
""",
    "INV": """
提取发票字段，JSON 格式：
- 所有字段值若包含中文，请翻译为英文并保持原意。
- 日期格式：YYYY-MM-DD，如果只有月日，年份默认使用 {CURRENT_YEAR}。

字段：
invoice_number, invoice_date, due_date, vendor_name, vendor_address, customer_name, customer_address,
total_amount, subtotal, tax_amount, currency, po_number, payment_terms,
item_lines: [{description, quantity, unit_price, amount}]
只返回 JSON。
""",
    "BC": """
提取名片字段，JSON 格式：
- 所有字段值若包含中文，请翻译为英文并保持原意。

字段：
name, title, company, phone, mobile, email, website, address, fax, department

只返回 JSON。
""",
    "OTHER": """
提取文档中的所有键值对，保留原始标题作为键名。无则返回 {}。
- 若键值对的值包含中文，请翻译为英文并保持原意。
只返回 JSON。
""",
    "DEFAULT": """
识别文档类型（BL/INV/BC/OTHER）并提取对应字段。
- 所有字段值若包含中文，请翻译为英文并保持原意（地点字段需全大写，如"深圳"→"SHENZHEN"）。
- 日期格式：YYYY-MM-DD，如果只有月日，年份默认使用 {CURRENT_YEAR}。

BL: shipper, consignee, notify_party, forwarding_agent, port_of_loading, port_of_discharge, vessel, voyage, etd, eta, place_of_receipt, place_of_delivery, freight_payable_at, booking_no, file_no, service_type, mode_of_transport, terms_of_delivery, goods[{marks_no, seal_no, container_no, description_of_goods, package, package_unit, gross_weight, cbm}]
INV: invoice_number, invoice_date, due_date, vendor_name, vendor_address, customer_name, customer_address, total_amount, subtotal, tax_amount, currency, po_number, payment_terms, item_lines[{description, quantity, unit_price, amount}]
BC: name, title, company, phone, mobile, email, website, address, fax, department
OTHER: 保留原始键值对

输出 JSON，包含 doc_type 和对应字段。只返回 JSON。
""",
}

IMAGE_MIME = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".bmp": "image/bmp", ".webp": "image/webp"}
TEXT_SUFFIXES = {".txt", ".csv"}
SUPPORTED_SUFFIXES = set(IMAGE_MIME) | TEXT_SUFFIXES | {".pdf", ".docx", ".xlsx"}


def get_prompt(doc_type: str) -> str:
    template = PROMPTS.get(doc_type, PROMPTS["DEFAULT"])
    return template.replace("{CURRENT_YEAR}", str(datetime.now().year))


@lru_cache(maxsize=8)
def _model(name: str) -> ChatOpenAI:
    """按模型名复用客户端；关闭思考模式，避免结构化输出被推理过程干扰。"""
    return ChatOpenAI(
        model=name,
        api_key=settings.openai_api_key,
        base_url=settings.openai_base_url,
        temperature=0.0,
        max_tokens=4096,
        timeout=120,
        extra_body={"enable_thinking": False},
    )


def _vision_model_name() -> str:
    return settings.ocr_vision_model or settings.chat_model


def _text_model_name() -> str:
    return settings.ocr_text_model or settings.chat_model


def _message_text(response) -> str:
    """模型返回内容可能是字符串，也可能是分块列表，统一取文本。"""
    content = response.content
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(part.get("text", "") if isinstance(part, dict) else str(part) for part in content)
    return str(content)


def _parse(response, model_name: str) -> dict:
    raw = _message_text(response).strip()
    if not raw:
        raise RuntimeError("模型返回内容为空")
    block = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", raw, re.IGNORECASE)
    payload = block.group(1).strip() if block else raw
    try:
        data = json.loads(payload)
    except json.JSONDecodeError:
        data = {"raw_content": raw}
    doc_type = data.pop("doc_type", "other") if isinstance(data, dict) else "other"
    return {"doc_type": doc_type, "data": data, "usage": dict(response.usage_metadata or {}), "model": model_name}


def _pdf_first_page_png(file_bytes: bytes) -> str:
    """把 PDF 第一页渲染成 PNG（base64），供视觉模型识别扫描件。"""
    import pymupdf

    document = pymupdf.open(stream=file_bytes, filetype="pdf")
    try:
        if document.page_count == 0:
            raise RuntimeError("PDF 没有可识别的页面")
        return base64.b64encode(document[0].get_pixmap(dpi=150).tobytes("png")).decode("utf-8")
    finally:
        document.close()


def _file_text(file_bytes: bytes, suffix: str) -> str:
    """把文本类文件读成纯文本；图片/PDF 不走这里。"""
    if suffix in TEXT_SUFFIXES:
        try:
            return file_bytes.decode("utf-8")
        except UnicodeDecodeError:
            return file_bytes.decode("gbk", errors="ignore")
    if suffix == ".docx":
        import docx

        return "\n".join(paragraph.text for paragraph in docx.Document(io.BytesIO(file_bytes)).paragraphs)
    if suffix == ".xlsx":
        import openpyxl

        workbook = openpyxl.load_workbook(io.BytesIO(file_bytes), data_only=True)
        lines = [
            "\t".join("" if cell is None else str(cell) for cell in row)
            for sheet in workbook.worksheets
            for row in sheet.iter_rows(values_only=True)
        ]
        return "\n".join(lines)
    raise ValueError(f"不支持的文件类型: {suffix or '(未命名文件)'}；支持 {'、'.join(sorted(SUPPORTED_SUFFIXES))}")


def _recognize_text(prompt: str, text: str) -> dict:
    model_name = _text_model_name()
    response = _model(model_name).invoke([HumanMessage(content=f"{prompt}\n\n文档内容：\n{text}")])
    return _parse(response, model_name)


def _recognize_image(prompt: str, payload: str, mime: str) -> dict:
    model_name = _vision_model_name()
    content = [
        {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{payload}"}},
        {"type": "text", "text": prompt},
    ]
    response = _model(model_name).invoke([HumanMessage(content=content)])
    return _parse(response, model_name)


def recognize(text: str, file_bytes: bytes, filename: str, doc_type: str) -> dict:
    """识别一张图片 / 一个 PDF / 一段文本，返回 {doc_type, data, usage, model}。"""
    prompt = get_prompt(doc_type)
    cleaned = (text or "").strip()
    if cleaned:
        return _recognize_text(prompt, cleaned)
    if not file_bytes:
        raise ValueError("请提供文本或文件")
    suffix = Path(filename or "").suffix.lower()
    if suffix in IMAGE_MIME:
        return _recognize_image(prompt, base64.b64encode(file_bytes).decode("utf-8"), IMAGE_MIME[suffix])
    if suffix == ".pdf":
        return _recognize_image(prompt, _pdf_first_page_png(file_bytes), "image/png")
    return _recognize_text(prompt, _file_text(file_bytes, suffix))
