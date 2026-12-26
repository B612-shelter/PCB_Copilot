"""本地嘉立创 EDA 工程离线解析（只读）。

支持：
- `.eprj3`：文件夹工程里的项目描述文件，指向 `pcb/*.epcb2`（V3 日志格式）；
- `.eprj2`：SQLite 工程库，兼容库内 V3 日志与旧版 V2 位置数组日志。

解析结果会转换成 `core.board.normalize_jlc_raw` 需要的 raw 结构，
再复用现有归一化 / 铺铜 / 焊盘 / 规则预检逻辑，得到与实时同步一致的板图快照。
离线解析不修改工程文件，也不运行嘉立创实时 DRC。
"""
from __future__ import annotations

import json
import math
import os
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

from .board import finalize_snapshot, normalize_jlc_raw


class LocalProjectError(Exception):
    def __init__(self, message: str, code: str = "LOCAL_PARSE_ERROR") -> None:
        super().__init__(message)
        self.message = message
        self.code = code


SUPPORTED_LOCAL_EXTS = (".eprj3", ".eprj2")


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------
def _num(v: Any, default: float = 0.0) -> float:
    if isinstance(v, bool):
        return default
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return float(str(v).strip())
    except Exception:
        return default


def _oid_list(oid: Any) -> list[Any]:
    """V3 日志里 partId 类 id 是 JSON 数组字符串，例如 '["PAD_NET","e1","1","e2"]'。"""
    if isinstance(oid, list):
        return oid
    if isinstance(oid, str):
        s = oid.strip()
        if s.startswith("["):
            try:
                v = json.loads(s)
                if isinstance(v, list):
                    return v
            except Exception:
                pass
    return [oid]


def _oid_str(oid: Any) -> str:
    if isinstance(oid, str):
        return oid
    try:
        return json.dumps(oid, ensure_ascii=False, separators=(",", ":"))
    except Exception:
        return str(oid)


def _hole_width(hole: Any) -> float | None:
    """把 V2/V3 多种钻孔结构统一成孔径数值（mil）。"""
    if hole is None or hole is False:
        return None
    if isinstance(hole, dict):
        for key in ("width", "diameter", "diameterOuter", "size", "value"):
            if isinstance(hole.get(key), (int, float)) and float(hole[key]) > 0:
                return float(hole[key])
        return None
    if isinstance(hole, (list, tuple)):
        if len(hole) >= 2 and isinstance(hole[1], (int, float)) and float(hole[1]) > 0:
            return float(hole[1])
        return None
    if isinstance(hole, (int, float)) and float(hole) > 0:
        return float(hole)
    return None


def _normalize_shape(shape: Any) -> list[Any]:
    if isinstance(shape, list) and shape:
        return shape
    if isinstance(shape, dict):
        ptype = str(shape.get("padType") or shape.get("type") or "RECT").upper()
        w = _num(shape.get("width"), 0.0)
        h = _num(shape.get("height"), 0.0)
        if ptype in ("ELLIPSE", "OVAL", "ROUND", "CIRCLE"):
            return ["ELLIPSE", w or 12.0, h or 12.0]
        return ["RECT", w or 12.0, h or 12.0]
    return ["RECT", 12.0, 12.0]


def _rotate(x: float, y: float, angle_deg: float) -> tuple[float, float]:
    if abs(angle_deg) < 1e-9:
        return x, y
    rad = math.radians(angle_deg)
    c, s = math.cos(rad), math.sin(rad)
    return x * c - y * s, x * s + y * c


def _clean_text(v: Any) -> str:
    return v.strip() if isinstance(v, str) else ""


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


# ---------------------------------------------------------------------------
# V3 日志解析（.epcb2 / dataStr 以 DOCHEAD 开头的 .eprj2 / .epru）
# ---------------------------------------------------------------------------
def _parse_v3_docs(text: str) -> list[dict[str, Any]]:
    """按 DOCHEAD 切分内嵌文档，并按 (type,id) 的 ticket 重放最终状态。"""
    docs: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or "||" not in line:
            continue
        head_txt, rest = line.split("||", 1)
        try:
            head = json.loads(head_txt)
        except Exception:
            continue
        if not isinstance(head, dict):
            continue
        rest_s = rest.strip()
        data_txt = rest_s[:-1].rstrip() if rest_s.endswith("|") else rest_s
        data: Any = None
        if data_txt.strip():
            try:
                data = json.loads(data_txt)
            except Exception:
                data = None
        # 文档头：内层 JSON 带 docType + uuid
        if isinstance(data, dict) and data.get("docType") is not None and data.get("uuid"):
            cur = {
                "docType": str(data.get("docType")),
                "uuid": str(data.get("uuid")),
                "head": data,
                "items": {},
            }
            docs.append(cur)
            continue
        if cur is None:
            continue
        typ = str(head.get("type") or "")
        if not typ:
            continue
        oid = _oid_str(head.get("id"))
        key = (typ, oid)
        ticket = int(_num(head.get("ticket"), 0))
        old = cur["items"].get(key)
        if old is not None and ticket < old[0]:
            continue
        cur["items"][key] = (ticket, data if isinstance(data, dict) else data)
    return docs


def _doc_items(doc: dict[str, Any], typ: str) -> list[tuple[str, dict[str, Any]]]:
    out: list[tuple[str, dict[str, Any]]] = []
    for (t, oid), (_ticket, data) in doc.get("items", {}).items():
        if t == typ and isinstance(data, dict):
            out.append((oid, data))
    return out


def _doc_meta(doc: dict[str, Any] | None) -> dict[str, Any]:
    if not doc:
        return {}
    meta: dict[str, Any] = {}
    for oid, data in _doc_items(doc, "META"):
        if oid == "META" or isinstance(data, dict):
            if data:
                meta = data
                break
    if not meta.get("title") and doc.get("title"):
        meta = dict(meta)
        meta["title"] = doc.get("title")
    return meta


