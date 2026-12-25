# -*- coding: utf-8 -*-
"""板图快照：嘉立创原始数据 -> 统一屏幕坐标系，以及统计、规则预检、BOM 与报告生成。"""
from __future__ import annotations

import csv
import io
import json
import math
import re
from collections import Counter, OrderedDict, defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any

MIL_TO_MM = 0.0254
MM_TO_MIL = 1.0 / MIL_TO_MM

COPPER_COLORS = ["#ff6b4a", "#4b8bff", "#22d3ee", "#a78bfa", "#34d399", "#f59e0b", "#f472b6", "#60a5fa"]
COPPER_LABELS = ["顶层", "底层", "内层 1", "内层 2", "内层 3", "内层 4", "内层 5", "内层 6"]

STANDARD_LAYERS = [
    {"id": 3, "name": "TopSilkLayer", "label": "顶层丝印", "type": "silk", "color": "#e8e2d2"},
    {"id": 11, "name": "BoardOutLine", "label": "板框", "type": "outline", "color": "#ffd166"},
    {"id": 12, "name": "MultiLayer", "label": "多层", "type": "multi", "color": "#cfd8ea"},
]

DRC_GROUP_LABELS = {
    "Clearance Error": "安全间距",
    "Clearance Error in the same footprint": "封装内间距",
    "Physical Error": "物理规则",
    "Differential Pair Error": "差分对",
    "Connection Error": "连接性",
    "Netlist Error": "网表",
    "Panel Interference": "拼板干扰",
    "Creepage Error": "爬电距离",
    "Silkscreen Error": "丝印",
    "Silkscreen Overlap": "丝印重叠",
}

ERROR_TYPE_LABELS = {
    "Clearance Error": "安全间距违规",
    "No Connection": "未连接网络",
    "Unconnected Net": "未连接网络",
    "Short Circuit": "短路",
    "Silkscreen Overlap": "丝印重叠",
    "Track Width": "线宽不足",
    "Netlist Error": "网表错误",
}


def _f(v: Any, default: float = 0.0) -> float:
    try:
        if v is None:
            return default
        if isinstance(v, bool):
            return float(v)
        return float(v)
    except Exception:
        return default


def _r(v: float, n: int = 3) -> float:
    return round(float(v), n)


def _is_num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


# ---------------------------------------------------------------------------
# 嘉立创原始轮廓解析
# ---------------------------------------------------------------------------
def _rotate_point(x: float, y: float, cx: float, cy: float, deg: float) -> tuple[float, float]:
    if not deg:
        return x, y
    a = math.radians(deg)
    ca, sa = math.cos(a), math.sin(a)
    dx, dy = x - cx, y - cy
    return cx + dx * ca - dy * sa, cy + dx * sa + dy * ca


def _parse_polygon_cmd(arr: Any) -> list[dict[str, Any]]:
    """解析 JLC 轮廓数组。坐标系为 y 向上。支持 R / 圆 / 多点折线 + ARC 近似。"""
    shapes: list[dict[str, Any]] = []
    if not isinstance(arr, list) or not arr:
        return shapes
    head = arr[0]
    if isinstance(head, str) and head.upper() in ("R", "RECT", "RECTANGLE"):
        nums = [_f(v) for v in arr[1:]]
        if len(nums) < 4:
            return shapes
        x, y, w, h = nums[0], nums[1], nums[2], nums[3]
        rot = nums[4] if len(nums) > 4 else 0.0
        radius = nums[5] if len(nums) > 5 else 0.0
        if abs(rot) < 1e-6:
            shapes.append({"type": "rect", "x": x, "y_top": y, "w": w, "h": h, "r": max(0.0, radius), "rot": 0.0})
        else:
            pts = [(x, y), (x + w, y), (x + w, y - h), (x, y - h)]
            cx, cy = x + w / 2.0, y - h / 2.0
            shapes.append({"type": "poly", "points": [_rotate_point(px, py, cx, cy, rot) for px, py in pts]})
        return shapes
    if isinstance(head, str) and head.upper() in ("C", "CIRCLE", "O", "ELLIPSE"):
        nums = [_f(v) for v in arr[1:]]
        if len(nums) >= 3:
            shapes.append({"type": "circle", "cx": nums[0], "cy": nums[1], "r": abs(nums[2])})
        return shapes

    # 折线 / 多段线：数字按坐标对读取，ARC/CARC 跳过角度参数
    pts: list[tuple[float, float]] = []
    i = 0
    mode = "L"
    while i < len(arr):
        item = arr[i]
        if isinstance(item, str):
            mode = item.upper()
            i += 1
            if mode in ("ARC", "CARC", "CIRCLE_ARC"):
                # 后三个值：x, y, angle
                if i + 1 < len(arr) and _is_num(arr[i]) and _is_num(arr[i + 1]):
                    pts.append((_f(arr[i]), _f(arr[i + 1])))
                    i += 3
                continue
            continue
        if mode in ("ARC", "CARC", "CIRCLE_ARC"):
            if i + 1 < len(arr) and _is_num(arr[i]) and _is_num(arr[i + 1]):
                pts.append((_f(arr[i]), _f(arr[i + 1])))
            i += 3
            continue
        if _is_num(item) and i + 1 < len(arr) and _is_num(arr[i + 1]):
            pts.append((_f(item), _f(arr[i + 1])))
            i += 2
        else:
            i += 1
    if pts:
        shapes.append({"type": "poly", "points": pts})
    return shapes


def parse_jlc_outline(raw_polys: list[dict[str, Any]]) -> list[dict[str, Any]]:
    shapes: list[dict[str, Any]] = []
    for item in raw_polys or []:
        poly = item.get("polygon")
        if isinstance(poly, dict):
            poly = poly.get("polygon") or poly.get("poly")
        if not isinstance(poly, list):
            continue
        shapes.extend(_parse_polygon_cmd(poly))
    return shapes


