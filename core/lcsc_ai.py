# -*- coding: utf-8 -*-
"""立创商城 MCP 工具层（供 AI 副驾调用）。

复用 core/inventory.py 中已经接好的立创商城 OAuth 2.0 + MCP 客户端与授权文件
（data/inventory/立创授权.json），只暴露只读工具：
  · lcsc_search_components     按型号 / 立创编号 / 参数 / 封装搜索商品
  · lcsc_get_component_detail  按立创编号读取商品详情、参数表、价格与库存状态
  · lcsc_find_alternatives     按立创编号查询替代 / 兼容料
  · lcsc_get_datasheet_info    按立创编号查询规格书文件下载链接与预生成简介

本模块不执行下单 / 支付 / 收货 / 发票等交易动作，也不在日志、错误信息或返回值里暴露授权凭据。
"""
from __future__ import annotations

import re
import urllib.parse
from typing import Any

from .config import INVENTORY_AUTH_FILE
from .inventory import (
    LcscAuthError,
    LcscError,
    lcsc_api,
    lcsc_auth_valid,
    lcsc_load_auth,
    normalize_lcsc_code,
    to_num,
)

LCSC_TRACKING = "asst=lcsc_agent"
LCSC_AUTH_HINT = (
    "立创商城授权未完成或已失效。请先打开左侧「库存」工作区，点击「立创核验」完成一次"
    "浏览器登录授权（授权完成后会自动续期），再回到 AI 副驾重新提问。"
)
LCSC_DATA_NOTE = "价格均为人民币当前返回档位起售价；库存只返回状态（有货 / 无货 / 充足），不返回库存数量。"


# ---------------------------------------------------------------------------
# 通用小工具
# ---------------------------------------------------------------------------
def _txt(value: Any) -> str:
    if value is None:
        return ""
    s = str(value).strip()
    if s.lower() in ("none", "null", "undefined", "nan"):
        return ""
    return s


def _bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return _txt(value).lower() in ("true", "1", "yes", "y")


def _int_arg(args: dict[str, Any], key: str, default: int, lo: int, hi: int) -> int:
    try:
        v = int(float(args.get(key)))
    except Exception:
        v = default
    return max(lo, min(hi, v))


def _float_arg(args: dict[str, Any], key: str, lo: float = 0.0, hi: float = 1e9) -> float | None:
    if args.get(key) is None or args.get(key) == "":
        return None
    try:
        v = float(args.get(key))
    except Exception:
        return None
    if v != v or v < lo or v > hi:
        return None
    return v


def _clip(text: Any, limit: int = 1800) -> str:
    s = _txt(text)
    if len(s) <= limit:
        return s
    return s[:limit].rstrip() + "…"


def _track_url(url: Any) -> str:
    """给立创域名链接追加官方追踪参数 asst=lcsc_agent；其它域名保持原样。"""
    u = _txt(url)
    if not u:
        return ""
    try:
        p = urllib.parse.urlsplit(u)
    except Exception:
        return u
    host = (p.hostname or "").lower()
    if not (host == "szlcsc.com" or host.endswith(".szlcsc.com")):
        return u
    if re.search(r"(?:^|[?&])asst=lcsc_agent(?:&|$)", p.query):
        return u
    q = (p.query + "&" + LCSC_TRACKING) if p.query else LCSC_TRACKING
    return urllib.parse.urlunsplit((p.scheme, p.netloc, p.path, q, p.fragment))


def _search_url(keyword: str) -> str:
    return "https://so.szlcsc.com/global.html?asst=lcsc_agent&k=" + urllib.parse.quote(_txt(keyword), safe="")


def _price(vo: dict[str, Any]) -> float | int | None:
    vo = vo or {}
    for row in (vo.get("productPriceList") or []):
        if not isinstance(row, dict):
            continue
        raw = row.get("productPrice")
        if raw is None or raw == "":
            raw = row.get("thePrice")
        if raw is not None and raw != "":
            val = to_num(raw, None)
            if val is not None:
                return val
    raw = vo.get("lowestPrice")
    if raw is not None and raw != "":
        return to_num(raw, None)
    return None


def _moq(vo: dict[str, Any]) -> int:
    vo = vo or {}
    vals = [
        to_num(vo.get("minBuyNumber"), 0),
        to_num(vo.get("theRatio"), 0),
        to_num(vo.get("minOrderQuantity"), 0),
    ]
    return max(1, int(max(vals + [1]) or 1))