def _v3_pad_to_raw(
    pad: dict[str, Any],
    *,
    pad_id: str,
    net: str,
    x: float,
    y: float,
    rotation: float,
    number: str | None = None,
    layer: int | None = None,
) -> dict[str, Any]:
    hole = _hole_width(pad.get("hole"))
    default_pad = pad.get("defaultPad") or {}
    shape = _normalize_shape(default_pad)
    pad_num = str(number if number is not None else pad.get("num") or "")
    return {
        "id": pad_id,
        "number": pad_num,
        "net": str(net or ""),
        "x": x,
        "y": y,
        "shape": shape,
        "rotation": float(rotation),
        "layer": int(layer if layer is not None else (_num(pad.get("layerId"), 1))),
        "hole": hole,
    }


def _build_v3_raw(
    pcb_doc: dict[str, Any],
    docs_by_type: dict[str, dict[str, dict[str, Any]]],
) -> dict[str, Any]:
    # ---- 图层 ----
    raw_layers: list[dict[str, Any]] = []
    for oid, data in _doc_items(pcb_doc, "LAYER"):
        arr = _oid_list(oid)
        lid = _num(arr[1] if len(arr) > 1 else data.get("layerId"), -1)
        if lid < 0:
            continue
        raw_layers.append({
            "id": int(lid),
            "name": str(data.get("layerName") or f"Layer {int(lid)}"),
            "type": str(data.get("layerType") or ""),
            "layerStatus": 1 if data.get("use", True) else 0,
        })

    # ---- 板框 ----
    raw_polylines: list[dict[str, Any]] = []
    for oid, data in _doc_items(pcb_doc, "POLY"):
        is_outline = str(data.get("polyType") or "").upper() == "BOARD_OUTLINE" or int(_num(data.get("layerId"), -1)) == 11
        path = data.get("path")
        if is_outline and isinstance(path, (list, dict)):
            raw_polylines.append({"id": oid, "polygon": path})

    # ---- 元件实例属性（ATTR） ----
    comp_attrs: dict[str, dict[str, str]] = {}
    for _oid, data in _doc_items(pcb_doc, "ATTR"):
        parent = str(data.get("parentId") or "")
        key = str(data.get("key") or "")
        if parent and key:
            comp_attrs.setdefault(parent, {})[key] = str(data.get("value") if data.get("value") is not None else "")

    # ---- 焊盘网络（PAD_NET） ----
    pad_net_by_tuple: dict[tuple[str, str, str], str] = {}
    pad_net_by_local: dict[tuple[str, str], str] = {}
    for oid, data in _doc_items(pcb_doc, "PAD_NET"):
        arr = _oid_list(oid)
        if len(arr) < 4:
            continue
        comp_id = str(arr[1])
        pad_num = str(arr[2])
        local_id = str(arr[3])
        net = str(data.get("padNet") or data.get("netName") or "")
        if net:
            pad_net_by_tuple[(comp_id, pad_num, local_id)] = net
            pad_net_by_local[(comp_id, local_id)] = net

    # ---- 器件与焊盘 ----
    raw_components: list[dict[str, Any]] = []
    raw_pads: list[dict[str, Any]] = []

    for comp_id, cdata in _doc_items(pcb_doc, "COMPONENT"):
        c_attrs_raw = cdata.get("attrs") if isinstance(cdata.get("attrs"), dict) else {}
        device_uuid = ""
        dn = c_attrs_raw.get("DeviceName")
        if isinstance(dn, str) and dn.strip().startswith("{"):
            try:
                dn_obj = json.loads(dn)
                device_uuid = str(dn_obj.get("uuid") or "")
            except Exception:
                device_uuid = ""
        if not device_uuid:
            device_uuid = str(comp_attrs.get(comp_id, {}).get("Device") or c_attrs_raw.get("Device") or "")
        device_doc = docs_by_type.get("DEVICE", {}).get(device_uuid)
        dev_meta = _doc_meta(device_doc)
        dev_attrs = dev_meta.get("attributes") if isinstance(dev_meta.get("attributes"), dict) else {}

        fp_uuid = str(comp_attrs.get(comp_id, {}).get("Footprint") or dev_attrs.get("Footprint") or "")
        fp_doc = docs_by_type.get("FOOTPRINT", {}).get(fp_uuid)
        fp_meta = _doc_meta(fp_doc)
        fp_name = str(fp_meta.get("title") or "").strip()
        if not fp_name:
            fp_json = dev_attrs.get("FootprintName")
            if isinstance(fp_json, str) and fp_json.strip().startswith("{"):
                try:
                    fp_name = str(json.loads(fp_json).get("name") or "").strip()
                except Exception:
                    pass
        if not fp_name and fp_uuid and fp_uuid not in docs_by_type.get("FOOTPRINT", {}):
            fp_name = fp_uuid

        designator = str(comp_attrs.get(comp_id, {}).get("Designator") or dev_attrs.get("Designator") or "").strip()
        # 实例属性：器件库属性 + 当前实例属性（保留 Channel ID 等实例信息）
        other_props: dict[str, Any] = {}
        skip_dev = {
            "Supplier Part", "Manufacturer", "Manufacturer Part", "Supplier", "Add into BOM",
            "Convert to PCB", "Symbol", "Designator", "Footprint", "Name", "SymbolName", "FootprintName",
        }
        for k, v in dev_attrs.items():
            if k not in skip_dev and v not in (None, ""):
                other_props[str(k)] = v
        skip_inst = {"DeviceName", "Unique ID", "Group ID", "Reuse Block"}
        for k, v in c_attrs_raw.items():
            if k not in skip_inst and v not in (None, ""):
                other_props[str(k)] = v
        if fp_name:
            other_props["Footprint"] = fp_name

        comp_name = str(dev_attrs.get("LCSC Part Name") or c_attrs_raw.get("Name") or fp_name or "").strip()
        raw_components.append({
            "id": comp_id,
            "name": comp_name,
            "designator": designator or "(未标注)",
            "footprint": fp_name or "—",
            "layer": int(_num(cdata.get("layerId"), 1)),
            "x": _num(cdata.get("x"), 0.0),
            "y": _num(cdata.get("y"), 0.0),
            "rotation": _num(cdata.get("angle"), 0.0),
            "otherProperty": other_props,
            "manufacturer": str(dev_attrs.get("Manufacturer") or ""),
            "supplier": str(dev_attrs.get("Supplier") or ""),
            "supplierId": str(dev_attrs.get("Supplier Part") or ""),
            "addIntoBom": str(dev_attrs.get("Add into BOM") or "yes").strip().lower() not in ("no", "false", "0"),
        })

        if not fp_doc:
            continue
        comp_layer = int(_num(cdata.get("layerId"), 1))
        comp_x = _num(cdata.get("x"), 0.0)
        comp_y = _num(cdata.get("y"), 0.0)
        comp_angle = _num(cdata.get("angle"), 0.0)
        for local_pad_id, pdata in _doc_items(fp_doc, "PAD"):
            lx = _num(pdata.get("centerX"), 0.0)
            ly = _num(pdata.get("centerY"), 0.0)
            if comp_layer == 2:
                lx = -lx  # 底层器件镜像
            rx, ry = _rotate(lx, ly, comp_angle)
            pad_num = str(pdata.get("num") if pdata.get("num") is not None else "")
            net = pad_net_by_tuple.get((comp_id, pad_num, local_pad_id)) or pad_net_by_local.get((comp_id, local_pad_id)) or str(pdata.get("netName") or "")
            raw_pads.append(_v3_pad_to_raw(
                pdata,
                pad_id=comp_id + local_pad_id,
                net=net,
                x=comp_x + rx,
                y=comp_y + ry,
                rotation=comp_angle + _num(pdata.get("padAngle"), 0.0),
                number=pad_num,
                layer=int(_num(pdata.get("layerId"), comp_layer)),
            ))

    # PCB 独立焊盘（不属于封装器件的焊盘 / 安装孔）
    for pad_id, pdata in _doc_items(pcb_doc, "PAD"):
        raw_pads.append(_v3_pad_to_raw(
            pdata,
            pad_id=pad_id,
            net=str(pdata.get("netName") or ""),
            x=_num(pdata.get("centerX"), 0.0),
            y=_num(pdata.get("centerY"), 0.0),
            rotation=_num(pdata.get("padAngle"), 0.0),
            number=str(pdata.get("num") if pdata.get("num") is not None else ""),
            layer=int(_num(pdata.get("layerId"), 1)),
        ))

    # ---- 走线 / 过孔 ----
    raw_tracks: list[dict[str, Any]] = []
    for oid, data in _doc_items(pcb_doc, "LINE"):
        if data.get("startX") is None or data.get("endX") is None:
            continue
        raw_tracks.append({
            "id": oid,
            "net": str(data.get("netName") or ""),
            "layer": int(_num(data.get("layerId"), 1)),
            "x1": _num(data.get("startX"), 0.0),
            "y1": _num(data.get("startY"), 0.0),
            "x2": _num(data.get("endX"), 0.0),
            "y2": _num(data.get("endY"), 0.0),
            "width": _num(data.get("width"), 10.0),
        })

    raw_vias: list[dict[str, Any]] = []
    for oid, data in _doc_items(pcb_doc, "VIA"):
        raw_vias.append({
            "id": oid,
            "net": str(data.get("netName") or ""),
            "x": _num(data.get("centerX"), 0.0),
            "y": _num(data.get("centerY"), 0.0),
            "diameter": _num(data.get("viaDiameter"), 24.0),
            "hole": _num(data.get("holeDiameter"), 12.0),
        })

    # ---- 铺铜：边框 POUR + 实际填充 POURED ----
    raw_pours: list[dict[str, Any]] = []
    for pour_id, data in _doc_items(pcb_doc, "POUR"):
        pt = data.get("pourType") if isinstance(data.get("pourType"), dict) else {}
        raw_pours.append({
            "id": pour_id,
            "net": str(data.get("netName") or ""),
            "layer": int(_num(data.get("layerId"), 1)),
            "name": str(data.get("name") or ""),
            "priority": int(_num(data.get("order"), 0)),
            "fill_method": str(pt.get("pourType") or ""),
            "line_width": _num(data.get("width"), 0.2),
            "preserve_silos": bool(data.get("keepIsland")),
            "complex_polygon": data.get("path") or [],
        })

    raw_poured: list[dict[str, Any]] = []
    for oid, data in _doc_items(pcb_doc, "POURED"):
        arr = _oid_list(oid)
        pour_id = str(arr[1]) if len(arr) > 1 else str(data.get("pourPrimitiveId") or "")
        rings: list[Any] = []
        first_id = ""
        first_stroke = 0.0
        for f in data.get("pourFill") or []:
            if not isinstance(f, dict) or f.get("fill") is False:
                continue
            path = f.get("path")
            if path is None:
                continue
            if not first_id:
                first_id = str(f.get("id") or "")
                first_stroke = _num(f.get("strokeWidth"), 0.0)
            if isinstance(path, list):
                # POURED 的 path 是「多条环」的数组；合并到同一个填充对象里，
                # 与嘉立创实时快照的「每块铺铜一个 fill（含全部外环/孔洞/孤岛）」保持一致。
                rings.extend(path)
            else:
                rings.append(path)
        if rings:
            raw_poured.append({
                "pour_id": pour_id,
                "fills": [{
                    "id": first_id,
                    "fill": True,
                    "path": rings,
                    "line_width": first_stroke,
                }],
            })

    # ---- 独立实心填充铜皮 ----
    raw_fills: list[dict[str, Any]] = []
    for oid, data in _doc_items(pcb_doc, "FILL"):
        path = data.get("path")
        if not isinstance(path, (list, dict)):
            continue
        raw_fills.append({
            "id": oid,
            "net": str(data.get("netName") or ""),
            "layer": int(_num(data.get("layerId"), 1)),
            "line_width": _num(data.get("width"), 0.0),
            "complex_polygon": path,
        })

    # ---- 网络 ----
    raw_nets: list[dict[str, Any]] = []
    for oid, data in _doc_items(pcb_doc, "NET"):
        arr = _oid_list(oid)
        name = str(arr[1]) if len(arr) > 1 and arr[1] not in (None, "") else str(data.get("name") or "")
        if not name:
            continue
        color = data.get("specialColor") if isinstance(data.get("specialColor"), str) else None
        raw_nets.append({"name": name, "color": color})

    return {
        "polylines": raw_polylines,
        "components": raw_components,
        "pads": raw_pads,
        "tracks": raw_tracks,
        "vias": raw_vias,
        "pours": raw_pours,
        "poured": raw_poured,
        "fills": raw_fills,
        "nets": raw_nets,
        "layers": raw_layers,
        "drc": {},
        "poured_count": len(raw_poured),
        "tracks_total": len(raw_tracks),
    }


