# -*- coding: utf-8 -*-
"""嘉立创 EDA 专业版本地桥接：通过官方 lceda-pro CLI 驱动编辑器。

工作方式：
  lceda-pro open / session list / invoke --session <id> --code-file <js>
在编辑器内执行扩展 API（pcb_Primitive* / pcb_SelectControl / pcb_Drc 等）。
"""
from __future__ import annotations

import base64
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from .config import BASE_DIR, SAMPLES_DIR, TMP_DIR
from .board import normalize_jlc_raw

IS_WIN = os.name == "nt"
CREATE_NO_WINDOW = 0x08000000 if IS_WIN else 0

SNAPSHOT_JS_PATH = Path(__file__).resolve().parent / "jlc_snapshot.js"
DOCS_JS_PATH = Path(__file__).resolve().parent / "jlc_docs.js"
SCHEMATIC_JS_PATH = Path(__file__).resolve().parent / "jlc_schematic.js"
LIVE_SCHEMATIC_JS_PATH = Path(__file__).resolve().parent / "jlc_live_schematic.js"
LIVE_SELECTION_JS_PATH = Path(__file__).resolve().parent / "jlc_live_selection.js"
NEW_PROJECT_JS_PATH = Path(__file__).resolve().parent / "jlc_new_project.js"
MIL_TO_MM = 0.0254


class JlcError(Exception):
    def __init__(self, message: str, code: str = "JLC_ERROR", detail: str = ""):
        super().__init__(message)
        self.message = message
        self.code = code
        self.detail = detail


def _is_complete_json_output(text: str) -> bool:
    """判断 CLI 输出是否已经包含完整 JSON（用于提前结束等待，避免 Electron 壳进程不退出拖到超时）。"""
    s = (text or "").strip()
    if not s or s[0] not in "[{":
        return False
    try:
        json.loads(s)
        return True
    except Exception:
        pass
    # 容错：标准输出里混有其它日志行时，检查最后一行是否为完整 JSON
    for line in reversed(s.splitlines()):
        line = line.strip()
        if line.startswith("{") or line.startswith("["):
            try:
                json.loads(line)
                return True
            except Exception:
                return False
    return False


def _decode_json(stdout: str) -> Any:
    text = (stdout or "").strip()
    if not text:
        raise JlcError("嘉立创 EDA CLI 没有返回内容", "EMPTY_OUTPUT")
    try:
        return json.loads(text)
    except Exception:
        pass
    # 容错：从后往前寻找独立 JSON 行
    for line in reversed(text.splitlines()):
        line = line.strip()
        if line.startswith("{") or line.startswith("["):
            try:
                return json.loads(line)
            except Exception:
                continue
    # 容错：截取第一个 { 到最后一个 }
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        try:
            return json.loads(text[start:end + 1])
        except Exception:
            pass
    raise JlcError("无法解析嘉立创 EDA CLI 返回的数据", "BAD_OUTPUT", text[:400])


def _extract_error(payload: Any) -> tuple[str, str]:
    if isinstance(payload, dict):
        err = payload.get("error")
        if isinstance(err, dict):
            return str(err.get("code") or "JLC_ERROR"), str(err.get("message") or err)
        if isinstance(err, str):
            return "JLC_ERROR", err
        if payload.get("message"):
            return str(payload.get("code") or "JLC_ERROR"), str(payload.get("message"))
    return "JLC_ERROR", str(payload)


def _sel_mm(v: Any) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(f):
        return None
    return round(f * MIL_TO_MM, 3)


def _sel_raw_xy(raw: dict[str, Any], origin: dict[str, Any], x_keys: tuple[str, ...], y_keys: tuple[str, ...]) -> tuple[float | None, float | None]:
    x = next((raw.get(k) for k in x_keys if isinstance(raw.get(k), (int, float))), None)
    y = next((raw.get(k) for k in y_keys if isinstance(raw.get(k), (int, float))), None)
    if x is None or y is None:
        return None, None
    min_x = float(origin.get("minX") or origin.get("min_x") or 0.0)
    max_y = float(origin.get("maxY") or origin.get("max_y") or 0.0)
    return round((float(x) - min_x) * MIL_TO_MM, 3), round((max_y - float(y)) * MIL_TO_MM, 3)


def _sel_layer_label(snapshot: dict[str, Any], layer: Any) -> str:
    if layer is None or layer == "":
        return ""
    try:
        lid = int(layer)
    except (TypeError, ValueError):
        return str(layer)
    for entry in snapshot.get("layers") or []:
        try:
            if int(entry.get("id")) == lid:
                return str(entry.get("label") or entry.get("name") or f"Layer {lid}")
        except (TypeError, ValueError):
            continue
    return f"Layer {lid}"


def _sel_comp_value_text(comp: dict[str, Any]) -> str:
    parts = []
    val = str(comp.get("value") or "").strip()
    name = str(comp.get("name") or "").strip()
    fp = str(comp.get("footprint") or "").strip()
    if val:
        parts.append(val)
    if name and name != val:
        parts.append(name)
    if fp:
        parts.append(fp)
    return " · ".join(parts)