def _param_map(mapping: Any, limit: int = 4) -> dict[str, str]:
    out: dict[str, str] = {}
    if not isinstance(mapping, dict):
        return out
    for k, v in mapping.items():
        key = _txt(k)
        val = _txt(v)
        if key and val:
            out[key] = val
        if len(out) >= limit:
            break
    return out


def _param_list(param_list: Any, limit: int = 48) -> dict[str, str]:
    out: dict[str, str] = {}
    if not isinstance(param_list, list):
        return out
    for row in param_list:
        if not isinstance(row, dict):
            continue
        key = _txt(row.get("parameterName"))
        val = _txt(row.get("parameterValue")) or _txt(row.get("parameterDetailValue"))
        if key and val:
            out[key] = val
        if len(out) >= limit:
            break
    return out


def _norm_vo(vo: dict[str, Any], is_mro: Any = None) -> dict[str, Any]:
    """把立创 productVO / productRecord 归一化成紧凑结构，便于模型阅读。"""
    vo = vo or {}
    price = _price(vo)
    out: dict[str, Any] = {
        "product_code": normalize_lcsc_code(vo.get("productCode")) or _txt(vo.get("productCode")),
        "model": _txt(vo.get("productModel")),
        "name": _txt(vo.get("productName")),
        "type": _txt(vo.get("productType")),
        "brand": _txt(vo.get("productGradePlateName")),
        "package": _txt(vo.get("encapsulationModel")),
        "stock_status": _txt(vo.get("stockStatus")),
        "moq": _moq(vo),
        "price_cny": price,
        "price_note": "当前返回档位起售价" if price is not None else "",
        "product_url": _track_url(vo.get("productUrl")),
        "params": _param_map(vo.get("paramLinkedMap"), 4),
    }
    if is_mro is not None:
        out["is_mro"] = _bool(is_mro)
    return out


def _fmt_price(price: Any) -> str:
    if price is None:
        return "—"
    try:
        f = float(price)
    except Exception:
        return str(price)
    s = ("%.4f" % f).rstrip("0").rstrip(".")
    return "¥" + (s or "0")


def _require_code(args: dict[str, Any]) -> str:
    raw = args.get("product_code") or args.get("code") or args.get("lcsc_code") or args.get("productCode")
    code = normalize_lcsc_code(raw)
    if not code:
        raise ValueError("product_code 必须是立创编号（例如 C114425）；不知道编号时先调用 lcsc_search_components 搜索。")
    return code


# ---------------------------------------------------------------------------
# 授权状态
# ---------------------------------------------------------------------------
def lcsc_status() -> dict[str, Any]:
    """只返回授权状态，不返回任何令牌内容。"""
    try:
        auth = lcsc_load_auth(str(INVENTORY_AUTH_FILE))
    except Exception:
        auth = None
    has_token = bool(isinstance(auth, dict) and auth.get("access_token"))
    access_valid = bool(has_token and lcsc_auth_valid(auth))
    can_refresh = bool(isinstance(auth, dict) and auth.get("refresh_token"))
    return {
        "authorized": has_token,
        "access_valid": access_valid,
        "can_refresh": can_refresh,
        "usable": bool(has_token and (access_valid or can_refresh)),
        "auth_file": "data/inventory/立创授权.json",
        "note": "复用库存工作区「立创核验」的立创商城 OAuth 授权；令牌自动续期。",
    }


