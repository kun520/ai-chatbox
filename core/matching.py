"""公司 / 城市匹配。

原 match_service 的 Flask 服务合并进本项目后改为进程内调用：
- 对照表从当前站点的业务库读取（company / city 表），按站点缓存，可手动刷新；
- rapidfuzz 召回 + 规则打分，中等置信度区间交给大模型仲裁；
- 对外只需要 enrich_fields()：给 OCR 结果补上业务系统使用的编码。
"""
from __future__ import annotations

import json
import re
import threading
from functools import lru_cache

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI
from rapidfuzz import fuzz, process
from sqlalchemy import text

from config import settings
from core.db import engine_for, normalize_domain

COMPANY_FIELDS = ("shipper", "consignee", "notify_party", "forwarding_agent")
CITY_FIELDS = ("port_of_loading", "port_of_discharge", "place_of_receipt", "place_of_delivery", "final_destination")

# 置信度阈值（0-100）
COMPANY_HIGH = 85
COMPANY_MEDIUM = 70
CITY_HIGH = 85
CITY_MEDIUM = 75

# 只有这些状态才把编码回填到单证字段上
ACCEPTED_STATUSES = {"auto", "auto_llm", "manual"}

_COMPANIES_SQL = """
    SELECT company_code, bl_title
    FROM company
    WHERE bl_title IS NOT NULL AND bl_title <> ''
      AND company_code IS NOT NULL AND company_code <> ''
"""
_CITIES_SQL = """
    SELECT RTRIM(city_code) AS city_code, city_name
    FROM city
    WHERE city_name IS NOT NULL AND city_name <> ''
      AND [type] LIKE '%SEA%'
      AND is_active = 'Y'
"""

_PROVINCES = (
    "北京", "天津", "上海", "重庆", "河北", "山西", "辽宁", "吉林", "黑龙江", "江苏", "浙江", "安徽", "福建", "江西",
    "山东", "河南", "湖北", "湖南", "广东", "海南", "四川", "贵州", "云南", "陕西", "甘肃", "青海", "台湾", "内蒙古",
    "广西", "西藏", "宁夏", "新疆", "香港", "澳门",
)
_DISTRICTS = (
    "浦东新区", "海淀区", "朝阳区", "黄浦区", "徐汇区", "静安区", "越秀区", "天河区", "福田区", "南山区", "西湖区",
    "余杭区", "武侯区", "锦江区", "青羊区", "鼓楼区", "玄武区", "建邺区", "番禺区", "顺德区",
)


class AddressCleaner:
    """地址清洗与标准化，支持中英文。"""

    COMPANY_SUFFIX_MAP = {
        r"有限公司": "有限公司",
        r"有限责任公司": "有限公司",
        r"股份有限?公司": "股份有限公司",
        r"\(?Co\.,? Ltd\.?\)?": "有限公司",
        r"\(?LTD\)?": "有限公司",
        r"\(?Inc\.?\)?": "公司",
        r"\(?Corp\.?\)?": "公司",
    }

    REMOVE_PATTERNS = (
        r"[（(][^）)]*[）)]",
        r"【[^】]*】",
        r"楼层?:?\s*[Ff]?\d+",
        r"栋|幢|座|号楼?\s*[A-Za-z0-9]+",
        r"室|单元|号房",
    )

    @classmethod
    def normalize(cls, value: str) -> str:
        if not value:
            return ""
        text = cls._fullwidth_to_halfwidth(value.strip()).lower()
        text = re.sub(r"[　\s]+", " ", text)
        text = re.sub(r"[、，,．.·\-_—]", "", text)
        for pattern, replacement in cls.COMPANY_SUFFIX_MAP.items():
            text = re.sub(pattern, replacement, text, flags=re.IGNORECASE)
        for pattern in cls.REMOVE_PATTERNS:
            text = re.sub(pattern, "", text)
        return re.sub(r"\s+", " ", text).strip()

    @staticmethod
    def _fullwidth_to_halfwidth(text: str) -> str:
        chars = []
        for char in text:
            code = ord(char)
            if 0xFF01 <= code <= 0xFF5E:
                chars.append(chr(code - 0xFEE0))
            elif code == 0x3000:
                chars.append(" ")
            else:
                chars.append(char)
        return "".join(chars)

    @classmethod
    def extract_region(cls, text: str) -> dict[str, str]:
        """提取省 / 市 / 区；英文文本直接返回空区域，避免无意义的行政区划匹配。"""
        empty = {"province": "", "city": "", "district": "", "address": text or ""}
        if not text or not any("\u4e00" <= char <= "\u9fff" for char in text):
            return empty
        province = next((item for item in _PROVINCES if item in text), "")
        district = next((item for item in _DISTRICTS if item in text), "")
        address = text
        for part in (province, district):
            if part:
                address = address.replace(part, "")
        return {"province": province, "city": "", "district": district, "address": address.strip()}

    @classmethod
    def extract_core_fingerprint(cls, text: str) -> str:
        """区/县 + 路名 + 门牌号，用来判断是否为同一地址。"""
        cleaned = cls.normalize(text)
        region = cls.extract_region(cleaned)
        road_pattern = (
            r"([\u4e00-\u9fa5]+(?:路|大道|大街|巷|弄|街|道|公路))"
            r"|([A-Za-z\s]+(?:Road|Rd|Street|St|Avenue|Ave|Lane|Ln|Drive|Dr|Boulevard|Blvd|Way|Court|Ct))"
        )
        roads = re.findall(road_pattern, cleaned, re.IGNORECASE)
        numbers = re.findall(r"(\d+(?:号|#)?)", cleaned)
        road = ""
        for chinese, english in roads:
            road = chinese or english
            if road:
                break
        parts = []
        if region["district"] and any("\u4e00" <= char <= "\u9fff" for char in region["district"]):
            parts.append(region["district"])
        if road:
            parts.append(road)
        if numbers:
            parts.append(numbers[0])
        return "".join(parts)