# ---------------------------------------------------------------------------
# .eprj3
# ---------------------------------------------------------------------------
def _load_eprj3(path: Path, pcb_uuid: str | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
    try:
        descriptor = json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception as exc:
        raise LocalProjectError(f"无法读取 .eprj3 工程描述文件：{exc}") from exc
    if not isinstance(descriptor, dict):
        raise LocalProjectError("工程描述文件格式不正确（.eprj3 应为 JSON）")

    project_name = str(descriptor.get("name") or path.stem or "未命名工程").strip()
    project_uuid = str(descriptor.get("uuid") or descriptor.get("owner_uuid") or "")
    profile = descriptor.get("profile") if isinstance(descriptor.get("profile"), dict) else {}
    pcb_entries: list[dict[str, Any]] = []
    pcbs = profile.get("pcbs")
    if isinstance(pcbs, dict):
        pcb_entries = [v for v in pcbs.values() if isinstance(v, dict)]
    elif isinstance(pcbs, list):
        pcb_entries = [v for v in pcbs if isinstance(v, dict)]
    pcb_entries.sort(key=lambda x: int(_num(x.get("zIndex"), 0)))

    pcb_dir = path.parent / "pcb"
    candidates: list[Path] = []
    for entry in pcb_entries:
        title = str(entry.get("title") or "").strip()
        if title:
            p = pcb_dir / f"{title}.epcb2"
            if p.exists():
                candidates.append(p)
        source = str(entry.get("source") or "").strip()
        if source:
            p = Path(source)
            if not p.is_absolute():
                p = path.parent / p
            if p.exists() and p.is_file():
                candidates.append(p)
    if pcb_dir.exists():
        for p in sorted(pcb_dir.glob("*.epcb2")):
            if p not in candidates:
                candidates.append(p)
    if not candidates:
        raise LocalProjectError("这个 .eprj3 工程里没有找到 PCB 文件（pcb/*.epcb2）")

    # 优先匹配指定 PCB uuid；其次 profile.pcbs 第一块板；否则回退为第一个含 PCB 文档的 .epcb2
    preferred_uuid = str(pcb_uuid or "").strip() or (str(pcb_entries[0].get("uuid") or "") if pcb_entries else "")
    selected_path: Path | None = None
    selected_doc: dict[str, Any] | None = None
    selected_docs: list[dict[str, Any]] = []
    fallback: tuple[Path, dict[str, Any], list[dict[str, Any]]] | None = None
    for p in candidates:
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except Exception:
            continue
        docs = _parse_v3_docs(text)
        pcb_docs = [d for d in docs if d["docType"] == "PCB"]
        if not pcb_docs:
            continue
        chosen = next((d for d in pcb_docs if preferred_uuid and d["uuid"] == preferred_uuid), None)
        if chosen is not None:
            selected_path, selected_doc, selected_docs = p, chosen, docs
            break
        if fallback is None:
            fallback = (p, pcb_docs[-1], docs)
    if selected_doc is None and fallback is not None:
        selected_path, selected_doc, selected_docs = fallback
    if selected_path is None or selected_doc is None:
        raise LocalProjectError("未能从 .eprj3 工程的 PCB 文件里解析出 PCB 文档（文件可能为空或格式已变化）")

    # 如果封装/器件库文档在其它 .epcb2 里，补全映射
    docs_by_type: dict[str, dict[str, dict[str, Any]]] = {"FOOTPRINT": {}, "DEVICE": {}}
    for d in selected_docs:
        if d["docType"] in ("FOOTPRINT", "DEVICE"):
            docs_by_type.setdefault(d["docType"], {})[d["uuid"]] = d

    raw = _build_v3_raw(selected_doc, docs_by_type)
    pcb_meta = _doc_meta(selected_doc)
    per_entry = next((e for e in pcb_entries if str(e.get("uuid") or "") == selected_doc["uuid"]), {})
    board_uuid = str(per_entry.get("board") or pcb_meta.get("board") or "")
    boards = profile.get("boards") if isinstance(profile.get("boards"), dict) else {}
    board_title = ""
    if board_uuid and isinstance(boards.get(board_uuid), dict):
        board_title = str(boards[board_uuid].get("title") or "")
    if not board_title:
        board_title = str(per_entry.get("title") or pcb_meta.get("title") or selected_doc["uuid"])
    pcb_title = str(pcb_meta.get("title") or selected_path.stem)
    raw["project"] = {"name": project_name, "uuid": project_uuid}
    raw["pcb"] = {"uuid": selected_doc["uuid"], "board": board_title, "name": pcb_title}
    meta = {
        "format": "eprj3",
        "project_name": project_name,
        "project_uuid": project_uuid,
        "board_name": board_title,
        "pcb_name": pcb_title,
        "pcb_uuid": selected_doc["uuid"],
        "file_path": str(path),
        "pcb_file": str(selected_path),
    }
    return raw, meta


# ---------------------------------------------------------------------------
# V2 位置数组日志（旧版 .eprj2）
# ---------------------------------------------------------------------------
def _parse_v2_lines(data_str: str) -> list[list[Any]]:
    out: list[list[Any]] = []
    for raw_line in (data_str or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except Exception:
            continue
        if isinstance(row, list) and row:
            out.append(row)
    return out


def _parse_v2_footprint(data_str: str) -> dict[str, Any]:
    """解析 V2 封装文档的 PAD 定义（局部坐标）。"""
    pads: list[dict[str, Any]] = []
    info: dict[str, Any] = {"title": "", "pads": pads}
    for row in _parse_v2_lines(data_str):
        typ = str(row[0] or "")
        if typ == "PAD" and len(row) >= 11:
            # ["PAD", id, 0, netName, layerId, num, centerX, centerY, padAngle,
            #  hole, shape, ...]
            pads.append({
                "id": str(row[1] or ""),
                "net": str(row[3] or "") if len(row) > 3 and isinstance(row[3], str) else "",
                "layer": int(_num(row[4], 1)),
                "num": str(row[5] if row[5] is not None else ""),
                "x": _num(row[6], 0.0),
                "y": _num(row[7], 0.0),
                "padAngle": _num(row[8], 0.0),
                "hole": _hole_width(row[9]),
                "shape": _normalize_shape(row[10]),
            })
    return info


def _load_eprj2(path: Path, pcb_uuid: str | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
    try:
        uri = "file:" + quote(str(path.resolve()).replace("\\", "/")) + "?mode=ro"
        con = sqlite3.connect(uri, uri=True)
        con.row_factory = sqlite3.Row
    except Exception as exc:
        raise LocalProjectError(f"无法打开 .eprj2 工程（需要 SQLite 格式）：{exc}") from exc

    try:
        cur = con.cursor()
        tables = {r[0] for r in cur.execute("select name from sqlite_master where type='table'")}
        if "documents" not in tables:
            raise LocalProjectError("这个 .eprj2 文件不是有效的嘉立创 EDA 工程（缺少 documents 表）")

        project_name = path.stem or "未命名工程"
        project_uuid = ""
        board_name = ""
        boards_json: list[dict[str, Any]] = []
        if "projects" in tables:
            prow = cur.execute("select * from projects limit 1").fetchone()
            if prow:
                pd = dict(prow)
                project_name = str(pd.get("name") or project_name).strip()
                project_uuid = str(pd.get("uuid") or "")
                try:
                    bj = json.loads(pd.get("boards") or "[]")
                    if isinstance(bj, list):
                        boards_json = [b for b in bj if isinstance(b, dict)]
                except Exception:
                    boards_json = []
        preferred_pcb = str(pcb_uuid or "").strip() or ""
        preferred_board_name = ""
        if preferred_pcb:
            for b in boards_json:
                if str(b.get("pcb") or "") == preferred_pcb:
                    preferred_board_name = str(b.get("name") or "")
                    break
        else:
            for b in boards_json:
                if b.get("pcb"):
                    preferred_pcb = str(b.get("pcb"))
                    preferred_board_name = str(b.get("name") or "")
                    break

        doc_rows = cur.execute(
            "select uuid,title,display_title,dataStr from documents where docType=3"
        ).fetchall()
        if not doc_rows:
            # 兼容 docType 存成字符串的版本
            doc_rows = cur.execute(
                "select uuid,title,display_title,dataStr from documents where lower(cast(docType as text))='3'"
            ).fetchall()
        if not doc_rows:
            raise LocalProjectError("这个 .eprj2 工程里没有找到 PCB 文档")
        pcb_row = None
        if preferred_pcb:
            pcb_row = next((r for r in doc_rows if str(r["uuid"]) == preferred_pcb), None)
        if pcb_row is None:
            pcb_row = doc_rows[0]
        pcb_uuid = str(pcb_row["uuid"] or "")
        data_str = pcb_row["dataStr"] or ""
        pcb_title = str(pcb_row["display_title"] or pcb_row["title"] or "PCB")
        board_title = preferred_board_name or str(pcb_row["title"] or pcb_title)

        # 库内可能是新 V3 日志，也可能是旧 V2 位置数组
        if data_str.lstrip().startswith("{") or "||" in data_str[:2000]:
            docs = _parse_v3_docs(data_str)
            pcb_docs = [d for d in docs if d["docType"] == "PCB"]
            if pcb_docs:
                pcb_doc = next((d for d in pcb_docs if d["uuid"] == pcb_uuid), pcb_docs[-1])
                docs_by_type: dict[str, dict[str, dict[str, Any]]] = {"FOOTPRINT": {}, "DEVICE": {}}
                for d in docs:
                    if d["docType"] in ("FOOTPRINT", "DEVICE"):
                        docs_by_type.setdefault(d["docType"], {})[d["uuid"]] = d

                # 新版本 .eprj2：库文档也使用 V3 日志时，从 components / devices 行补全封装与器件文档
                def _absorb_v3_rows(rows: Any, fallback_type: str = "") -> None:
                    for row in rows:
                        u = str(row["uuid"] or "")
                        ds = row["dataStr"] or ""
                        if not u or not isinstance(ds, str):
                            continue
                        head_ds = ds[:2000]
                        if "||" not in head_ds and not ds.lstrip().startswith("{"):
                            continue
                        parsed = _parse_v3_docs(ds)
                        title_hint = str(dict(row).get("display_title") or dict(row).get("title") or "").strip()
                        for d in parsed:
                            dt = d["docType"]
                            if dt in ("FOOTPRINT", "DEVICE") and d["uuid"] not in docs_by_type.setdefault(dt, {}):
                                if title_hint and not d.get("title"):
                                    d["title"] = title_hint
                                docs_by_type[dt][d["uuid"]] = d

                if "components" in tables:
                    try:
                        comp_cols = {r[1] for r in cur.execute("PRAGMA table_info(components)")}
                        if {"uuid", "dataStr"} <= comp_cols:
                            title_sel = "display_title" if "display_title" in comp_cols else "'' as display_title"
                            title_sel2 = "title" if "title" in comp_cols else "'' as title"
                            _absorb_v3_rows(cur.execute(
                                f"select uuid,{title_sel},{title_sel2},dataStr from components"
                            ).fetchall())
                    except Exception:
                        pass
                if "devices" in tables:
                    try:
                        dev_cols = {r[1] for r in cur.execute("PRAGMA table_info(devices)")}
                        if {"uuid", "dataStr"} <= dev_cols:
                            title_sel = "display_title" if "display_title" in dev_cols else "'' as display_title"
                            title_sel2 = "title" if "title" in dev_cols else "'' as title"
                            _absorb_v3_rows(cur.execute(
                                f"select uuid,{title_sel},{title_sel2},dataStr from devices"
                            ).fetchall())
                    except Exception:
                        pass

                # attributes 表里的器件属性作为 DEVICE 文档的后备（V3 库常见）
                if "attributes" in tables:
                    try:
                        attrs_by_dev: dict[str, dict[str, str]] = {}
                        for r in cur.execute("select device_uuid,key,value from attributes"):
                            du = str(r["device_uuid"] or "")
                            k = str(r["key"] or "")
                            if du and k:
                                attrs_by_dev.setdefault(du, {})[k] = str(r["value"] if r["value"] is not None else "")
                        for du, db_attrs in attrs_by_dev.items():
                            dev_doc = docs_by_type["DEVICE"].get(du)
                            if dev_doc is None:
                                docs_by_type["DEVICE"][du] = {
                                    "docType": "DEVICE",
                                    "uuid": du,
                                    "head": {},
                                    "title": "",
                                    "items": {("META", "META"): (0, {"attributes": db_attrs})},
                                }
                            else:
                                meta = _doc_meta(dev_doc)
                                merged = dict(db_attrs)
                                merged.update(meta.get("attributes") or {})
                                if merged:
                                    dev_doc.setdefault("items", {})[("META", "META")] = (0, {"attributes": merged})
                    except Exception:
                        pass

                raw = _build_v3_raw(pcb_doc, docs_by_type)
                raw["project"] = {"name": project_name, "uuid": project_uuid}
                raw["pcb"] = {"uuid": pcb_uuid, "board": board_title, "name": pcb_title}
                meta = {
                    "format": "eprj2",
                    "project_name": project_name,
                    "project_uuid": project_uuid,
                    "board_name": board_title,
                    "pcb_name": pcb_title,
                    "pcb_uuid": pcb_uuid,
                    "file_path": str(path),
                    "pcb_file": "",
                }
                return raw, meta

        # ---- 旧版 V2 位置数组日志 ----
        rows = _parse_v2_lines(data_str)
        comp_rows: dict[str, dict[str, Any]] = {}
        attrs_by_parent: dict[str, dict[str, str]] = {}
        pad_net_by_tuple: dict[tuple[str, str, str], str] = {}
        pad_net_by_local: dict[tuple[str, str], str] = {}
        for row in rows:
            typ = str(row[0] or "")
            if typ == "COMPONENT" and len(row) >= 8:
                cid = str(row[1] or "")
                comp_rows[cid] = {
                    "id": cid,
                    "layer": int(_num(row[3], 1)),
                    "x": _num(row[4], 0.0),
                    "y": _num(row[5], 0.0),
                    "angle": _num(row[6], 0.0),
                    "attrs": row[7] if isinstance(row[7], dict) else {},
                }
            elif typ == "ATTR" and len(row) >= 9:
                parent = str(row[3] or "")
                key = str(row[7] or "")
                if parent and key:
                    attrs_by_parent.setdefault(parent, {})[key] = str(row[8] if row[8] is not None else "")
            elif typ == "PAD_NET" and len(row) >= 5:
                cid = str(row[1] or "")
                pad_num = str(row[2] if row[2] is not None else "")
                net = str(row[3] or "")
                local_id = str(row[4] or "")
                if net:
                    pad_net_by_tuple[(cid, pad_num, local_id)] = net
                    pad_net_by_local[(cid, local_id)] = net

        # 器件库属性
        dev_attrs: dict[str, dict[str, str]] = {}
        if "attributes" in tables:
            try:
                for r in cur.execute("select device_uuid,key,value from attributes"):
                    du = str(r["device_uuid"] or "")
                    k = str(r["key"] or "")
                    if du and k:
                        dev_attrs.setdefault(du, {})[k] = str(r["value"] if r["value"] is not None else "")
            except Exception:
                dev_attrs = {}

        fp_meta_by_uuid: dict[str, dict[str, Any]] = {}
        if "components" in tables:
            for r in cur.execute("select uuid,title,display_title,dataStr from components where docType=4"):
                u = str(r["uuid"] or "")
                if u:
                    fp_meta_by_uuid[u] = {
                        "name": str(r["display_title"] or r["title"] or "").strip(),
                        "data": r["dataStr"] or "",
                    }
        fp_cache: dict[str, dict[str, Any]] = {}

        def get_fp(uuid_or_name: str) -> dict[str, Any] | None:
            key = str(uuid_or_name or "").strip()
            if not key:
                return None
            if key in fp_cache:
                return fp_cache[key]
            row = fp_meta_by_uuid.get(key)
            if not row:
                # 有些 ATTR 里存的是封装名而不是 uuid
                for u, m in fp_meta_by_uuid.items():
                    if m.get("name") == key or m.get("name", "").lower() == key.lower():
                        row = m
                        break
            if not row:
                return None
            parsed = _parse_v2_footprint(row.get("data") or "")
            parsed["name"] = row.get("name") or key
            fp_cache[key] = parsed
            return parsed

        raw_layers: list[dict[str, Any]] = []
        raw_polylines: list[dict[str, Any]] = []
        raw_components: list[dict[str, Any]] = []
        raw_pads: list[dict[str, Any]] = []
        raw_tracks: list[dict[str, Any]] = []
        raw_vias: list[dict[str, Any]] = []
        raw_pours: list[dict[str, Any]] = []
        raw_poured: list[dict[str, Any]] = []
        raw_fills: list[dict[str, Any]] = []
        raw_nets: list[dict[str, Any]] = []

        for row in rows:
            typ = str(row[0] or "")
            if typ == "LAYER" and len(row) >= 5:
                # ["LAYER", layerId, layerType, layerName, useFlag, ...]
                raw_layers.append({
                    "id": int(_num(row[1], -1)),
                    "type": str(row[2] or ""),
                    "name": str(row[3] or f"Layer {row[1]}"),
                    "layerStatus": 1 if _num(row[4], 0) else 0,
                })
            elif typ == "POLY" and len(row) >= 7:
                layer_id = int(_num(row[4], -1))
                if layer_id == 11 and isinstance(row[6], (list, dict)):
                    raw_polylines.append({"id": str(row[1] or ""), "polygon": row[6]})
            elif typ == "LINE" and len(row) >= 10:
                raw_tracks.append({
                    "id": str(row[1] or ""),
                    "net": str(row[3] or ""),
                    "layer": int(_num(row[4], 1)),
                    "x1": _num(row[5], 0.0), "y1": _num(row[6], 0.0),
                    "x2": _num(row[7], 0.0), "y2": _num(row[8], 0.0),
                    "width": _num(row[9], 10.0),
                })
            elif typ == "VIA" and len(row) >= 9:
                raw_vias.append({
                    "id": str(row[1] or ""),
                    "net": str(row[3] or ""),
                    "x": _num(row[5], 0.0), "y": _num(row[6], 0.0),
                    "hole": _num(row[7], 12.0),
                    "diameter": _num(row[8], 24.0),
                })
            elif typ == "POUR" and len(row) >= 9:
                pour_type = row[9] if len(row) > 9 and isinstance(row[9], list) and row[9] else []
                raw_pours.append({
                    "id": str(row[1] or ""),
                    "net": str(row[3] or ""),
                    "layer": int(_num(row[4], 1)),
                    "line_width": _num(row[5], 0.2),
                    "name": str(row[6] or ""),
                    "priority": int(_num(row[7], 0)),
                    "complex_polygon": row[8] if isinstance(row[8], (list, dict)) else [],
                    "fill_method": str(pour_type[0]) if pour_type else "",
                    "preserve_silos": bool(row[10]) if len(row) > 10 else False,
                })
            elif typ == "FILL" and len(row) >= 8:
                path = row[7] if len(row) > 7 else None
                if isinstance(path, (list, dict)):
                    raw_fills.append({
                        "id": str(row[1] or ""),
                        "net": str(row[3] or ""),
                        "layer": int(_num(row[4], 1)),
                        "line_width": _num(row[5], 0.0),
                        "complex_polygon": path,
                    })
            elif typ == "PAD" and len(row) >= 11:
                # PCB 顶层独立焊盘：位置为绝对坐标，index3 为网络
                layer_id = int(_num(row[4], 1))
                hole = _hole_width(row[9])
                raw_pads.append({
                    "id": str(row[1] or ""),
                    "number": str(row[5] if row[5] is not None else ""),
                    "net": str(row[3] or ""),
                    "x": _num(row[6], 0.0),
                    "y": _num(row[7], 0.0),
                    "shape": _normalize_shape(row[10]),
                    "rotation": _num(row[8], 0.0),
                    "layer": layer_id,
                    "hole": hole,
                })
            elif typ == "NET" and len(row) >= 2:
                name = str(row[1] or "")
                if name:
                    raw_nets.append({"name": name, "color": row[2] if len(row) > 2 and isinstance(row[2], str) else None})

        for cid, cdata in comp_rows.items():
            c_attrs = cdata["attrs"]
            cattrs = attrs_by_parent.get(cid, {})
            designator = str(cattrs.get("Designator") or c_attrs.get("Designator") or "").strip()
            device_uuid = str(cattrs.get("Device") or c_attrs.get("Device") or "")
            if not device_uuid:
                dn = c_attrs.get("DeviceName")
                if isinstance(dn, str) and dn.strip().startswith("{"):
                    try:
                        device_uuid = str(json.loads(dn).get("uuid") or "")
                    except Exception:
                        pass
            device_attrs = dev_attrs.get(device_uuid, {})
            fp_ref = str(cattrs.get("Footprint") or c_attrs.get("Footprint") or device_attrs.get("Footprint") or "")
            fp = get_fp(fp_ref)
            fp_name = ""
            if fp:
                fp_name = str(fp.get("name") or "")
            elif fp_ref:
                fp_name = fp_ref

            other_props: dict[str, Any] = {}
            skip_dev = {
                "Supplier Part", "Manufacturer", "Manufacturer Part", "Supplier", "Add into BOM",
                "Convert to PCB", "Symbol", "Designator", "Footprint", "Name", "SymbolName", "FootprintName",
            }
            for k, v in device_attrs.items():
                if k not in skip_dev and v not in (None, ""):
                    other_props[str(k)] = v
            for k, v in c_attrs.items():
                if k not in ("DeviceName", "Unique ID", "Group ID", "Reuse Block") and v not in (None, ""):
                    other_props[str(k)] = v
            if fp_name:
                other_props["Footprint"] = fp_name

            comp_name = str(device_attrs.get("LCSC Part Name") or c_attrs.get("Name") or fp_name or "").strip()
            comp_layer = int(_num(cdata.get("layer"), 1))
            comp_x = _num(cdata.get("x"), 0.0)
            comp_y = _num(cdata.get("y"), 0.0)
            comp_angle = _num(cdata.get("angle"), 0.0)
            raw_components.append({
                "id": cid,
                "name": comp_name,
                "designator": designator or "(未标注)",
                "footprint": fp_name or "—",
                "layer": comp_layer,
                "x": comp_x,
                "y": comp_y,
                "rotation": comp_angle,
                "otherProperty": other_props,
                "manufacturer": str(device_attrs.get("Manufacturer") or ""),
                "supplier": str(device_attrs.get("Supplier") or ""),
                "supplierId": str(device_attrs.get("Supplier Part") or ""),
                "addIntoBom": str(device_attrs.get("Add into BOM") or "yes").strip().lower() not in ("no", "false", "0"),
            })

            if not fp:
                continue
            for pad in fp.get("pads") or []:
                local_id = str(pad.get("id") or "")
                pad_num = str(pad.get("num") or "")
                lx, ly = _num(pad.get("x"), 0.0), _num(pad.get("y"), 0.0)
                if comp_layer == 2:
                    lx = -lx
                rx, ry = _rotate(lx, ly, comp_angle)
                net = pad_net_by_tuple.get((cid, pad_num, local_id)) or pad_net_by_local.get((cid, local_id)) or str(pad.get("net") or "")
                raw_pads.append({
                    "id": cid + local_id,
                    "number": pad_num,
                    "net": net,
                    "x": comp_x + rx,
                    "y": comp_y + ry,
                    "shape": _normalize_shape(pad.get("shape")),
                    "rotation": comp_angle + _num(pad.get("padAngle"), 0.0),
                    "layer": int(pad.get("layer") or comp_layer),
                    "hole": pad.get("hole"),
                })

        raw = {
            "polylines": raw_polylines,
            "components": raw_components,
            "pads": raw_pads,
            "tracks": raw_tracks,
            "vias": raw_vias,
            "pours": raw_pours,
            "poured": raw_poured,
            "fills": raw_fills,
            "nets": raw_nets,
            "layers": raw_layers,
            "drc": {},
            "poured_count": len(raw_poured),
            "tracks_total": len(raw_tracks),
            "project": {"name": project_name, "uuid": project_uuid},
            "pcb": {"uuid": pcb_uuid, "board": board_title, "name": pcb_title},
        }
        meta = {
            "format": "eprj2",
            "project_name": project_name,
            "project_uuid": project_uuid,
            "board_name": board_title,
            "pcb_name": pcb_title,
            "pcb_uuid": pcb_uuid,
            "file_path": str(path),
            "pcb_file": "",
        }
        return raw, meta
    except LocalProjectError:
        raise
    except Exception as exc:
        raise LocalProjectError(f"解析 .eprj2 工程失败：{exc}") from exc
    finally:
        try:
            con.close()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------
def is_supported_local_project(path: str | Path) -> bool:
    p = Path(path)
    return p.suffix.lower() in SUPPORTED_LOCAL_EXTS


def load_local_project(project_path: str | Path, pcb_uuid: str | None = None) -> dict[str, Any]:
    """离线读取 `.eprj3` / `.eprj2`，返回指定（默认第一块）PCB 的板图快照（只读）。

    失败时抛 LocalProjectError，由服务端转成用户能看懂的提示。
    """
    raw_path = str(project_path or "").strip()
    if not raw_path:
        raise LocalProjectError("缺少工程文件路径", "BAD_REQUEST")
    p = Path(raw_path).expanduser()
    if p.is_dir():
        cands = sorted(list(p.glob("*.eprj3")) + list(p.glob("*.eprj2")))
        if not cands:
            # 也检查一层子目录里的 .eprj3 描述文件
            cands = sorted(list(p.glob("*/*.eprj3")) + list(p.glob("*/*.eprj2")))
        if not cands:
            raise LocalProjectError("所选文件夹里没有 .eprj3 或 .eprj2 工程文件", "NOT_FOUND")
        p = cands[0]
    if not p.exists() or not p.is_file():
        raise LocalProjectError(f"工程文件不存在：{p}", "NOT_FOUND")
    ext = p.suffix.lower()
    if ext == ".eprj3":
        raw, meta = _load_eprj3(p, pcb_uuid)
    elif ext == ".eprj2":
        raw, meta = _load_eprj2(p, pcb_uuid)
    else:
        raise LocalProjectError(
            f"暂只支持离线解析 .eprj3 与 .eprj2 工程文件（当前：{p.suffix or '无扩展名'}）。"
            "其他格式请用嘉立创 EDA 打开后再同步。",
            "UNSUPPORTED_FORMAT",
        )

    try:
        snap = normalize_jlc_raw(
            raw,
            session_id="",
            session_title="",
            editor_version="",
            project_path=str(p),
        )
    except Exception as exc:
        raise LocalProjectError(f"板图归一化失败：{exc}") from exc

    now = _now_iso()
    snap["source"] = "local"
    snap["is_demo"] = False
    snap["offline"] = True
    snap["local_readonly"] = True
    snap["local_format"] = meta.get("format") or ext.lstrip(".")
    snap["local_pcb_file"] = meta.get("pcb_file") or ""
    snap["title"] = meta.get("project_name") or snap.get("title") or p.stem
    snap["board_name"] = meta.get("board_name") or snap.get("board_name") or ""
    snap["board"] = meta.get("board_name") or meta.get("pcb_name") or p.stem
    snap["pcb_name"] = meta.get("pcb_name") or snap.get("pcb_name") or ""
    snap["pcb"] = (
        f"{snap['board']} / {snap['pcb_name']}"
        if snap.get("board") and snap.get("pcb_name") and snap["board"] != snap["pcb_name"]
        else (snap.get("pcb_name") or snap.get("board") or "")
    )
    snap["pcb_uuid"] = meta.get("pcb_uuid") or snap.get("pcb_uuid") or ""
    snap["project_uuid"] = meta.get("project_uuid") or snap.get("project_uuid") or ""
    snap["project_path"] = str(p)
    snap["editor"] = f"本地工程文件 · 离线解析（{snap['local_format'].upper()}）"
    snap["editor_version"] = ""
    snap["session_id"] = ""
    snap["session_title"] = ""
    snap["synced_at"] = now
    snap["local_note"] = "离线只读解析：板图来自本地工程文件，不依赖嘉立创 EDA；实时 DRC、编辑器联动与受控写入需要连接嘉立创 EDA。"
    notes = snap.get("notes") if isinstance(snap.get("notes"), list) else []
    notes.append(snap["local_note"])
    snap["notes"] = notes
    snap = finalize_snapshot(snap)
    return snap