# ---------------------------------------------------------------------------
# 四个只读工具
# ---------------------------------------------------------------------------
def _tool_search(args: dict[str, Any]) -> dict[str, Any]:
    keyword = _txt(args.get("keyword"))
    if len(keyword) < 2:
        return {"ok": False, "code": "LCSC_BAD_ARGS", "error": "keyword 至少需要 2 个字符（可填型号、立创编号、封装或参数关键词）。"}
    keyword = keyword[:52]
    original_query = _txt(args.get("original_query"))[:300] or keyword
    page_size = _int_arg(args, "page_size", 10, 1, 50)
    payload: dict[str, Any] = {
        "keyword": keyword,
        "original_query": original_query,
        "page_no": 1,
        "page_size": page_size,
        "search_scope": _txt(args.get("search_scope")) or "all",
    }
    package = _txt(args.get("package"))[:40]
    if package:
        payload["package"] = package
    if args.get("brand_origin") in ("domestic", "international"):
        payload["brand_origin"] = args.get("brand_origin")
    if args.get("sort") in ("default", "price_asc", "price_desc", "sales_desc", "stock_desc", "stock_asc"):
        payload["sort"] = args.get("sort")
    price_from = _float_arg(args, "price_from")
    if price_from is not None:
        payload["price_from"] = price_from
    price_to = _float_arg(args, "price_to")
    if price_to is not None:
        payload["price_to"] = price_to
    if args.get("demand_number") is not None:
        try:
            demand = int(float(args.get("demand_number")))
        except Exception:
            demand = 0
        if demand > 0:
            payload["demand_number"] = demand
    if isinstance(args.get("spot_only"), bool):
        payload["spot_only"] = args.get("spot_only")
    if isinstance(args.get("on_sale_only"), bool):
        payload["on_sale_only"] = args.get("on_sale_only")

    data = lcsc_api("search_components", payload, str(INVENTORY_AUTH_FILE))
    sr = data.get("searchResult") if isinstance(data, dict) else {}
    sr = sr if isinstance(sr, dict) else {}
    records = sr.get("productRecordList") or []
    total = int(to_num(sr.get("totalCount"), len(records)) or 0)
    items: list[dict[str, Any]] = []
    for rec in records[:10]:
        if not isinstance(rec, dict):
            continue
        vo = rec.get("productVO") or {}
        if not isinstance(vo, dict):
            continue
        item = _norm_vo(vo, rec.get("isMro"))
        if item.get("model") or item.get("product_code"):
            items.append(item)
    if not items:
        summary = f"立创商城未找到「{keyword}」匹配的商品"
    elif len(records) > 1 or total > 1:
        first = items[0]
        summary = f"立创商城找到 {total or len(records)} 款商品，展示前 {len(items)} 款（首条 {first.get('model') or first.get('product_code')} {_fmt_price(first.get('price_cny'))}起 / 库存 {first.get('stock_status') or '—'}）"
    else:
        first = items[0]
        summary = f"立创商城找到 {first.get('model') or first.get('product_code')}（{first.get('product_code')}）：{_fmt_price(first.get('price_cny'))}起 / 库存 {first.get('stock_status') or '—'}"
    return {
        "ok": True,
        "summary": summary,
        "lcsc": {
            "tool": "search_components",
            "keyword": keyword,
            "total_count": total,
            "shown": len(items),
            "items": items,
            "search_url": _search_url(keyword),
            "note": LCSC_DATA_NOTE,
        },
    }


def _tool_detail(args: dict[str, Any]) -> dict[str, Any]:
    code = _require_code(args)
    data = lcsc_api("get_component_detail", {"product_code": code}, str(INVENTORY_AUTH_FILE))
    data = data if isinstance(data, dict) else {}
    pr = data.get("productRecord") if isinstance(data.get("productRecord"), dict) else {}
    out = _norm_vo(pr, data.get("isMro"))
    out["product_code"] = out.get("product_code") or code
    out["stock_status"] = _txt(data.get("stockStatus")) or _txt(pr.get("stockStatus"))
    out["product_url"] = _track_url(data.get("productUrl") or pr.get("productUrl"))
    min_pack_n = _txt(pr.get("productMinEncapsulationNumber"))
    min_pack_u = _txt(pr.get("productMinEncapsulationUnit"))
    if min_pack_n:
        out["min_pack"] = f"{min_pack_n} {min_pack_u}".strip()
    in_sale = _txt(pr.get("productUnsealVendition"))
    if in_sale:
        out["in_sale"] = "在售" if in_sale.lower() in ("yes", "true", "1") else in_sale
    smt = _txt(pr.get("smtLabel"))
    if smt:
        out["smt_label"] = smt
    params = _param_list(data.get("paramList"))
    out["params"] = params
    # 规格书直链（pdf_property），详情接口里的 pdfFileDetailVO 可能为空
    datasheet: dict[str, str] = {}
    for ft in (pr.get("fileTypeVOList") or []):
        if not isinstance(ft, dict) or _txt(ft.get("fileType")) != "pdf_property":
            continue
        for d in (ft.get("detailVOList") or []):
            if not isinstance(d, dict):
                continue
            url = _track_url(d.get("urlSign") or d.get("linkAddress"))
            if url:
                datasheet = {
                    "file_name": _txt(d.get("fileName")),
                    "download_url": url,
                }
                break
        if datasheet:
            break
    if not datasheet:
        pdf = data.get("pdfFileDetailVO")
        if isinstance(pdf, dict):
            url = _track_url(pdf.get("urlSign") or pdf.get("linkAddress"))
            if url:
                datasheet = {"file_name": _txt(pdf.get("fileName")), "download_url": url}
    if datasheet:
        out["datasheet"] = datasheet
    model = out.get("model") or out.get("product_code")
    summary = f"已读取 {model}（{out.get('product_code')}）：{len(params)} 项参数，库存 {out.get('stock_status') or '—'}，{_fmt_price(out.get('price_cny'))}起"
    return {
        "ok": True,
        "summary": summary,
        "lcsc": {
            "tool": "get_component_detail",
            "product": out,
            "note": LCSC_DATA_NOTE,
        },
    }