def _company_core(text: str) -> str:
    """去掉法律后缀、楼层门牌和路名，留下公司字号用于相似度比较。"""
    text = re.sub(r"\(?Co\.,? Ltd\.?\)?|LTD|Inc\.?|Corp\.?|LLC|LLP|Pte\.? Ltd\.?", "", text, flags=re.IGNORECASE)
    text = re.sub(r"[（(][^）)]*[）)]", "", text)
    text = re.sub(r"\b(?:Unit|Suite|Room|Floor|Building|Tower|Block|No\.?|#)\s*[\d\-]+", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\b\d+\s+(?:Road|Rd|Street|St|Avenue|Ave|Lane|Ln|Drive|Dr|Boulevard|Blvd|Way|Court|Ct)\b", "", text, flags=re.IGNORECASE)
    words = re.sub(r"\s+", " ", text).strip().split()
    return " ".join(words[:4])


def _phone(text: str) -> str:
    found = re.findall(r"1[3-9]\d{9}|0\d{2,3}-\d{7,8}|\d{3,4}-\d{7,8}", text)
    return found[0] if found else ""


def _score(query: str, candidate: dict) -> dict[str, int]:
    """一个候选的五维得分：核心指纹、行政区划、公司字号、编辑距离、电话。"""
    cleaned_query = AddressCleaner.normalize(query)
    cleaned_candidate = candidate["normalized_address"] or AddressCleaner.normalize(candidate["bl_title"])
    scores: dict[str, int] = {}

    fingerprint_query = AddressCleaner.extract_core_fingerprint(cleaned_query)
    fingerprint_candidate = AddressCleaner.extract_core_fingerprint(cleaned_candidate)
    if fingerprint_query and fingerprint_candidate:
        scores["core_fingerprint"] = 5 if (
            fingerprint_query == fingerprint_candidate
            or fingerprint_query in fingerprint_candidate
            or fingerprint_candidate in fingerprint_query
        ) else 0
    else:
        scores["core_fingerprint"] = 2

    if any("\u4e00" <= char <= "\u9fff" for char in cleaned_query):
        region_query = AddressCleaner.extract_region(cleaned_query)
        region_candidate = AddressCleaner.extract_region(cleaned_candidate)
        if any(region_query[key] for key in ("province", "city", "district")) and any(
            region_candidate[key] for key in ("province", "city", "district")
        ):
            scores["region_match"] = (
                2 * int(bool(region_query["province"]) and region_query["province"] == region_candidate["province"])
                + 2 * int(bool(region_query["city"]) and region_query["city"] == region_candidate["city"])
                + int(bool(region_query["district"]) and region_query["district"] == region_candidate["district"])
            )
        else:
            scores["region_match"] = 2
    else:
        scores["region_match"] = 2

    core_query = _company_core(cleaned_query)
    core_candidate = _company_core(cleaned_candidate)
    scores["company_name"] = int(fuzz.partial_ratio(core_query, core_candidate) / 100 * 50) if core_query and core_candidate else 0
    scores["edit_distance"] = int(fuzz.WRatio(cleaned_query, cleaned_candidate) / 100 * 30)

    phone_query = _phone(cleaned_query)
    phone_candidate = _phone(cleaned_candidate)
    if phone_query and phone_candidate:
        scores["phone_match"] = 10 if phone_query == phone_candidate else 0
    else:
        scores["phone_match"] = 5
    return scores


@lru_cache(maxsize=1)
def _arbitrator() -> ChatOpenAI:
    return ChatOpenAI(
        model=settings.chat_model,
        api_key=settings.openai_api_key,
        base_url=settings.openai_base_url,
        temperature=0.1,
        timeout=60,
        extra_body={"enable_thinking": False},
    )


def _arbitrate(query: str, candidate_a: dict, candidate_b: dict) -> dict:
    """两个候选分差很小时交给大模型判定；失败则退回规则评分更高者。"""
    prompt = (
        "你是一个公司信息匹配专家。请判断以下两个公司信息，哪个与用户输入的文本是同一家公司。\n\n"
        f"【用户输入的文本】\n{query}\n\n"
        f"【候选A】\n公司代码: {candidate_a['company_code']}\n公司信息: {candidate_a['bl_title']}\n\n"
        f"【候选B】\n公司代码: {candidate_b['company_code']}\n公司信息: {candidate_b['bl_title']}\n\n"
        '请按以下格式输出（只输出JSON）：\n{"decision": "A" 或 "B" 或 "REJECT", "reason": "简要判断理由", "confidence": 0-100}'
    )
    try:
        response = _arbitrator().invoke([
            SystemMessage(content="你是一个专业的信息匹配专家，只输出JSON格式结果。"),
            HumanMessage(content=prompt),
        ])
        content = response.content if isinstance(response.content, str) else str(response.content)
        found = re.search(r"\{.*\}", content, re.DOTALL)
        if found:
            return json.loads(found.group())
    except Exception:
        pass
    better = candidate_a if candidate_a["confidence"] >= candidate_b["confidence"] else candidate_b
    return {"decision": "A" if better is candidate_a else "B", "reason": "规则评分更高", "confidence": 60}


class Matcher:
    """一个站点（数据库）的公司与城市对照表。"""

    def __init__(self, domain: str | None):
        engine = engine_for(domain)
        with engine.connect() as connection:
            companies = [dict(row._mapping) for row in connection.execute(text(_COMPANIES_SQL))]
            cities = [dict(row._mapping) for row in connection.execute(text(_CITIES_SQL))]

        self.company_texts: list[str] = []
        self.company_meta: list[dict[str, str]] = []
        for row in companies:
            code = str(row.get("company_code") or "").strip()
            if not code or code.lower() == "nan":
                continue
            title = str(row.get("bl_title") or "")
            normalized = AddressCleaner.normalize(title)
            if not normalized:
                continue
            self.company_texts.append(normalized)
            self.company_meta.append({"company_code": code, "bl_title": title, "normalized_address": normalized})

        self.city_codes: list[str] = []
        self.city_titles: list[str] = []
        self.city_names: list[str] = []
        for row in cities:
            normalized = self._normalize_city_name(str(row.get("city_name") or ""))
            if not normalized:
                continue
            self.city_codes.append(str(row.get("city_code") or "").strip())
            self.city_titles.append(str(row.get("city_name") or ""))
            self.city_names.append(normalized)

    @staticmethod
    def _normalize_city_name(name: str) -> str:
        cleaned = AddressCleaner.normalize(name)
        for suffix in ("省", "市", "自治区", "特别行政区", "自治州", "地区", "盟"):
            if cleaned.endswith(suffix):
                cleaned = cleaned[: -len(suffix)]
                break
        return cleaned.strip().lower()

    def match_company(self, input_text: str) -> dict:
        empty = {"company_code": None, "confidence": 0, "status": "new", "reason": "无候选"}
        if not input_text or not self.company_texts:
            return empty
        query = AddressCleaner.normalize(input_text) or input_text.strip()
        if not query:
            return empty

        matches = process.extract(query, self.company_texts, scorer=fuzz.WRatio, limit=20)
        if len(matches) < 3:
            seen = {index for _, _, index in matches}
            for item in process.extract(query, self.company_texts, scorer=fuzz.QRatio, limit=20):
                if item[2] not in seen:
                    matches.append(item)
                    seen.add(item[2])

        candidates = [
            {**self.company_meta[index], "similarity_score": float(score)}
            for _, score, index in matches
        ]
        for candidate in candidates:
            candidate["confidence"] = sum(_score(query, candidate).values())
        candidates.sort(key=lambda item: item["confidence"], reverse=True)
        top = candidates[0]
        confidence = top["confidence"]
        top5 = candidates[:5]

        if confidence >= COMPANY_HIGH:
            return {"company_code": top["company_code"], "confidence": confidence, "status": "auto", "reason": f"评分 {confidence}，自动匹配", "candidates": top5}

        if confidence >= COMPANY_MEDIUM:
            if len(candidates) >= 2 and top["confidence"] - candidates[1]["confidence"] < 10:
                decision = _arbitrate(input_text, top, candidates[1])
                if decision.get("decision"):
                    target = top if decision["decision"] == "A" else candidates[1]
                    return {
                        "company_code": target["company_code"],
                        "confidence": decision.get("confidence", confidence),
                        "status": "auto_llm",
                        "reason": f"LLM 仲裁: {decision.get('reason', '')}",
                        "candidates": top5,
                    }
                return {"company_code": None, "confidence": confidence, "status": "manual", "reason": f"评分 {confidence}，LLM 判定两者均不匹配，需人工确认", "candidates": top5}
            return {"company_code": None, "confidence": confidence, "status": "manual", "reason": f"评分 {confidence}，需人工确认", "candidates": top5}

        return {"company_code": None, "confidence": confidence, "status": "new", "reason": f"评分 {confidence}，低于阈值", "candidates": top5}

    def match_city(self, input_text: str) -> dict:
        if not input_text or not input_text.strip():
            return {"city_code": None, "confidence": 0, "status": "error", "reason": "输入文本为空"}
        query = AddressCleaner.normalize(input_text).strip().lower() or input_text.strip().lower()

        for index, name in enumerate(self.city_names):
            if name == query:
                return {
                    "city_code": self.city_codes[index],
                    "confidence": 100,
                    "status": "auto",
                    "reason": "精确匹配",
                    "candidates": [{"city_code": self.city_codes[index], "city_name": self.city_titles[index], "similarity": 100}],
                }

        if not self.city_names:
            return {"city_code": None, "confidence": 0, "status": "new", "reason": "城市列表为空"}

        matches = process.extract(query, self.city_names, scorer=fuzz.WRatio, limit=5)
        if not matches:
            return {"city_code": None, "confidence": 0, "status": "new", "reason": "无候选匹配"}

        candidates = [
            {"city_code": self.city_codes[index], "city_name": self.city_titles[index], "normalized_name": name, "similarity": score}
            for name, score, index in matches
        ]
        top = candidates[0]
        confidence = top["similarity"]
        if confidence < CITY_MEDIUM:
            return {"city_code": None, "confidence": confidence, "status": "new", "reason": f"最高相似度 {confidence} 低于拒绝阈值 {CITY_MEDIUM}，未匹配", "candidates": []}
        if confidence >= CITY_HIGH:
            status, reason = "auto", f"评分 {confidence}，自动匹配"
        else:
            status, reason = "manual", f"评分 {confidence}，需人工确认"
        return {"city_code": top["city_code"], "confidence": confidence, "status": status, "reason": reason, "candidates": candidates[:5]}


_MATCHERS: dict[str, Matcher] = {}
_MATCH_LOCK = threading.Lock()


def _matcher(domain: str | None) -> Matcher:
    key = normalize_domain(domain)
    matcher = _MATCHERS.get(key)
    if matcher is None:
        with _MATCH_LOCK:
            matcher = _MATCHERS.get(key)
            if matcher is None:
                matcher = Matcher(domain)
                _MATCHERS[key] = matcher
    return matcher


def reload_matcher(domain: str | None) -> dict[str, int]:
    """公司/城市数据变更后重建缓存。"""
    with _MATCH_LOCK:
        _MATCHERS.pop(normalize_domain(domain), None)
    matcher = _matcher(domain)
    return {"companies": len(matcher.company_meta), "cities": len(matcher.city_names)}


def enrich_fields(data: dict, domain: str | None) -> dict:
    """给单证字段补上业务库编码；匹配服务不可用时只留空编码，不影响识别结果。"""
    if not isinstance(data, dict):
        return data
    targets = [
        (field, "company") for field in COMPANY_FIELDS if isinstance(data.get(field), str) and data[field].strip()
    ] + [
        (field, "city") for field in CITY_FIELDS if isinstance(data.get(field), str) and data[field].strip()
    ]
    if not targets:
        return data

    try:
        matcher = _matcher(domain)
    except Exception:
        matcher = None

    enriched = dict(data)
    for field, kind in targets:
        code = None
        if matcher is not None:
            result = matcher.match_company(data[field]) if kind == "company" else matcher.match_city(data[field])
            value = result.get("company_code" if kind == "company" else "city_code")
            if value and result.get("status") in ACCEPTED_STATUSES:
                code = value
        enriched[f"{field}_code"] = code
    return enriched