def _shape_raw_points(shape: dict[str, Any]) -> list[tuple[float, float]]:
    if shape["type"] == "rect":
        x, y, w, h = shape["x"], shape["y_top"], shape["w"], shape["h"]
        return [(x, y), (x + w, y), (x + w, y - h), (x, y - h)]
    if shape["type"] == "poly":
        return list(shape["points"])
    if shape["type"] == "circle":
        cx, cy, r = shape["cx"], shape["cy"], shape["r"]
        return [(cx - r, cy - r), (cx + r, cy + r)]
    return []


def _normalize_outline(shapes: list[dict[str, Any]], min_x: float, max_y: float) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for s in shapes:
        if s["type"] == "rect":
            out.append({
                "type": "rect",
                "x": _r(s["x"] - min_x),
                "y": _r(max_y - s["y_top"]),
                "w": _r(s["w"]),
                "h": _r(s["h"]),
                "r": _r(s.get("r", 0.0)),
            })
        elif s["type"] == "poly":
            out.append({
                "type": "poly",
                "points": [[_r(px - min_x), _r(max_y - py)] for px, py in s["points"]],
            })
        elif s["type"] == "circle":
            out.append({
                "type": "circle",
                "cx": _r(s["cx"] - min_x),
                "cy": _r(max_y - s["cy"]),
                "r": _r(s["r"]),
            })
    return out


# ---------------------------------------------------------------------------
# 焊盘形状
# ---------------------------------------------------------------------------
def _parse_pad_shape(shape: Any, pad_rotation: float) -> dict[str, Any]:
    kind = "RECT"
    w, h = 12.0, 12.0
    rot_extra = 0.0
    points: list[list[float]] | None = None
    if isinstance(shape, list) and shape:
        name = str(shape[0]).upper()
        nums = [v for v in shape[1:] if _is_num(v)]
        if name in ("RECT", "RECTANGLE"):
            if len(nums) >= 2:
                w, h = float(nums[0]), float(nums[1])
            rot_extra = float(nums[2]) if len(nums) >= 3 else 0.0
        elif name in ("ELLIPSE", "OVAL", "CIRCLE", "ROUND", "OBLONG"):
            kind = "ELLIPSE"
            if len(nums) >= 2:
                w, h = float(nums[0]), float(nums[1])
            elif len(nums) == 1:
                w = h = float(nums[0])
        elif name in ("POLYGON", "POLY"):
            kind = "POLYGON"
            if len(nums) >= 6:
                points = [[_r(nums[i]), _r(nums[i + 1])] for i in range(0, len(nums) - 1, 2)]
                xs = [p[0] for p in points]
                ys = [p[1] for p in points]
                w, h = max(xs) - min(xs), max(ys) - min(ys)
                cx, cy = (max(xs) + min(xs)) / 2.0, (max(ys) + min(ys)) / 2.0
                points = [[_r(px - cx), _r(py - cy)] for px, py in points]
            else:
                kind = "RECT"
        else:
            if len(nums) >= 2:
                w, h = float(nums[0]), float(nums[1])
    elif isinstance(shape, str):
        if shape.upper() in ("ELLIPSE", "CIRCLE", "ROUND"):
            kind = "ELLIPSE"
    if w <= 0:
        w = 12.0
    if h <= 0:
        h = 12.0
    if kind == "POLYGON" and not points:
        kind = "RECT"
    screen_rot = (-(pad_rotation + rot_extra)) % 360.0
    res = {"shape": kind, "w": _r(w), "h": _r(h), "rotation": _r(screen_rot, 2)}
    if points:
        res["points"] = points
    return res


def _parse_hole(hole: Any) -> float | None:
    if hole is None:
        return None
    if _is_num(hole):
        d = float(hole)
        return _r(d) if d > 0 else None
    if isinstance(hole, (list, tuple)) and len(hole) >= 2 and _is_num(hole[1]):
        d = float(hole[1])
        return _r(d) if d > 0 else None
    if isinstance(hole, dict):
        for k in ("diameter", "diameterOuter", "size", "value"):
            if _is_num(hole.get(k)):
                return _r(float(hole[k]))
    return None