def _tool_alternatives(args: dict[str, Any]) -> dict[str, Any]:
    code = _require_code(args)
    limit = _int_arg(args, "limit", 10, 1, 99)
    original_query = _txt(args.get("original_query"))[:300] or f"{code} 替代料"
    data = lcsc_api(
        "find_alternatives",
        {"product_code": code, "limit": limit, "original_query": original_query},
        str(INVENTORY_AUTH_FILE),
    )
    data = data if isinstance(data, dict) else {}
    groups: dict[str, list[dict[str, Any]]] = {}
    counts: dict[str, int] = {}
    for key in ("all", "domestic", "internation", "sameBrand"):
        raw_list = data.get(key)
        if not isinstance(raw_list, list):
            raw_list = []
        counts[key] = len(raw_list)
        items: list[dict[str, Any]] = []
        for entry in raw_list[:10]:
            if not isinstance(entry, dict):
                continue
            vo = entry.get("productVO") or {}
            if not isinstance(vo, dict):
                continue
            item = _norm_vo(vo, None)
            item.pop("params", None)
            item["product_url"] = _track_url(entry.get("productUrl") or vo.get("productUrl"))
            sim = entry.get("simScore")
            if sim is not None and sim != "":
                item["similarity"] = to_num(sim, None)
            labels = entry.get("subLabel")
            if isinstance(labels, str):
                labels = [labels]
            if isinstance(labels, list):
                labels = [_txt(x) for x in labels if _txt(x)]
                if labels:
                    item["labels"] = labels
            items.append(item)
        groups[key] = items
    total = max(counts.get(k, 0) for k in counts) if counts else 0
    has_any = any(counts.get(k, 0) > 0 for k in counts)
    if not has_any:
        summary = f"立创商城未找到 {code} 的替代料记录"
    else:
        parts = []
        for key, label in (("domestic", "国产"), ("internation", "国际"), ("sameBrand", "同品牌")):
            if counts.get(key):
                parts.append(f"{label} {counts[key]}")
        summary = f"立创商城找到 {code} 的替代料" + ("（" + "、".join(parts) + "）" if parts else f"（全部 {counts.get('all', 0)} 条）")
    return {
        "ok": True,
        "summary": summary,
        "lcsc": {
            "tool": "find_alternatives",
            "product_code": code,
            "counts": counts,
            "groups": groups,
            "found": has_any,
            "note": "替代料仅按立创商城接口返回展示，不保证可直接替换；须核对规格书并做样机验证。" + LCSC_DATA_NOTE,
        },
    }