def normalize_live_selection(raw: dict[str, Any], snapshot: dict[str, Any]) -> dict[str, Any]:
    """把嘉立创实时选中图元映射到当前工作台板图快照（器件 / 焊盘 / 走线 / 过孔 / 铺铜）。"""
    snap = snapshot or {}
    origin = snap.get("origin_raw") or {}
    comps = [c for c in (snap.get("components") or []) if isinstance(c, dict)]
    comps_by_id = {str(c.get("id") or ""): c for c in comps if c.get("id")}
    comp_ids_desc = sorted(comps_by_id.keys(), key=len, reverse=True)
    comp_pad_map: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {}
    for comp in comps:
        for pad in comp.get("pads") or []:
            pid = str(pad.get("id") or "")
            if pid:
                comp_pad_map[pid] = (comp, pad)
    free_pad_map = {str(p.get("id") or ""): p for p in (snap.get("free_pads") or []) if isinstance(p, dict) and p.get("id")}
    tracks_by_id = {str(t.get("id") or ""): t for t in (snap.get("tracks") or []) if isinstance(t, dict) and t.get("id")}
    vias_by_id = {str(v.get("id") or ""): v for v in (snap.get("vias") or []) if isinstance(v, dict) and v.get("id")}
    pours_by_id: dict[str, dict[str, Any]] = {}
    fill_map: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {}
    for pour in snap.get("pours") or []:
        if not isinstance(pour, dict):
            continue
        pid = str(pour.get("id") or "")
        if pid:
            pours_by_id[pid] = pour
        for fill in pour.get("fills") or []:
            if isinstance(fill, dict) and fill.get("id"):
                fill_map[str(fill["id"])] = (pour, fill)

    doc_type = raw.get("active_document_type")
    active_doc_uuid = str(raw.get("active_document_uuid") or "")
    pcb_uuid = str(raw.get("pcb_uuid") or "")
    pcb_name = str(raw.get("pcb_name") or "")
    available = raw.get("available") is not False
    reason = "" if available else str(raw.get("reason") or "active_document_not_pcb")

    items: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    designators: list[str] = []
    nets: list[str] = []

    def add_item(item: dict[str, Any], designator: str = "", item_nets: list[str] | None = None) -> None:
        items.append(item)
        if designator and designator not in designators:
            designators.append(designator)
        for n in item_nets or []:
            if n and n not in nets:
                nets.append(n)

    if available:
        raw_items = raw.get("primitives") if isinstance(raw.get("primitives"), list) else []
        for raw_item in raw_items:
            if not isinstance(raw_item, dict):
                continue
            prim_type = str(raw_item.get("primitiveType") or raw_item.get("type") or "Unknown")
            pid = str(raw_item.get("primitiveId") or raw_item.get("id") or "")
            if not pid:
                continue
            type_l = prim_type.lower()
            dedup_key = (type_l, pid)
            if dedup_key in seen:
                continue
            seen.add(dedup_key)

            if type_l == "component":
                comp = comps_by_id.get(pid)
                if comp is None:
                    des = str(raw_item.get("designator") or "")
                    comp = next((c for c in comps if des and c.get("designator") == des), None)
                if comp is not None:
                    des = str(comp.get("designator") or "")
                    layer = comp.get("layer")
                    x_mm, y_mm = _sel_mm(comp.get("x")), _sel_mm(comp.get("y"))
                    pads = [
                        {"number": str(p.get("number") or ""), "net": str(p.get("net") or ""), "id": str(p.get("id") or "")}
                        for p in (comp.get("pads") or [])
                    ]
                    comp_nets = []
                    for p in pads:
                        if p["net"] and p["net"] not in comp_nets:
                            comp_nets.append(p["net"])
                    attrs = comp.get("attrs") if isinstance(comp.get("attrs"), dict) else {}
                    attrs_brief = {str(k): str(v) for k, v in list(attrs.items())[:8] if v is not None and str(v).strip()}
                    value_text = _sel_comp_value_text(comp)
                    label = f"{des} · {value_text}" if value_text else des
                    summary = f"器件 {des}" + (f"（{value_text}）" if value_text else "") + f"，{_sel_layer_label(snap, layer) or '—'}" + (f"，坐标 ({x_mm}, {y_mm}) mm" if x_mm is not None and y_mm is not None else "")
                    add_item({
                        "kind": "component",
                        "kind_label": "器件",
                        "primitive_id": pid,
                        "primitive_type": prim_type,
                        "label": label,
                        "summary": summary,
                        "designator": des,
                        "value": str(comp.get("value") or ""),
                        "name": str(comp.get("name") or ""),
                        "footprint": str(comp.get("footprint") or ""),
                        "layer": layer,
                        "layer_label": _sel_layer_label(snap, layer),
                        "x_mm": x_mm,
                        "y_mm": y_mm,
                        "rotation": comp.get("rotation"),
                        "pads": pads,
                        "nets": comp_nets,
                        "net": comp_nets[0] if len(comp_nets) == 1 else "",
                        "attrs": attrs_brief,
                    }, des, comp_nets)
                else:
                    des = str(raw_item.get("designator") or "")
                    layer = raw_item.get("layer")
                    x_mm, y_mm = _sel_raw_xy(raw_item, origin, ("x", "cx"), ("y", "cy"))
                    label = f"{des or '器件'} {pid}"
                    add_item({
                        "kind": "component", "kind_label": "器件", "primitive_id": pid, "primitive_type": prim_type,
                        "label": label, "summary": f"器件 {label}（当前快照中未找到，可同步板图）",
                        "designator": des, "layer": layer, "layer_label": _sel_layer_label(snap, layer),
                        "x_mm": x_mm, "y_mm": y_mm, "pads": [], "nets": [], "net": "",
                    }, des, [])

            elif type_l in ("pad", "componentpad", "component_pad"):
                comp = None
                pad = None
                if pid in comp_pad_map:
                    comp, pad = comp_pad_map[pid]
                elif pid in free_pad_map:
                    pad = free_pad_map[pid]
                if comp is None and pad is None:
                    parent_id = next((cid for cid in comp_ids_desc if pid.startswith(cid)), "")
                    comp = comps_by_id.get(parent_id) if parent_id else None
                    if comp is not None:
                        pad = next((p for p in (comp.get("pads") or []) if str(p.get("id")) == pid), None)
                des = str(comp.get("designator")) if comp else str(raw_item.get("designator") or "")
                number = str((pad or {}).get("number") or raw_item.get("padNumber") or raw_item.get("number") or "")
                net = str((pad or {}).get("net") or raw_item.get("net") or "")
                layer = (pad or {}).get("layer") or raw_item.get("layer") or (comp or {}).get("layer")
                if pad is not None:
                    x_mm, y_mm = _sel_mm(pad.get("x")), _sel_mm(pad.get("y"))
                else:
                    x_mm, y_mm = _sel_raw_xy(raw_item, origin, ("x", "cx"), ("y", "cy"))
                title = f"焊盘 {des or ''}{'-' + number if number else ''}".strip()
                comp_text = _sel_comp_value_text(comp) if comp else ""
                summary = f"{title}（网络 {net or '未连接'}"
                if comp_text:
                    summary += f"，所属 {des} {comp_text}"
                if _sel_layer_label(snap, layer):
                    summary += f"，{_sel_layer_label(snap, layer)}"
                summary += "）"
                add_item({
                    "kind": "pad", "kind_label": "焊盘", "primitive_id": pid, "primitive_type": prim_type,
                    "label": title, "summary": summary, "designator": des, "pad_number": number,
                    "net": net, "nets": [net] if net else [], "layer": layer,
                    "layer_label": _sel_layer_label(snap, layer), "x_mm": x_mm, "y_mm": y_mm,
                    "component_value": str((comp or {}).get("value") or ""),
                    "component_footprint": str((comp or {}).get("footprint") or ""),
                }, des, [net] if net else [])

            elif type_l in ("line", "track", "wire"):
                track = tracks_by_id.get(pid)
                if track is not None:
                    net = str(track.get("net") or "")
                    layer = track.get("layer")
                    x1_mm, y1_mm = _sel_mm(track.get("x1")), _sel_mm(track.get("y1"))
                    x2_mm, y2_mm = _sel_mm(track.get("x2")), _sel_mm(track.get("y2"))
                    width_val = track.get("width_mm") if track.get("width_mm") is not None else _sel_mm(track.get("width"))
                    length_val = track.get("length_mm")
                    if length_val is None and None not in (x1_mm, y1_mm, x2_mm, y2_mm):
                        length_val = round(math.hypot(x2_mm - x1_mm, y2_mm - y1_mm), 3)
                    label = f"走线 {pid}"
                    summary = f"走线 {pid}（网络 {net or '未连接'}，{_sel_layer_label(snap, layer) or '—'}"
                    if length_val is not None:
                        summary += f"，长 {length_val}mm"
                    if width_val is not None:
                        summary += f"，线宽 {width_val}mm"
                    summary += "）"
                    add_item({
                        "kind": "track", "kind_label": "走线", "primitive_id": pid, "primitive_type": prim_type,
                        "label": label, "summary": summary, "net": net, "nets": [net] if net else [],
                        "layer": layer, "layer_label": _sel_layer_label(snap, layer),
                        "width_mm": width_val, "length_mm": length_val,
                        "x1_mm": x1_mm, "y1_mm": y1_mm, "x2_mm": x2_mm, "y2_mm": y2_mm,
                    }, "", [net] if net else [])
                else:
                    net = str(raw_item.get("net") or "")
                    layer = raw_item.get("layer")
                    x1_mm, y1_mm = _sel_raw_xy(raw_item, origin, ("x1", "startX", "x"), ("y1", "startY", "y"))
                    x2_mm, y2_mm = _sel_raw_xy(raw_item, origin, ("x2", "endX"), ("y2", "endY"))
                    width_val = _sel_mm(raw_item.get("lineWidth") if raw_item.get("lineWidth") is not None else raw_item.get("width"))
                    label = f"走线 {pid}"
                    add_item({
                        "kind": "track", "kind_label": "走线", "primitive_id": pid, "primitive_type": prim_type,
                        "label": label, "summary": f"走线 {pid}（网络 {net or '未连接'}，{_sel_layer_label(snap, layer) or '—'}；当前快照中未找到，可同步板图）",
                        "net": net, "nets": [net] if net else [], "layer": layer,
                        "layer_label": _sel_layer_label(snap, layer), "width_mm": width_val, "length_mm": None,
                        "x1_mm": x1_mm, "y1_mm": y1_mm, "x2_mm": x2_mm, "y2_mm": y2_mm,
                    }, "", [net] if net else [])

            elif type_l in ("via", "pcbvia"):
                via = vias_by_id.get(pid)
                if via is not None:
                    net = str(via.get("net") or "")
                    x_mm, y_mm = _sel_mm(via.get("x")), _sel_mm(via.get("y"))
                    dia = via.get("diameter_mm") if via.get("diameter_mm") is not None else _sel_mm(via.get("diameter"))
                    hole = via.get("hole_mm") if via.get("hole_mm") is not None else (via.get("drill_mm") if via.get("drill_mm") is not None else _sel_mm(via.get("hole") if via.get("hole") is not None else via.get("drill")))
                    label = f"过孔 {pid}"
                    summary = f"过孔 {pid}（网络 {net or '未连接'}"
                    if x_mm is not None and y_mm is not None:
                        summary += f"，坐标 ({x_mm}, {y_mm}) mm"
                    if dia is not None:
                        summary += f"，外径 {dia}mm"
                    if hole is not None:
                        summary += f"，孔径 {hole}mm"
                    summary += "）"
                    add_item({
                        "kind": "via", "kind_label": "过孔", "primitive_id": pid, "primitive_type": prim_type,
                        "label": label, "summary": summary, "net": net, "nets": [net] if net else [],
                        "layer_label": "过孔（贯穿）", "x_mm": x_mm, "y_mm": y_mm,
                        "diameter_mm": dia, "hole_mm": hole,
                    }, "", [net] if net else [])
                else:
                    net = str(raw_item.get("net") or "")
                    x_mm, y_mm = _sel_raw_xy(raw_item, origin, ("x", "cx"), ("y", "cy"))
                    dia = _sel_mm(raw_item.get("diameter") or raw_item.get("outerDiameter"))
                    hole = _sel_mm(raw_item.get("holeDiameter") or raw_item.get("hole") or raw_item.get("innerDiameter"))
                    label = f"过孔 {pid}"
                    add_item({
                        "kind": "via", "kind_label": "过孔", "primitive_id": pid, "primitive_type": prim_type,
                        "label": label, "summary": f"过孔 {pid}（网络 {net or '未连接'}；当前快照中未找到，可同步板图）",
                        "net": net, "nets": [net] if net else [], "layer_label": "过孔（贯穿）",
                        "x_mm": x_mm, "y_mm": y_mm, "diameter_mm": dia, "hole_mm": hole,
                    }, "", [net] if net else [])

            elif any(k in type_l for k in ("pour", "fill", "poured", "region")):
                pour = pours_by_id.get(pid)
                fill_obj = None
                if pour is None and pid in fill_map:
                    pour, fill_obj = fill_map[pid]
                if pour is not None:
                    pour_id = str(pour.get("id") or "")
                    net = str(pour.get("net") or "")
                    layer = pour.get("layer")
                    fill_count = int(pour.get("fill_count") or len(pour.get("fills") or []))
                    area = pour.get("area_mm2")
                    is_fill = fill_obj is not None or pid != pour_id
                    label = f"铜皮 {pid}" if is_fill else f"铺铜 {pour_id}"
                    if is_fill and pour_id:
                        label += f" · 属于铺铜 {pour_id}"
                    summary = f"{label}（网络 {net or '未连接'}，{_sel_layer_label(snap, layer) or '—'}"
                    if fill_count:
                        summary += f"，共 {fill_count} 块铜皮"
                    if area is not None:
                        summary += f"，面积 {area}mm²"
                    summary += "）"
                    add_item({
                        "kind": "pour", "kind_label": "铺铜", "primitive_id": pid, "primitive_type": prim_type,
                        "label": label, "summary": summary, "net": net, "nets": [net] if net else [],
                        "layer": layer, "layer_label": _sel_layer_label(snap, layer),
                        "pour_id": pour_id, "fill_count": fill_count, "area_mm2": area,
                    }, "", [net] if net else [])
                else:
                    net = str(raw_item.get("net") or "")
                    layer = raw_item.get("layer")
                    label = f"铺铜 {pid}"
                    add_item({
                        "kind": "pour", "kind_label": "铺铜", "primitive_id": pid, "primitive_type": prim_type,
                        "label": label, "summary": f"铺铜 {pid}（网络 {net or '未连接'}，{_sel_layer_label(snap, layer) or '—'}；当前快照中未找到，可同步板图）",
                        "net": net, "nets": [net] if net else [], "layer": layer,
                        "layer_label": _sel_layer_label(snap, layer),
                    }, "", [net] if net else [])

            else:
                net = str(raw_item.get("net") or "")
                layer = raw_item.get("layer")
                x_mm, y_mm = _sel_raw_xy(raw_item, origin, ("x", "cx", "startX"), ("y", "cy", "startY"))
                label = f"{prim_type} {pid}"
                summary = f"图元 {label}" + (f"（网络 {net}" if net else "（") + (f"，{_sel_layer_label(snap, layer)}" if layer is not None else "") + "）"
                add_item({
                    "kind": "other", "kind_label": "图元", "primitive_id": pid, "primitive_type": prim_type,
                    "label": label, "summary": summary, "net": net, "nets": [net] if net else [],
                    "layer": layer, "layer_label": _sel_layer_label(snap, layer), "x_mm": x_mm, "y_mm": y_mm,
                }, "", [net] if net else [])

    shared_des = designators[0] if len(designators) == 1 else None
    fp_payload = {
        "available": available, "reason": reason, "active_document_type": doc_type,
        "active_document_uuid": active_doc_uuid, "pcb_uuid": pcb_uuid, "items": items,
    }
    fingerprint = hashlib.sha1(json.dumps(fp_payload, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()
    summary = "；".join(str(it.get("summary") or "") for it in items[:4])
    if len(items) > 4:
        summary += f"；…共 {len(items)} 个选中对象"
    if not available:
        summary = "当前嘉立创活动 PCB 与工作台快照不一致，请先同步板图" if reason == "pcb_mismatch" else "当前活动文档不是 PCB"
    elif not items:
        summary = ""
    return {
        "connected": True,
        "available": available,
        "reason": reason,
        "active_document_type": doc_type,
        "active_document_uuid": active_doc_uuid,
        "pcb_uuid": pcb_uuid,
        "pcb_name": pcb_name,
        "items": items,
        "count": len(items),
        "summary": summary,
        "nets": nets,
        "designators": designators,
        "selected_component": shared_des,
        "fingerprint": fingerprint,
        "ts": time.time(),
    }


class JlcBridge:
    def __init__(self, exe_path: str = "", project_dirs: list[str] | None = None):
        self.configured_exe = exe_path or ""
        self.project_dirs = list(project_dirs or [])
        self._version_cache: str | None = None
        self._version_lock = threading.Lock()
        self._cli_lock = threading.RLock()
        self._tmp_seq = 0
        self._tmp_lock = threading.Lock()

    # ---------- 基础 ----------
    def resolve_exe(self) -> str | None:
        candidates: list[str] = []
        if self.configured_exe:
            candidates.append(self.configured_exe)
        for env_key in ("LCEDA_PRO_EXE", "JLCEDA_PRO_EXE"):
            if os.environ.get(env_key):
                candidates.append(os.environ[env_key])
        for name in ("lceda-pro", "lceda-pro.exe", "easyeda-pro", "easyeda-pro.exe"):
            w = shutil.which(name)
            if w:
                candidates.append(w)
        candidates += [
            r"E:\lceda-pro\lceda-pro.exe",
            r"D:\lceda-pro\lceda-pro.exe",
            r"C:\Program Files\lceda-pro\lceda-pro.exe",
            r"C:\Program Files (x86)\lceda-pro\lceda-pro.exe",
            os.path.expandvars(r"%LOCALAPPDATA%\Programs\lceda-pro\lceda-pro.exe"),
        ]
        for c in candidates:
            if c and Path(c).exists():
                return str(Path(c))
        return None

    @staticmethod
    def _kill_tree(proc: subprocess.Popen) -> None:
        if IS_WIN:
            try:
                subprocess.run(
                    ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                    capture_output=True,
                    timeout=3.0,
                    creationflags=CREATE_NO_WINDOW,
                )
            except Exception:
                pass
        try:
            proc.kill()
        except Exception:
            pass

    def _run(self, args: list[str], timeout: float = 25.0, busy_timeout: float | None = None) -> subprocess.CompletedProcess:
        # 状态轮询与点击「连接嘉立创」可能同时触发 CLI，串行化避免多个 lceda-pro 命令行实例互相争用
        if busy_timeout is None:
            with self._cli_lock:
                return self._run_inner(args, timeout=timeout)
        # 高频只读轮询（实时选中）不排队：CLI 正忙时直接让出，避免阻塞同步 / 改板等主操作
        acquired = self._cli_lock.acquire(timeout=max(0.0, float(busy_timeout)))
        if not acquired:
            raise JlcError("嘉立创 EDA 正在执行其他操作，实时选中轮询已跳过。", "BUSY")
        try:
            return self._run_inner(args, timeout=timeout)
        finally:
            self._cli_lock.release()

    def _run_inner(self, args: list[str], timeout: float = 25.0) -> subprocess.CompletedProcess:
        exe = self.resolve_exe()
        if not exe:
            raise JlcError("没有找到嘉立创 EDA 专业版（lceda-pro.exe），请在连接中心设置安装路径。", "NOT_INSTALLED")
        cmd = [exe] + args
        try:
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=CREATE_NO_WINDOW if IS_WIN else 0,
            )
        except FileNotFoundError as ex:
            raise JlcError("嘉立创 EDA 可执行文件不存在，请检查安装路径。", "NOT_INSTALLED") from ex
        except Exception as ex:
            raise JlcError(f"无法启动嘉立创 EDA CLI：{ex}", "SPAWN_FAILED") from ex

        out_chunks: list[str] = []
        err_chunks: list[str] = []

        def _pump(stream: Any, chunks: list[str]) -> None:
            try:
                while True:
                    chunk = stream.readline()
                    if not chunk:
                        break
                    chunks.append(chunk)
            except Exception:
                pass

        t_out = threading.Thread(target=_pump, args=(proc.stdout, out_chunks), daemon=True)
        t_err = threading.Thread(target=_pump, args=(proc.stderr, err_chunks), daemon=True)
        t_out.start()
        t_err.start()

        # lceda-pro 是 Electron 壳：既可能「命令行进程已退出但后台子进程还占着 stdout/stderr 管道」，
        # 也可能「JSON 已经完整输出，但命令行壳进程迟迟不退出」。因此同时监听进程退出与完整 JSON：
        # 只要读到完整 JSON 就立即结束等待并清理残留子进程，不再把已经成功的调用误判成超时。
        deadline = time.time() + timeout
        json_ready = False
        try:
            while True:
                if proc.poll() is not None:
                    break
                if out_chunks and _is_complete_json_output("".join(out_chunks)):
                    json_ready = True
                    break
                if time.time() >= deadline:
                    raise subprocess.TimeoutExpired(cmd, timeout)
                time.sleep(0.04)
        except subprocess.TimeoutExpired as ex:
            self._kill_tree(proc)
            try:
                proc.wait(timeout=1.5)
            except Exception:
                pass
            raise JlcError(f"嘉立创 EDA CLI 响应超时（{timeout:.0f}s）", "TIMEOUT") from ex
        except Exception as ex:
            self._kill_tree(proc)
            raise JlcError(f"嘉立创 EDA CLI 调用失败：{ex}", "CLI_FAILED") from ex

        if json_ready and proc.poll() is None:
            # JSON 已完整拿到，但壳进程还挂着：结束它自己的进程树即可，不碰用户正在使用的嘉立创主窗口
            self._kill_tree(proc)
            try:
                proc.wait(timeout=1.0)
            except Exception:
                pass

        returncode = proc.returncode if proc.returncode is not None else 0
        drain = 0.15 if json_ready else 0.8
        deadline = time.time() + drain
        for t in (t_out, t_err):
            remain = max(0.0, deadline - time.time())
            if remain > 0:
                t.join(remain)
        for stream in (proc.stdout, proc.stderr):
            try:
                stream.close()
            except Exception:
                pass
        return subprocess.CompletedProcess(cmd, returncode, "".join(out_chunks), "".join(err_chunks))

    def _call(self, args: list[str], timeout: float = 25.0, busy_timeout: float | None = None) -> Any:
        proc = self._run(args, timeout=timeout, busy_timeout=busy_timeout)
        stdout = proc.stdout or ""
        try:
            payload = _decode_json(stdout)
        except JlcError:
            stderr = (proc.stderr or "").strip()
            low = (stdout + "\n" + stderr).lower()
            if "crashpad" in low and proc.returncode == 0:
                raise
            raise JlcError("嘉立创 EDA CLI 调用失败，请确认软件已正常启动。", "CLI_FAILED", (stderr or stdout)[:400])
        if isinstance(payload, dict) and payload.get("ok") is False:
            code, msg = _extract_error(payload)
            raise JlcError(msg, code)
        if isinstance(payload, dict) and "ok" in payload:
            return payload.get("value")
        return payload

    def version(self, session_title: str = "") -> str:
        with self._version_lock:
            if self._version_cache:
                return self._version_cache
            exe = self.resolve_exe()
            if not exe:
                return ""
            for args in (["--version"], ["-v"], ["--help"]):
                try:
                    proc = self._run(args, timeout=8.0)
                    text = (proc.stdout or "") + "\n" + (proc.stderr or "")
                    m = re.search(r"v?(\d+\.\d+\.\d+(?:\.\d+)?)", text)
                    if m:
                        self._version_cache = m.group(1)
                        return self._version_cache
                except Exception:
                    continue
            if session_title:
                m = re.search(r"V(\d+\.\d+\.\d+(?:\.\d+)?)", session_title)
                if m:
                    self._version_cache = m.group(1)
                    return self._version_cache
            return ""

    # ---------- 会话 ----------
    def session_list(self) -> list[dict[str, Any]]:
        val = self._call(["session", "list"], timeout=10.0)
        if not isinstance(val, list):
            return []
        out = []
        for s in val:
            if not isinstance(s, dict):
                continue
            out.append({
                "session_id": str(s.get("sessionId") or s.get("session_id") or ""),
                "status": str(s.get("status") or ""),
                "headless": bool(s.get("headless")),
                "origin": str(s.get("origin") or ""),
                "path": s.get("path") or "",
                "title": s.get("title") or "",
            })
        return out

    def open_project(self, path: str | None = None, *, headless: bool = False) -> dict[str, Any]:
        args = ["open"]
        if headless:
            args += ["--headless", "true"]
        if path:
            if not Path(path).exists():
                raise JlcError(f"工程文件不存在：{path}", "NOT_FOUND")
            args += ["--path", str(Path(path))]
        val = self._call(args, timeout=45.0)
        if not isinstance(val, dict):
            raise JlcError("嘉立创 EDA 没有返回会话信息", "BAD_OUTPUT")
        sid = val.get("sessionId") or val.get("session_id") or ""
        if not sid:
            raise JlcError("嘉立创 EDA 没有返回会话 ID", "BAD_OUTPUT")
        return {"session_id": str(sid), "headless": headless, "path": path or "", "raw": val}

    # ---------- 代码执行 ----------
    def _write_tmp_js(self, code: str) -> Path:
        with self._tmp_lock:
            self._tmp_seq += 1
            p = TMP_DIR / f"invoke_{os.getpid()}_{self._tmp_seq}.js"
        p.write_text(code, encoding="utf-8")
        return p

    def invoke(self, session_id: str, code: str, *, timeout_ms: int = 45000, timeout: float | None = None,
               busy_timeout: float | None = None) -> Any:
        if not session_id:
            raise JlcError("尚未连接嘉立创 EDA 会话", "NO_SESSION")
        tmp = self._write_tmp_js(code)
        try:
            proc_timeout = timeout if timeout is not None else max(20.0, timeout_ms / 1000.0 + 15.0)
            args = ["invoke", "--session", session_id, "--code-file", str(tmp), "--timeout", str(int(timeout_ms))]
            val = self._call(args, timeout=proc_timeout, busy_timeout=busy_timeout)
            return val
        finally:
            try:
                tmp.unlink(missing_ok=True)
            except Exception:
                pass

    # ---------- 具体能力 ----------
    def sync_board(self, session_id: str, session: dict[str, Any] | None = None, pcb_uuid: str | None = None) -> dict[str, Any]:
        code = SNAPSHOT_JS_PATH.read_text(encoding="utf-8")
        if pcb_uuid:
            code = code.replace(
                'const PREFERRED_PCB_UUID = "";',
                "const PREFERRED_PCB_UUID = " + json.dumps(str(pcb_uuid)) + ";",
                1,
            )
        raw = self.invoke(session_id, code, timeout_ms=120000, timeout=150.0)
        if not isinstance(raw, dict):
            raise JlcError("板图快照数据格式异常", "BAD_SNAPSHOT")
        title = (session or {}).get("title") or ""
        ver = self.version(title)
        snap = normalize_jlc_raw(
            raw,
            session_id=session_id,
            session_title=title,
            editor_version=ver,
            project_path=(session or {}).get("path") or "",
        )
        return snap

    def get_selection(self, session_id: str, *, busy_timeout: float | None = 0.05) -> dict[str, Any]:
        """只读读取嘉立创 EDA 当前活动文档与 PCB 选中对象（不切换标签页）。"""
        code = LIVE_SELECTION_JS_PATH.read_text(encoding="utf-8")
        raw = self.invoke(session_id, code, timeout_ms=8000, timeout=14.0, busy_timeout=busy_timeout)
        if not isinstance(raw, dict):
            raise JlcError("实时选中数据格式异常", "BAD_SELECTION")
        return raw

    def list_docs(self, session_id: str) -> dict[str, Any]:
        """读取当前工程的全部 PCB 与原理图/图页清单（只读）。"""
        code = DOCS_JS_PATH.read_text(encoding="utf-8")
        raw = self.invoke(session_id, code, timeout_ms=30000, timeout=45.0)
        if not isinstance(raw, dict):
            raise JlcError("工程文档清单格式异常", "BAD_DOCS")
        return raw

    def capture_schematic(self, session_id: str, page_uuid: str) -> dict[str, Any]:
        """打开指定原理图图页并读取图元（只读）；兼容 BETA 接口，失败时返回空数据。"""
        if not page_uuid:
            raise JlcError("缺少原理图图页 UUID", "BAD_REQUEST")
        code = SCHEMATIC_JS_PATH.read_text(encoding="utf-8").replace(
            "__PAGE_UUID__", json.dumps(str(page_uuid))
        )
        raw = self.invoke(session_id, code, timeout_ms=60000, timeout=90.0)
        if not isinstance(raw, dict):
            raise JlcError("原理图数据格式异常", "BAD_SCHEMATIC")
        return raw

    def capture_live_schematic(self, session_id: str, page_uuid: str) -> dict[str, Any]:
        """读取当前原理图图页的 DOCHEAD 源码与工程导出 .epro2（只读，用于精确符号渲染）。"""
        if not page_uuid:
            raise JlcError("缺少原理图图页 UUID", "BAD_REQUEST")
        code = LIVE_SCHEMATIC_JS_PATH.read_text(encoding="utf-8").replace(
            "__PAGE_UUID__", json.dumps(str(page_uuid))
        )
        raw = self.invoke(session_id, code, timeout_ms=90000, timeout=120.0)
        if not isinstance(raw, dict):
            raise JlcError("实时原理图源数据格式异常", "BAD_SCHEMATIC")
        return raw

    def create_project(self, session_id: str, name: str, description: str = "") -> dict[str, Any]:
        """在指定嘉立创会话中新建并打开同名工程，等待默认 Board1 生成并导出空白工程备份。"""
        code = NEW_PROJECT_JS_PATH.read_text(encoding="utf-8")
        code = code.replace("__PROJECT_NAME__", json.dumps(str(name), ensure_ascii=False), 1)
        code = code.replace("__PROJECT_DESC__", json.dumps(str(description or ""), ensure_ascii=False), 1)
        raw = self.invoke(session_id, code, timeout_ms=120000, timeout=180.0)
        if not isinstance(raw, dict):
            raise JlcError("嘉立创新建工程返回数据格式异常", "BAD_NEW_PROJECT")
        return raw

    def select_component(self, session_id: str, designator: str) -> dict[str, Any]:
        code = f"""
const target = {json.dumps(designator, ensure_ascii=False)};
const comps = await eda.pcb_PrimitiveComponent.getAll();
const c = comps.find((x) => x.designator === target);
if (!c) throw new Error('未找到位号为 ' + target + ' 的器件');
try {{ await eda.pcb_SelectControl.clearSelected(); }} catch (e) {{}}
const ok = await eda.pcb_SelectControl.doSelectPrimitives([c.primitiveId]);
try {{ await eda.dmt_EditorControl.zoomToSelectedPrimitives(); }} catch (e) {{}}
return {{selected: ok !== false, primitiveId: c.primitiveId, designator: c.designator}};
"""
        return self.invoke(session_id, code, timeout_ms=30000)

    def highlight_net(self, session_id: str, net: str) -> dict[str, Any]:
        code = f"""
const net = {json.dumps(net, ensure_ascii=False)};
try {{ await eda.pcb_Net.unhighlightAllNets(); }} catch (e) {{}}
const ok = await eda.pcb_Net.highlightNet(net);
return {{highlighted: ok !== false, net}};
"""
        return self.invoke(session_id, code, timeout_ms=30000)

    def select_primitive(self, session_id: str, primitive_id: str) -> dict[str, Any]:
        code = f"""
const pid = {json.dumps(str(primitive_id), ensure_ascii=False)};
try {{ await eda.pcb_SelectControl.clearSelected(); }} catch (e) {{}}
const ok = await eda.pcb_SelectControl.doSelectPrimitives([pid]);
try {{ await eda.dmt_EditorControl.zoomToSelectedPrimitives(); }} catch (e) {{}}
return {{selected: ok !== false, primitiveId: pid}};
"""
        return self.invoke(session_id, code, timeout_ms=30000)

    def clear_highlight(self, session_id: str) -> dict[str, Any]:
        code = """
try { await eda.pcb_SelectControl.clearSelected(); } catch (e) {}
try { await eda.pcb_Net.unhighlightAllNets(); } catch (e) {}
return true;
"""
        return self.invoke(session_id, code, timeout_ms=20000)

    def zoom_board(self, session_id: str) -> dict[str, Any]:
        code = "try { await eda.pcb_Document.zoomToBoardOutline(); return true; } catch (e) { return false; }"
        return self.invoke(session_id, code, timeout_ms=20000)

    def run_drc(self, session_id: str) -> dict[str, Any]:
        code = "const r = await eda.pcb_Drc.checkDetailed({includeGroups:true}); return r || null;"
        return self.invoke(session_id, code, timeout_ms=120000, timeout=150.0)

    # ---------- 最近工程 ----------
    def discover_projects(self, limit: int = 30) -> list[dict[str, Any]]:
        dirs: list[str] = []
        for d in self.project_dirs + [str(SAMPLES_DIR)]:
            if d and d not in dirs:
                dirs.append(d)
        exts = {".eprj3": 3, ".eprj2": 2, ".eprj": 1, ".epro2": 1, ".elib": 1}
        skip_dirs = {"node_modules", ".git", "__pycache__", "assets", "static", "data", "captures", "exports"}
        found: list[dict[str, Any]] = []
        seen: set[str] = set()
        for root in dirs:
            if not root or not Path(root).exists():
                continue
            root_path = Path(root)
            if root_path.is_file() and root_path.suffix.lower() in exts:
                key = str(root_path.resolve()).lower()
                if key not in seen:
                    seen.add(key)
                    st = root_path.stat()
                    found.append(self._project_entry(root_path, st, exts[root_path.suffix.lower()]))
                continue
            for cur, dirs_, files in os.walk(root_path):
                rel_depth = len(Path(cur).relative_to(root_path).parts)
                dirs_[:] = [d for d in dirs_ if d.lower() not in skip_dirs and not d.startswith(".") and rel_depth < 4]
                for fn in files:
                    suffix = Path(fn).suffix.lower()
                    if suffix not in exts:
                        continue
                    fp = Path(cur) / fn
                    key = str(fp.resolve()).lower()
                    if key in seen:
                        continue
                    seen.add(key)
                    try:
                        st = fp.stat()
                    except OSError:
                        continue
                    found.append(self._project_entry(fp, st, exts[suffix]))
                    if len(found) > 200:
                        break
                if len(found) > 200:
                    break
        # 优先 .eprj3 与最近修改
        found.sort(key=lambda p: (p["priority"], p["mtime"]), reverse=True)
        bundled = str((SAMPLES_DIR / "official-example" / "eprj3-example.eprj3").resolve())
        for p in found:
            try:
                p["is_bundled"] = str(Path(p["path"]).resolve()) == bundled
                p["exists"] = True
            except Exception:
                p["is_bundled"] = False
        # 内置示例置顶
        found.sort(key=lambda p: (1 if p.get("is_bundled") else 0, p["priority"], p["mtime"]), reverse=True)
        return found[:limit]

    @staticmethod
    def _project_entry(fp: Path, st: os.stat_result, priority: int) -> dict[str, Any]:
        name = fp.stem
        if priority >= 2:
            # 文件夹同名 .eprj3 时取目录名更直观
            if fp.parent.name and fp.parent.name not in ("samples", "official-example") and fp.stem in ("project", fp.parent.name):
                name = fp.parent.name
        return {
            "path": str(fp),
            "name": name,
            "ext": fp.suffix.lower(),
            "dir": str(fp.parent),
            "size": st.st_size,
            "mtime": st.st_mtime,
            "priority": priority,
            "is_bundled": False,
            "exists": True,
        }