def _clean_attrs(raw: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in (raw or {}).items():
        if v is None or v == "":
            continue
        if isinstance(v, (str, int, float, bool)):
            sv = str(v)
            if len(sv) > 400:
                continue
            out[str(k)] = v
    return out


def _guess_comp_kind(des: str, footprint: str, pads_count: int) -> str:
    fp = (footprint or "").lower()
    if any(k in fp for k in ("hole", "安装孔")):
        return "hole"
    if any(k in fp for k in ("hdr", "header", "conn", "type-c", "usb", "dc-", "xt30", "xt60", "ph2", "socket", "端子", "排针")):
        return "connector"
    if des.upper().startswith("LED"):
        return "led"
    if "qfp" in fp or "lqfp" in fp:
        return "qfp"
    if "qfn" in fp or "dfn" in fp:
        return "qfn"
    if any(k in fp for k in ("sop", "soic", "tssop", "ssop", "msop", "sot")):
        return "ic"
    if des.upper().startswith(("U", "IC")):
        return "ic"
    return "smd"


def _fallback_body(footprint: str) -> dict[str, float]:
    fp = (footprint or "").upper()
    table = [
        ("0402", 70, 38, 15), ("0603", 95, 48, 18), ("0805", 120, 62, 20), ("1206", 160, 82, 22),
        ("1210", 180, 100, 22), ("2010", 250, 125, 25), ("2512", 320, 160, 28),
        ("SOT-23", 130, 110, 20), ("SOT-223", 260, 150, 22), ("SOT-89", 180, 150, 22),
        ("SOP-8", 200, 160, 18), ("SOIC-8", 200, 160, 18), ("TSSOP", 210, 150, 18),
        ("QFN", 200, 200, 22), ("DFN", 160, 160, 22), ("LQFP", 360, 360, 22), ("QFP", 360, 360, 22),
    ]
    for key, w, h, r in table:
        if key in fp:
            return {"w": float(w), "h": float(h), "r": float(r)}
    if "LED" in fp:
        return {"w": 80.0, "h": 60.0, "r": 18.0}
    return {"w": 120.0, "h": 90.0, "r": 20.0}


def normalize_jlc_drc(drc_raw: dict[str, Any] | None, components: list[dict[str, Any]], origin_raw: dict[str, float]) -> dict[str, Any]:
    """把嘉立创 DRC 原始结果转为工作台格式（坐标转换到屏幕坐标系）。"""
    drc_raw = drc_raw or {}
    min_x = _f(origin_raw.get("minX"), 0.0)
    max_y = _f(origin_raw.get("maxY"), 0.0)
    comps_by_len = sorted([c for c in components if c.get("id")], key=lambda c: len(c["id"]), reverse=True)

    def resolve_designator(obj_id: Any) -> str | None:
        if not obj_id:
            return None
        s = str(obj_id)
        for c in comps_by_len:
            if c["id"] and s.startswith(c["id"]):
                return c.get("designator")
        for c in components:
            for pad in c.get("pads") or []:
                if pad.get("id") == s:
                    return c.get("designator")
        return None

    drc_groups = []
    for g in (drc_raw.get("groups") or []):
        cnt = int(_f(g.get("count"), 0))
        if cnt > 0:
            name = str(g.get("name") or "其它")
            drc_groups.append({"name": name, "label": DRC_GROUP_LABELS.get(name, name), "count": cnt})
    violations = []
    for idx, v in enumerate(drc_raw.get("violations") or []):
        pos = v.get("position") or {}
        err = str(v.get("errorType") or v.get("type") or "DRC Error")
        rule = str(v.get("ruleName") or v.get("rule") or "")
        layer_ids = v.get("layerIds") or ([v.get("layer")] if v.get("layer") else [])
        layer = int(_f(layer_ids[0], 1)) if layer_ids else 1
        vx = _r(_f(pos.get("x")) - min_x) if _is_num(pos.get("x")) else None
        vy = _r(max_y - _f(pos.get("y"))) if _is_num(pos.get("y")) else None
        obj1 = str(v.get("obj1") or "")
        obj2 = str(v.get("obj2") or "")
        des = resolve_designator(obj1) or resolve_designator(obj2)
        el = err.lower()
        severity = "warning" if any(k in el for k in ("silk", "assembly", "silkscreen")) else "error"
        if err == "No Connection":
            # 嘉立创的“未连接”在分组里属于 Connection Error
            if not any(g["name"] == "Connection Error" for g in drc_groups):
                drc_groups.append({"name": "Connection Error", "label": DRC_GROUP_LABELS["Connection Error"], "count": 0})
        violations.append({
            "id": str(v.get("globalIndex") or f"drc-{idx + 1}"),
            "rule": rule,
            "type": err,
            "type_label": ERROR_TYPE_LABELS.get(err, err),
            "layer": layer,
            "x": vx, "y": vy,
            "obj1": obj1, "obj1_type": str(v.get("obj1Type") or ""),
            "obj2": obj2, "obj2_type": str(v.get("obj2Type") or ""),
            "explanation": str(v.get("explanation") or ""),
            "designator": des,
            "severity": severity,
        })
    # 如果嘉立创返回的 groups 中没有非零分组（部分版本 getDrcResult 不带 groups），从违规明细反推
    if not drc_groups and violations:
        cnt = Counter()
        for v in violations:
            group_name = "Connection Error" if v["type"] in ("No Connection", "Unconnected Net") else v["type"]
            cnt[group_name] += 1
        drc_groups = [{"name": k, "label": DRC_GROUP_LABELS.get(k, k), "count": c} for k, c in cnt.most_common()]
    elif violations:
        # 用明细补齐分组计数（嘉立创某些版本 groups 的计数可能为 0）
        for g in drc_groups:
            if g["count"] <= 0:
                if g["name"] == "Connection Error":
                    g["count"] = sum(1 for v in violations if v["type"] in ("No Connection", "Unconnected Net"))
                else:
                    g["count"] = sum(1 for v in violations if v["type"] == g["name"])
        drc_groups = [g for g in drc_groups if g["count"] > 0]
    drc_total = int(_f(drc_raw.get("totalCount"), len(violations)))
    drc_state = str(drc_raw.get("state") or ("passed" if drc_total == 0 and drc_raw else "unknown"))
    return {
        "state": drc_state,
        "total": drc_total,
        "failed_items": int(_f(drc_raw.get("failedItems"), 0)),
        "groups": drc_groups,
        "violations": violations,
        "checked_at": drc_raw.get("checkedAt") or None,
    }


def apply_jlc_drc(snap: dict[str, Any], drc_raw: dict[str, Any]) -> dict[str, Any]:
    """把最新的嘉立创 DRC 结果写回已同步的快照，并刷新统计与规则预检。"""
    snap["drc"] = normalize_jlc_drc(drc_raw, snap.get("components") or [], snap.get("origin_raw") or {})
    if snap.get("stats") is not None:
        snap["stats"]["drc_issues"] = int(snap["drc"].get("total") or 0)
    snap["checks"] = analyze_board(snap)
    return snap["drc"]


# ---------------------------------------------------------------------------
# 嘉立创原始快照标准化
# ---------------------------------------------------------------------------
def normalize_jlc_raw(
    raw: dict[str, Any],
    *,
    session_id: str = "",
    session_title: str = "",
    editor_version: str = "",
    project_path: str = "",
) -> dict[str, Any]:
    project = raw.get("project") or {}
    pcb = raw.get("pcb") or {}
    raw_polys = raw.get("polylines") or []
    raw_comps = raw.get("components") or []
    raw_pads = raw.get("pads") or []
    raw_tracks = raw.get("tracks") or []
    raw_vias = raw.get("vias") or []
    raw_pours = raw.get("pours") or []
    raw_nets = raw.get("nets") or []
    raw_layers = raw.get("layers") or []
    drc_raw = raw.get("drc") or {}
    raw_arc_count = int(raw.get("arc_count") or 0)
    tracks_total = int(raw.get("tracks_total") or len(raw_tracks))

    outline_shapes_raw = parse_jlc_outline(raw_polys)
    raw_pts: list[tuple[float, float]] = []
    for s in outline_shapes_raw:
        raw_pts.extend(_shape_raw_points(s))

    # 若没有板框，用所有图元估算边界
    if not raw_pts:
        for c in raw_comps:
            if _is_num(c.get("x")) and _is_num(c.get("y")):
                raw_pts.append((_f(c["x"]), _f(c["y"])))
        for p in raw_pads:
            if _is_num(p.get("x")) and _is_num(p.get("y")):
                raw_pts.append((_f(p["x"]) + 60, _f(p["y"]) + 60))
                raw_pts.append((_f(p["x"]) - 60, _f(p["y"]) - 60))
        for t in raw_tracks:
            raw_pts.append((_f(t.get("x1")) - 40, _f(t.get("y1")) - 40))
            raw_pts.append((_f(t.get("x2")) + 40, _f(t.get("y2")) + 40))
        for v in raw_vias:
            raw_pts.append((_f(v.get("x")) + 40, _f(v.get("y")) + 40))
    if not raw_pts:
        raw_pts = [(0.0, 0.0), (1000.0, 1000.0)]

    min_x = min(p[0] for p in raw_pts)
    max_x = max(p[0] for p in raw_pts)
    min_y = min(p[1] for p in raw_pts)
    max_y = max(p[1] for p in raw_pts)
    w = max(1.0, max_x - min_x)
    h = max(1.0, max_y - min_y)

    def tx(x: Any) -> float:
        return _r(_f(x) - min_x)

    def ty(y: Any) -> float:
        return _r(max_y - _f(y))

    outline = _normalize_outline(outline_shapes_raw, min_x, max_y)
    bounds = {"minX": 0.0, "minY": 0.0, "maxX": _r(w), "maxY": _r(h), "w": _r(w), "h": _r(h)}

    # 铜层与显示图层
    copper: list[dict[str, Any]] = []
    for l in raw_layers:
        lid = int(_f(l.get("id"), -1))
        ltype = str(l.get("type") or "").upper()
        status = l.get("layerStatus")
        if lid in (1, 2) or (ltype == "SIGNAL" and status == 1 and 15 <= lid <= 30):
            idx = len(copper)
            copper.append({
                "id": lid,
                "name": str(l.get("name") or f"Layer {lid}"),
                "label": COPPER_LABELS[idx] if idx < len(COPPER_LABELS) else f"铜层 {idx + 1}",
                "type": "copper",
                "color": COPPER_COLORS[idx % len(COPPER_COLORS)],
            })
    if not copper:
        copper = [
            {"id": 1, "name": "Top Layer", "label": "顶层", "type": "copper", "color": COPPER_COLORS[0]},
            {"id": 2, "name": "Bottom Layer", "label": "底层", "type": "copper", "color": COPPER_COLORS[1]},
        ]
    layers = copper + STANDARD_LAYERS
    layer_count = len(copper)

    # 器件
    components: list[dict[str, Any]] = []
    for c in raw_comps:
        attrs = _clean_attrs(c.get("otherProperty") or {})
        raw_name = str(c.get("name") or "").strip()
        placeholder = raw_name.startswith("=") or raw_name == ""
        value = str(attrs.get("Value") or "").strip()
        if not value:
            value = str(attrs.get("LCSC Part Name") or attrs.get("Description") or "").strip()
        if not value and not placeholder:
            value = raw_name
        fp = str(c.get("footprint") or "").strip()
        des = str(c.get("designator") or "").strip()
        components.append({
            "id": str(c.get("id") or ""),
            "designator": des or "(未标注)",
            "name": raw_name if not placeholder else (str(attrs.get("LCSC Part Name") or value or fp or "未命名器件")),
            "value": value or "—",
            "footprint": fp or "—",
            "layer": int(_f(c.get("layer"), 1)),
            "x": tx(c.get("x")),
            "y": ty(c.get("y")),
            "rotation": _r((-float(_f(c.get("rotation"), 0.0))) % 360.0, 2),
            "kind": "smd",
            "pads": [],
            "manufacturer": str(c.get("manufacturer") or ""),
            "supplier": str(c.get("supplier") or ""),
            "supplier_id": str(c.get("supplierId") or ""),
            "add_into_bom": bool(c.get("addIntoBom", True)),
            "attrs": attrs,
            "description": str(attrs.get("Description") or ""),
        })
    comp_by_id = {c["id"]: c for c in components if c["id"]}
    comps_by_len = sorted(comp_by_id.values(), key=lambda c: len(c["id"]), reverse=True)

    # 焊盘
    free_pads: list[dict[str, Any]] = []
    for p in raw_pads:
        pid = str(p.get("id") or "")
        pad_rot = _f(p.get("rotation"), 0.0)
        shape = _parse_pad_shape(p.get("shape"), pad_rot)
        hole = _parse_hole(p.get("hole"))
        pad = {
            "id": pid,
            "number": str(p.get("number") or ""),
            "net": str(p.get("net") or ""),
            "x": tx(p.get("x")),
            "y": ty(p.get("y")),
            "shape": shape["shape"],
            "w": shape["w"],
            "h": shape["h"],
            "rotation": shape["rotation"],
            "layer": int(_f(p.get("layer"), 1)),
            "hole": hole,
        }
        if "points" in shape:
            pad["points"] = shape["points"]
        owner = None
        for c in comps_by_len:
            if pid.startswith(c["id"]):
                owner = c
                break
        if owner is not None:
            owner["pads"].append(pad)
        else:
            free_pads.append(pad)

    for c in components:
        c["pads"].sort(key=lambda pad: (len(pad["number"]), pad["number"]))
        c["kind"] = _guess_comp_kind(c["designator"], c["footprint"], len(c["pads"]))
        if not c["pads"]:
            c["body"] = _fallback_body(c["footprint"])

    # 走线 / 过孔 / 铺铜
    tracks = []
    for t in raw_tracks:
        tracks.append({
            "id": str(t.get("id") or ""),
            "net": str(t.get("net") or ""),
            "layer": int(_f(t.get("layer"), 1)),
            "x1": tx(t.get("x1")), "y1": ty(t.get("y1")),
            "x2": tx(t.get("x2")), "y2": ty(t.get("y2")),
            "width": _r(max(1.0, _f(t.get("width"), 10.0))),
        })
    vias = []
    for v in raw_vias:
        vias.append({
            "id": str(v.get("id") or ""),
            "net": str(v.get("net") or ""),
            "x": tx(v.get("x")), "y": ty(v.get("y")),
            "diameter": _r(max(4.0, _f(v.get("diameter"), 24.0))),
            "hole": _r(max(2.0, _f(v.get("hole"), 12.0))),
        })
    pours = [{"id": str(p.get("id") or ""), "net": str(p.get("net") or ""), "layer": int(_f(p.get("layer"), 1))} for p in raw_pours]

    nets_meta = []
    for n in raw_nets:
        nets_meta.append({"name": str(n.get("name") or ""), "color": n.get("color") if isinstance(n.get("color"), str) and n.get("color") else None})

    # DRC
    origin_raw = {"minX": min_x, "maxY": max_y}
    drc = normalize_jlc_drc(drc_raw, components, origin_raw)

    title = str(project.get("name") or session_title or "未命名工程")
    board_name = str(pcb.get("board") or pcb.get("parentBoardName") or "Board")
    pcb_name = str(pcb.get("name") or "PCB")
    editor = f"嘉立创 EDA 专业版{(' ' + editor_version) if editor_version else ''}"
    snap = {
        "source": "jlc",
        "is_demo": False,
        "title": title,
        "board": board_name,
        "pcb": f"{board_name} / {pcb_name}" if board_name and board_name != pcb_name else pcb_name,
        "pcb_name": pcb_name,
        "board_name": board_name,
        "pcb_uuid": str(pcb.get("uuid") or ""),
        "project_uuid": str(project.get("uuid") or ""),
        "synced_at": _now_iso(),
        "editor": editor,
        "editor_version": editor_version,
        "session_id": session_id,
        "session_title": session_title,
        "project_path": project_path,
        "layers": layers,
        "layer_count": layer_count,
        "bounds": bounds,
        "origin_raw": origin_raw,
        "outline": outline,
        "components": components,
        "free_pads": free_pads,
        "tracks": tracks,
        "tracks_total": tracks_total,
        "vias": vias,
        "nets_meta": nets_meta,
        "pours": pours,
        "pours_count": int(raw.get("poured_count") or len(pours)),
        "arc_count": raw_arc_count,
        "drc": drc,
        "capture_url": None,
        "notes": [],
    }
    if tracks_total > len(tracks):
        snap["notes"].append(f"走线数量较多，仅同步前 {len(tracks)} 段用于绘制与统计。")
    return finalize_snapshot(snap)


# ---------------------------------------------------------------------------
# 通用后处理：bounds / 网络统计 / 规则预检
# ---------------------------------------------------------------------------
def _compute_bounds(snap: dict[str, Any]) -> dict[str, float]:
    xs: list[float] = []
    ys: list[float] = []
    for s in snap.get("outline") or []:
        if s.get("type") == "rect":
            xs.extend([s["x"], s["x"] + s["w"]])
            ys.extend([s["y"], s["y"] + s["h"]])
        elif s.get("type") == "poly":
            for px, py in s.get("points") or []:
                xs.append(px)
                ys.append(py)
        elif s.get("type") == "circle":
            xs.extend([s["cx"] - s["r"], s["cx"] + s["r"]])
            ys.extend([s["cy"] - s["r"], s["cy"] + s["r"]])
    if not xs:
        for c in snap.get("components") or []:
            xs.append(_f(c.get("x")))
            ys.append(_f(c.get("y")))
        for c in snap.get("components") or []:
            for p in c.get("pads") or []:
                xs.extend([p["x"] - p.get("w", 0) / 2, p["x"] + p.get("w", 0) / 2])
                ys.extend([p["y"] - p.get("h", 0) / 2, p["y"] + p.get("h", 0) / 2])
    if not xs:
        xs, ys = [0.0, 1000.0], [0.0, 1000.0]
    min_x, max_x = min(xs), max(xs)
    min_y, max_y = min(ys), max(ys)
    w = max(1.0, max_x - min_x)
    h = max(1.0, max_y - min_y)
    return {"minX": _r(min_x), "minY": _r(min_y), "maxX": _r(max_x), "maxY": _r(max_y), "w": _r(w), "h": _r(h)}


def finalize_snapshot(snap: dict[str, Any]) -> dict[str, Any]:
    snap.setdefault("components", [])
    snap.setdefault("free_pads", [])
    snap.setdefault("tracks", [])
    snap.setdefault("vias", [])
    snap.setdefault("pours", [])
    snap.setdefault("outline", [])
    snap.setdefault("notes", [])
    snap.setdefault("layers", [])
    snap["layer_count"] = int(snap.get("layer_count") or len([l for l in snap.get("layers", []) if l.get("type") == "copper"]) or 2)

    bounds = snap.get("bounds")
    if not bounds or not all(k in bounds for k in ("minX", "minY", "w", "h")):
        bounds = _compute_bounds(snap)
    snap["bounds"] = bounds

    # 网络统计
    existing = OrderedDict()
    for n in snap.get("nets_meta") or snap.get("nets") or []:
        if isinstance(n, dict) and n.get("name"):
            existing[n["name"]] = n.get("color")
    pins_by_net: dict[str, list[dict[str, str]]] = defaultdict(list)
    for c in snap["components"]:
        for p in c.get("pads") or []:
            net = (p.get("net") or "").strip()
            if net:
                pins_by_net[net].append({"designator": c.get("designator", ""), "pad": str(p.get("number", ""))})
    for p in snap["free_pads"]:
        net = (p.get("net") or "").strip()
        if net:
            pins_by_net[net].append({"designator": "(焊盘)", "pad": str(p.get("number", ""))})

    length_mil: dict[str, float] = defaultdict(float)
    track_count_by_net: Counter[str] = Counter()
    min_width_by_net: dict[str, float] = {}
    layers_by_net: dict[str, set[int]] = defaultdict(set)
    track_layers: set[int] = set()
    for t in snap["tracks"]:
        net = (t.get("net") or "").strip()
        length = math.hypot(t["x2"] - t["x1"], t["y2"] - t["y1"])
        track_layers.add(int(t.get("layer", 1)))
        if net:
            length_mil[net] += length
            track_count_by_net[net] += 1
            min_width_by_net[net] = min(min_width_by_net.get(net, 1e9), _f(t.get("width"), 0.0))
            layers_by_net[net].add(int(t.get("layer", 1)))

    # 合并网络名
    net_names: list[str] = list(existing.keys())
    for name in list(pins_by_net.keys()) + list(length_mil.keys()):
        if name and name not in existing and name not in net_names:
            net_names.append(name)
    palette = ["#7dd3fc", "#86efac", "#fcd34d", "#f9a8d4", "#c4b5fd", "#fdba74", "#67e8f9"]
    nets_out = []
    for idx, name in enumerate(net_names):
        pins = pins_by_net.get(name, [])
        if not pins and track_count_by_net.get(name, 0) == 0:
            continue
        color = existing.get(name) or palette[idx % len(palette)]
        nets_out.append({
            "name": name,
            "color": color,
            "pin_count": len(pins),
            "pins": pins[:300],
            "length": _r(length_mil.get(name, 0.0), 2),
            "length_mm": _r(length_mil.get(name, 0.0) * MIL_TO_MM, 2),
            "track_count": int(track_count_by_net.get(name, 0)),
            "min_width": _r(min_width_by_net[name], 2) if name in min_width_by_net else None,
            "min_width_mm": _r(min_width_by_net[name] * MIL_TO_MM, 3) if name in min_width_by_net else None,
            "layers": sorted(layers_by_net.get(name, set())),
        })
    snap["nets"] = nets_out

    # 统计
    all_pads = sum(len(c.get("pads") or []) for c in snap["components"]) + len(snap["free_pads"])
    total_len_mil = sum(length_mil.values())
    bw_mm = bounds["w"] * MIL_TO_MM
    bh_mm = bounds["h"] * MIL_TO_MM
    drc = snap.get("drc") or {}
    snap["stats"] = {
        "components": len(snap["components"]),
        "pads": all_pads,
        "nets": len(nets_out),
        "tracks": int(snap.get("tracks_total") or len(snap["tracks"])),
        "track_length_mm": _r(total_len_mil * MIL_TO_MM, 1),
        "vias": len(snap["vias"]),
        "pours": int(snap.get("pours_count") or len(snap["pours"])),
        "drc_issues": int(drc.get("total") or 0),
        "area_mm2": _r(bw_mm * bh_mm, 1),
        "board_w_mm": _r(bw_mm, 2),
        "board_h_mm": _r(bh_mm, 2),
        "layer_count": snap["layer_count"],
        "free_pads": len(snap["free_pads"]),
    }
    snap["_meta_internal"] = {"track_layers": sorted(track_layers)}
    snap["checks"] = analyze_board(snap)
    snap.pop("_meta_internal", None)
    return snap


# ---------------------------------------------------------------------------
# 本地规则预检（不替代 DRC，仅作为 AI 审查前的快速扫描）
# ---------------------------------------------------------------------------
POWER_NET_RE = re.compile(r"^(\+?\d+(\.\d+)?V\d*|VCC|VDD|VIN|VBAT|VUSB|GND|AGND|DGND|PGND|\+?VBUS|.*_PWR|PWR_.*)$", re.I)


def is_power_net(name: str) -> bool:
    n = (name or "").strip()
    if not n:
        return False
    return bool(POWER_NET_RE.match(n)) or n.upper() in {"+3.3V", "+5V", "+12V", "3V3", "5V", "12V", "3.3V", "P3V3", "P5V", "P12V"}


def analyze_board(snap: dict[str, Any]) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    stats = snap.get("stats") or {}
    drc = snap.get("drc") or {}
    nets = snap.get("nets") or []

    # 1. DRC
    total = int(drc.get("total") or 0)
    state = drc.get("state")
    if state in ("passed", "pass", "success") or (total == 0 and state not in (None, "", "unknown")):
        checks.append({"id": "drc", "title": "DRC 检查", "status": "pass",
                       "detail": f"最近一次 DRC 未发现违规（共 {len(drc.get('groups') or [])} 类规则）。"})
    elif total > 0:
        top = "、".join(f"{g.get('label') or g.get('name')} ×{g.get('count')}" for g in (drc.get("groups") or [])[:4])
        checks.append({"id": "drc", "title": "DRC 检查", "status": "error",
                       "detail": f"发现 {total} 项 DRC 违规" + (f"：{top}" if top else "。")})
    else:
        checks.append({"id": "drc", "title": "DRC 检查", "status": "info",
                       "detail": "尚未获取 DRC 结果，连接嘉立创 EDA 后可运行实时 DRC。"})

    # 2. 单焊盘 / 未连接网络
    singles = [n for n in nets if n.get("pin_count") == 1 and n.get("name")]
    if singles:
        names = "、".join(
            f"{n['name']}（{(n.get('pins') or [{}])[0].get('designator', '?')}-{(n.get('pins') or [{}])[0].get('pad', '?')}）"
            for n in singles[:4]
        )
        checks.append({"id": "net_single", "title": "未完成连接的网络", "status": "warn",
                       "detail": f"{len(singles)} 个网络只连接了 1 个焊盘：{names}" + ("…" if len(singles) > 4 else "")})
    else:
        checks.append({"id": "net_single", "title": "网络连接性", "status": "pass",
                       "detail": "所有已命名网络均连接至少 2 个焊盘。"})

    # 3. 电源走线宽度
    advices: list[str] = []
    thin: list[str] = []
    min_w = 20.0  # mil ≈ 0.508 mm
    for n in nets:
        if not is_power_net(n.get("name", "")):
            continue
        mw = n.get("min_width")
        if mw is not None and mw < min_w:
            thin.append(f"{n['name']}（{n.get('min_width_mm', 0):.2f} mm）")
    if thin:
        checks.append({"id": "power_width", "title": "电源走线线宽", "status": "warn",
                       "detail": f"{len(thin)} 个电源类网络存在低于 0.50 mm 的走线：{'、'.join(thin[:5])}" + ("…" if len(thin) > 5 else "")})
    elif any(n.get("track_count", 0) > 0 and is_power_net(n.get("name", "")) for n in nets):
        checks.append({"id": "power_width", "title": "电源走线线宽", "status": "pass",
                       "detail": "已布线的电源类网络线宽均不低于 0.50 mm（20 mil）。"})
    else:
        checks.append({"id": "power_width", "title": "电源走线线宽", "status": "info",
                       "detail": "没有检测到已布线的电源类网络，可能使用了铺铜或尚未布线。"})
    if advices:
        checks[-1]["detail"] += " " + " ".join(advices)

    # 4. 去耦电容覆盖
    comps = snap.get("components") or []
    ic_like = [c for c in comps if re.match(r"^(U|IC)\d", c.get("designator", "")) or c.get("kind") in ("ic", "qfp", "qfn")]
    caps = [c for c in comps if re.match(r"^C\d", c.get("designator", ""))]
    if ic_like:
        if len(caps) == 0:
            checks.append({"id": "decoupling", "title": "去耦电容覆盖", "status": "warn",
                           "detail": f"发现 {len(ic_like)} 个 IC，但没有识别到电容位号，请确认电源引脚去耦。"})
        elif len(caps) < max(1, len(ic_like) // 2):
            checks.append({"id": "decoupling", "title": "去耦电容覆盖", "status": "warn",
                           "detail": f"电容数量（{len(caps)}）相对 IC 数量（{len(ic_like)}）偏少，建议逐个核对电源引脚。"})
        else:
            named = "、".join(f"{c['designator']} {c.get('value', '')}".strip() for c in caps[:5])
            checks.append({"id": "decoupling", "title": "去耦电容覆盖", "status": "pass",
                           "detail": f"{len(ic_like)} 个 IC 对应 {len(caps)} 个电容；示例：{named}" + ("…" if len(caps) > 5 else "")})
    else:
        checks.append({"id": "decoupling", "title": "去耦电容覆盖", "status": "info",
                       "detail": "未识别到 IC 位号（U*），跳过该项检查。"})

    # 5. 悬空焊盘（未分配网络）
    nc_pads = []
    for c in comps:
        if c.get("kind") == "hole":
            continue
        for p in c.get("pads") or []:
            if not (p.get("net") or "").strip() and int(p.get("layer", 1)) != 12:
                nc_pads.append(f"{c.get('designator')}-{p.get('number')}")
    if nc_pads:
        checks.append({"id": "nc_pads", "title": "未分配网络的焊盘", "status": "info",
                       "detail": f"{len(nc_pads)} 个焊盘未分配网络：{'、'.join(nc_pads[:6])}" + ("…" if len(nc_pads) > 6 else "") + "，请确认是否为有意悬空。"})
    else:
        checks.append({"id": "nc_pads", "title": "未分配网络的焊盘", "status": "pass",
                       "detail": "所有表贴/通孔焊盘均已分配网络。"})

    # 6. 跨层走线与过孔
    meta = snap.get("_meta_internal") or {}
    track_layers = meta.get("track_layers") or sorted({int(t.get("layer", 1)) for t in snap.get("tracks") or []})
    if len(track_layers) > 1 and len(snap.get("vias") or []) == 0:
        checks.append({"id": "vias", "title": "跨层互连", "status": "info",
                       "detail": f"走线分布在 {len(track_layers)} 个铜层，但过孔数量为 0。请确认是否使用通孔焊盘换层，或布线尚未完成。"})
    elif snap.get("vias"):
        checks.append({"id": "vias", "title": "跨层互连", "status": "pass",
                       "detail": f"共 {len(snap['vias'])} 个过孔连接不同铜层。"})

    return checks


# ---------------------------------------------------------------------------
# BOM / 导出
# ---------------------------------------------------------------------------
def build_bom(snap: dict[str, Any]) -> list[dict[str, Any]]:
    groups: OrderedDict[tuple, dict[str, Any]] = OrderedDict()
    comps = [c for c in (snap.get("components") or []) if c.get("add_into_bom", True) and c.get("kind") != "hole"]
    comps.sort(key=lambda c: (_natural_key(c.get("designator", "")), c.get("designator", "")))
    for c in comps:
        value = (c.get("value") or "—").strip()
        fp = (c.get("footprint") or "—").strip()
        sid = (c.get("supplier_id") or "").strip()
        key = (value.lower(), fp.lower(), sid.lower())
        if key not in groups:
            groups[key] = {
                "value": value,
                "name": c.get("name") or value,
                "footprint": fp,
                "manufacturer": c.get("manufacturer") or "",
                "supplier": c.get("supplier") or "",
                "supplier_id": sid,
                "qty": 0,
                "designators": [],
                "layers": set(),
            }
        g = groups[key]
        g["qty"] += 1
        g["designators"].append(c.get("designator", ""))
        g["layers"].add("顶层" if int(c.get("layer", 1)) == 1 else "底层")
        if not g["manufacturer"] and c.get("manufacturer"):
            g["manufacturer"] = c.get("manufacturer")
    result = []
    for g in groups.values():
        g = dict(g)
        g["designators"] = sorted(g["designators"], key=_natural_key)
        g["layer_text"] = " / ".join(sorted(g["layers"])) if g["layers"] else "—"
        g.pop("layers", None)
        result.append(g)
    return result


def bom_csv(snap: dict[str, Any]) -> str:
    bom = build_bom(snap)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["位号", "数量", "值 / 规格", "封装", "厂商", "供应商", "供应商编号", "层"])
    for g in bom:
        w.writerow([", ".join(g["designators"]), g["qty"], g["value"], g["footprint"], g["manufacturer"], g["supplier"], g["supplier_id"], g["layer_text"]])
    return "\ufeff" + buf.getvalue()


def _natural_key(s: str) -> list[Any]:
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", s or "")]


def build_report_markdown(snap: dict[str, Any], *, ai_answer: str | None = None, conversation: list[dict[str, Any]] | None = None) -> str:
    stats = snap.get("stats") or {}
    drc = snap.get("drc") or {}
    checks = snap.get("checks") or analyze_board(snap)
    lines: list[str] = []
    lines.append(f"# PCB 审查报告 · {snap.get('board') or snap.get('title') or 'PCB'}")
    lines.append("")
    lines.append(f"- 生成时间：{datetime.now().astimezone().strftime('%Y-%m-%d %H:%M:%S')}")
    lines.append(f"- 工程：{snap.get('title') or '—'}")
    lines.append(f"- PCB：{snap.get('pcb') or '—'}")
    lines.append(f"- 数据来源：{'内置演示板（合成数据）' if snap.get('source') == 'demo' else (snap.get('editor') or '嘉立创 EDA 专业版')}")
    if snap.get("synced_at"):
        lines.append(f"- 同步时间：{snap['synced_at']}")
    lines.append("")
    lines.append("## 板图概览")
    lines.append("")
    lines.append("| 指标 | 数值 |")
    lines.append("| --- | --- |")
    lines.append(f"| 板框尺寸 | {stats.get('board_w_mm', 0)} × {stats.get('board_h_mm', 0)} mm |")
    lines.append(f"| 层数 | {stats.get('layer_count', 0)} 层 |")
    lines.append(f"| 元器件 | {stats.get('components', 0)} 个 |")
    lines.append(f"| 焊盘 | {stats.get('pads', 0)} 个 |")
    lines.append(f"| 网络 | {stats.get('nets', 0)} 个 |")
    lines.append(f"| 走线 | {stats.get('tracks', 0)} 段，总长 {stats.get('track_length_mm', 0)} mm |")
    lines.append(f"| 过孔 | {stats.get('vias', 0)} 个 |")
    lines.append(f"| DRC 违规 | {stats.get('drc_issues', 0)} 项（状态：{drc.get('state', 'unknown')}） |")
    lines.append("")

    lines.append("## 规则预检")
    lines.append("")
    icon = {"pass": "通过", "warn": "注意", "error": "问题", "info": "提示"}
    for c in checks:
        lines.append(f"- **[{icon.get(c.get('status'), c.get('status'))}] {c.get('title')}**：{c.get('detail')}")
    lines.append("")

    if drc.get("total"):
        lines.append("## DRC 违规明细")
        lines.append("")
        lines.append("| # | 类型 | 位号 | 坐标 (mm) | 说明 |")
        lines.append("| --- | --- | --- | --- | --- |")
        for i, v in enumerate((drc.get("violations") or [])[:60], start=1):
            x = f"{v['x'] * MIL_TO_MM:.2f}" if v.get("x") is not None else "—"
            y = f"{v['y'] * MIL_TO_MM:.2f}" if v.get("y") is not None else "—"
            lines.append(f"| {i} | {v.get('type_label') or v.get('type')} | {v.get('designator') or '—'} | {x}, {y} | {v.get('explanation') or '—'} |")
        if len(drc.get('violations') or []) > 60:
            lines.append(f"| … | 其余 {len(drc['violations']) - 60} 项略 | | | |")
        lines.append("")

    lines.append("## 物料清单（按值合并）")
    lines.append("")
    lines.append("| 位号 | 数量 | 值 / 规格 | 封装 | 厂商 | 供应商编号 |")
    lines.append("| --- | --- | --- | --- | --- | --- |")
    for g in build_bom(snap):
        lines.append(f"| {', '.join(g['designators'])} | {g['qty']} | {g['value']} | {g['footprint']} | {g['manufacturer'] or '—'} | {g['supplier_id'] or '—'} |")
    lines.append("")

    if snap.get("source") == "demo":
        lines.append("> 注：本报告中的板图与物料为内置合成演示数据，不代表真实可制造设计。")
        lines.append("")

    # 取最近一次 AI 助手回答作为审查意见
    answer = ai_answer
    if not answer and conversation:
        for m in reversed(conversation):
            if m.get("role") == "assistant" and (m.get("content") or "").strip():
                answer = m["content"]
                break
    if answer:
        lines.append("## AI 审查意见（最近一次回答）")
        lines.append("")
        lines.append(answer.strip())
        lines.append("")
    else:
        lines.append("## AI 审查意见")
        lines.append("")
        lines.append("_尚未生成 AI 回答。可在板图工作台选择“全面审查这块板”后再导出报告。_")
        lines.append("")
    return "\n".join(lines)