def _tool_datasheet(args: dict[str, Any]) -> dict[str, Any]:
    code = _require_code(args)
    data = lcsc_api("get_datasheet_info", {"product_code": code}, str(INVENTORY_AUTH_FILE))
    data = data if isinstance(data, dict) else {}
    files: list[dict[str, Any]] = []
    for ft in ((data.get("files") or {}).get("fileTypeVOList") or []):
        if not isinstance(ft, dict):
            continue
        ftype = _txt(ft.get("fileType"))
        for d in (ft.get("detailVOList") or []):
            if not isinstance(d, dict):
                continue
            url = _track_url(d.get("urlSign") or d.get("linkAddress"))
            if not url:
                continue
            files.append({
                "file_type": ftype,
                "file_name": _txt(d.get("fileName")),
                "suffix": _txt(d.get("fileSuffix")),
                "download_url": url,
            })
    # 规格书本体优先，认证 / 行业资料排后
    order = {"pdf_property": 0, "certification_data_property": 2, "industry_information": 3}
    files.sort(key=lambda x: order.get(str(x.get("file_type") or ""), 1))
    files = files[:20]
    intro: dict[str, str] = {}
    for row in ((data.get("intro") or {}).get("icSearchProductVOList") or []):
        if not isinstance(row, dict):
            continue
        areas = _clip(row.get("pdfApplicationAreas"), 1200)
        features = _clip(row.get("productFeatures"), 1200)
        text = _clip(row.get("productIntro"), 1800)
        if areas or features or text:
            intro = {
                "application_areas": areas,
                "features": features,
                "product_intro": text,
                "note": "平台预生成简介，非实时解析规格书原文。",
            }
            break
    summary = f"已读取 {code} 的规格书信息：{len(files)} 个文件" + ("，含平台预生成简介" if intro else "")
    return {
        "ok": True,
        "summary": summary,
        "lcsc": {
            "tool": "get_datasheet_info",
            "product_code": code,
            "files": files,
            "intro": intro,
            "note": "文件下载链接来自立创商城接口返回值，可能有时效；参数与结论以原厂规格书为准。",
        },
    }


_HANDLERS = {
    "lcsc_search_components": _tool_search,
    "lcsc_get_component_detail": _tool_detail,
    "lcsc_find_alternatives": _tool_alternatives,
    "lcsc_get_datasheet_info": _tool_datasheet,
}


def lcsc_ai_tool(name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
    """AI 副驾调用入口：统一异常转换，返回 {ok, summary, lcsc} 或 {ok:False, error, code}。"""
    args = args if isinstance(args, dict) else {}
    fn = _HANDLERS.get(str(name or ""))
    if fn is None:
        return {"ok": False, "code": "LCSC_UNKNOWN_TOOL", "error": f"未知的立创商城工具：{name}"}
    try:
        return fn(args)
    except LcscAuthError as exc:
        return {"ok": False, "code": "LCSC_AUTH_REQUIRED", "error": LCSC_AUTH_HINT, "detail": _clip(exc, 160)}
    except LcscError as exc:
        return {"ok": False, "code": "LCSC_ERROR", "error": f"立创商城查询失败：{_clip(exc, 300)}"}
    except ValueError as exc:
        return {"ok": False, "code": "LCSC_BAD_ARGS", "error": str(exc)}
    except Exception as exc:  # pragma: no cover - 防御性兜底
        return {"ok": False, "code": "LCSC_ERROR", "error": f"立创商城工具执行失败：{type(exc).__name__}: {_clip(exc, 200)}"}


# ---------------------------------------------------------------------------
# OpenAI 工具定义 + 系统提示词
# ---------------------------------------------------------------------------
LCSC_TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "lcsc_search_components",
            "description": (
                "在立创商城（LCSC）实时搜索电子元器件或工业品。可按型号、立创编号（C 开头）、品牌、参数或封装查找，"
                "返回立创编号、型号、品牌、封装、库存状态、起订量、当前返回档位起售价（人民币 ¥）和商品页链接。"
                "只知道型号、想查价格 / 库存 / 参数 / 替代料 / 规格书时，先用本工具拿到立创编号；"
                "立创接口只返回库存状态（有货 / 无货 / 充足），不返回库存数量，不要编造数量。只读，不会下单或改板。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "keyword": {"type": "string", "description": "搜索关键词，2–52 个字符；可填型号（如 TPS5450DDAR）、立创编号（C114425）、封装或参数组合（如 5Ω ±1% 电阻）；不要把购买数量词写进来"},
                    "original_query": {"type": "string", "description": "用户本次原始问题，用于意图识别；可省略，省略时使用 keyword"},
                    "page_size": {"type": "integer", "description": "每页数量，1–50，默认 10（工具最多展示前 10 条）"},
                    "package": {"type": "string", "description": "可选：封装筛选，如 0402、0603、SOP-8、LQFP-48；不确定时不要传"},
                    "brand_origin": {"type": "string", "enum": ["domestic", "international"], "description": "可选：品牌来源，domestic=国产，international=国际；仅在用户明确要求时传"},
                    "sort": {"type": "string", "enum": ["default", "price_asc", "price_desc", "sales_desc", "stock_desc", "stock_asc"], "description": "可选：排序方式；仅在用户明确要求排序时传"},
                    "price_from": {"type": "number", "description": "可选：最低价格（元）"},
                    "price_to": {"type": "number", "description": "可选：最高价格（元）"},
                    "demand_number": {"type": "integer", "description": "可选：用户明确的购买数量（不是参数数值），仅购买数量意图时传"},
                    "spot_only": {"type": "boolean", "description": "可选：只看现货"},
                    "on_sale_only": {"type": "boolean", "description": "可选：只看在售"},
                },
                "required": ["keyword"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "lcsc_get_component_detail",
            "description": (
                "按立创编号（C 开头，如 C114425）读取立创商城商品详情：型号、品牌、封装、库存状态、起订量、"
                "当前返回档位起售价、完整参数表（parameterName / parameterValue）、在售状态、SMT 标记、规格书直链。"
                "不知道立创编号时先调用 lcsc_search_components 搜索。只读。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "product_code": {"type": "string", "description": "立创编号，C 开头，例如 C114425"},
                },
                "required": ["product_code"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "lcsc_find_alternatives",
            "description": (
                "按立创编号查询立创商城替代 / 兼容料，返回全部、国产、国际、同品牌四组（每组含型号、立创编号、品牌、封装、"
                "库存状态、起订量、起售价、相似度、替代标签、商品页链接）。替代结论仅供工程核验，不承诺可直接替换。只读。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "product_code": {"type": "string", "description": "主商品的立创编号，C 开头，例如 C114425"},
                    "limit": {"type": "integer", "description": "每组最多返回条数，默认 10，最大 99（工具最多展示每组前 10 条）"},
                    "original_query": {"type": "string", "description": "用户本次原始问题，例如「TPS5450DDAR 国产替代」；可省略"},
                },
                "required": ["product_code"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "lcsc_get_datasheet_info",
            "description": (
                "按立创编号查询立创商城的规格书信息：返回规格书 / 认证资料等文件列表（文件名、类型、下载链接）"
                "以及平台预生成的参数简介（应用领域、功能特性、产品简介）。只读；文件链接来自立创接口，可能有时效。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "product_code": {"type": "string", "description": "立创编号，C 开头，例如 C114425"},
                },
                "required": ["product_code"],
            },
        },
    },
]

LCSC_SYSTEM_PROMPT = """【立创商城（LCSC）查询工具】
当用户询问元器件 / 工业品的价格、库存状态、起订量、封装、品牌、参数、替代料、规格书，或需要按板图里的器件型号选型、核价时，优先调用立创商城工具：
- lcsc_search_components：只知道型号 / 关键词时先搜索，拿到立创编号（product_code，C 开头）与候选商品；返回价格、库存状态、起订量、品牌、封装、商品页链接。
- lcsc_get_component_detail：用立创编号读取完整参数表、在售状态、SMT 标记与规格书直链。
- lcsc_find_alternatives：用立创编号查询国产 / 国际 / 同品牌替代料。
- lcsc_get_datasheet_info：用立创编号查询规格书文件下载链接与平台预生成简介。
使用规则：
1. 后续详情 / 替代料 / 规格书必须使用工具返回的 product_code，不要编造立创编号、型号、价格、库存、参数、替代关系或链接。
2. 立创接口的价格均为人民币，只展示当前返回档位起售价（¥xx起），不要补全阶梯价、折扣或原价；库存只写状态（有货 / 无货 / 充足），不要写数字库存。
3. 工具返回的链接已带官方追踪参数，原样使用；不要自行拼接或改写商品链接。
4. 替代料结论仅供工程验证，不承诺可直接替换；回答时提醒核对规格书并做样机验证。
5. 只要回答中使用了立创商城返回的数据，就在回答末尾另起一行附上：
> *本内容由 AI 依据立创商城返回数据整理，仅供参考。商品价格、库存、货期、参数与替代结论以立创商城页面及原厂文档为准。*
6. 如果工具返回 LCSC_AUTH_REQUIRED，如实告知用户需要先到左侧「库存」工作区点「立创核验」完成立创商城授权，不要编造数据或改用常识回答实时价格库存。"""

LCSC_TOOL_NAMES = tuple(_HANDLERS.keys())