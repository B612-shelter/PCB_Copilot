"""原理图离线/实时解析（只读）。

支持：
- `.eprj3`：项目描述里的 profile.schematics / profile.sheets，读取 `sch/<原理图>/<图页>.esch2`（V3 日志）；
- `.eprj2`：SQLite `documents` 中旧版 V2 位置数组原理图，以及新版本 V3 日志原理图；
- 实时：由 `core/jlc_schematic.js` 在嘉立创 EDA 内读取当前图页图元，归一化成同一结构。

输出的页面数据只包含绘图所需的二维坐标与文字，不包含任何可写接口。
"""
from __future__ import annotations

import json
import math
import sqlite3
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote

from .local_project import (
    LocalProjectError,
    _doc_items,
    _doc_meta,
    _num,
    _oid_list,
    _oid_str,
    _parse_v2_lines,
    _parse_v3_docs,
    _rotate,
)


# ---------------------------------------------------------------------------
# 通用小工具
# ---------------------------------------------------------------------------
def _f(v: Any, default: float = 0.0) -> float:
    return _num(v, default)


def _get(d: Any, key: str, default: Any = None) -> Any:
    return d.get(key, default) if isinstance(d, dict) else default


def _truthy_visible(v: Any) -> bool:
    if v is None:
        return True
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return v != 0
    return str(v).strip().lower() not in ("false", "0", "no", "none", "null", "")


def _dedupe_text(texts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[tuple[Any, ...]] = set()
    out: list[dict[str, Any]] = []
    for t in texts:
        s = str(t.get("text") or "").strip()
        if not s:
            continue
        key = (round(_f(t.get("x")), 2), round(_f(t.get("y")), 2), s, str(t.get("kind") or ""))
        if key in seen:
            continue
        seen.add(key)
        out.append(t)
    return out


def _arc_points(sx: float, sy: float, rx: float, ry: float, ex: float, ey: float, steps: int = 10) -> list[tuple[float, float]]:
    """把 start / refer / end 三点弧近似成折线（以 refer 为二次贝塞尔控制点）。"""
    pts: list[tuple[float, float]] = []
    for i in range(steps + 1):
        t = i / steps
        mt = 1.0 - t
        pts.append((
            mt * mt * sx + 2 * mt * t * rx + t * t * ex,
            mt * mt * sy + 2 * mt * t * ry + t * t * ey,
        ))
    return pts


def _norm_point(v: Any) -> tuple[float, float] | None:
    if isinstance(v, dict):
        if "x" in v and "y" in v:
            return _f(v.get("x")), _f(v.get("y"))
        return None
    if isinstance(v, (list, tuple)) and len(v) >= 2:
        return _f(v[0]), _f(v[1])
    return None


def _flat_to_pairs(arr: Any) -> list[tuple[float, float]]:
    if isinstance(arr, dict):
        p = _norm_point(arr)
        return [p] if p else []
    if not isinstance(arr, (list, tuple)):
        return []
    out: list[tuple[float, float]] = []
    if arr and all(isinstance(x, (int, float)) for x in arr):
        for i in range(0, len(arr) - 1, 2):
            out.append((_f(arr[i]), _f(arr[i + 1])))
        return out
    for item in arr:
        p = _norm_point(item)
        if p:
            out.append(p)
    return out


def _wire_segments(arr: Any) -> list[list[float]]:
    """V2 WIRE 的 points 可能是 [[x1,y1,x2,y2],...] 或一条折线点数组。"""
    out: list[list[float]] = []
    if not isinstance(arr, (list, tuple)):
        return out
    for item in arr:
        if isinstance(item, (list, tuple)) and len(item) >= 4 and all(isinstance(x, (int, float)) for x in item[:4]):
            if len(item) == 4:
                out.append([_f(item[0]), _f(item[1]), _f(item[2]), _f(item[3])])
            else:
                pts = _flat_to_pairs(item)
                for i in range(len(pts) - 1):
                    out.append([pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1]])
        else:
            pts = _flat_to_pairs(item)
            for i in range(len(pts) - 1):
                out.append([pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1]])
    if not out:
        pts = _flat_to_pairs(arr)
        for i in range(len(pts) - 1):
            out.append([pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1]])
    return out


def _bounds_add(bounds: list[float] | None, x: float, y: float) -> list[float]:
    if bounds is None:
        return [x, y, x, y]
    return [min(bounds[0], x), min(bounds[1], y), max(bounds[2], x), max(bounds[3], y)]


def _page_result(
    *,
    sheet: dict[str, Any],
    wires: list[list[float]],
    shapes: list[dict[str, Any]],
    pins: list[dict[str, Any]],
    texts: list[dict[str, Any]],
    components: list[dict[str, Any]],
    frame: dict[str, Any] | None,
    source: str,
    note: str = "",
) -> dict[str, Any]:
    texts = _dedupe_text(texts)
    bounds: list[float] | None = None
    for w in wires:
        bounds = _bounds_add(bounds, w[0], w[1])
        bounds = _bounds_add(bounds, w[2], w[3])
    for p in pins:
        bounds = _bounds_add(bounds, _f(p.get("x")), _f(p.get("y")))
        bounds = _bounds_add(bounds, _f(p.get("x2")), _f(p.get("y2")))
    for s in shapes:
        for key in ("x1", "y1", "x2", "y2", "cx", "cy"):
            if key in s:
                pass
        if s.get("type") == "rect":
            bounds = _bounds_add(bounds, _f(s.get("x1")), _f(s.get("y1")))
            bounds = _bounds_add(bounds, _f(s.get("x2")), _f(s.get("y2")))
        elif s.get("type") == "poly":
            for pt in s.get("points") or []:
                if isinstance(pt, (list, tuple)) and len(pt) >= 2:
                    bounds = _bounds_add(bounds, _f(pt[0]), _f(pt[1]))
        elif s.get("type") == "circle":
            cx, cy, r = _f(s.get("cx")), _f(s.get("cy")), _f(s.get("r"))
            bounds = _bounds_add(bounds, cx - r, cy - r)
            bounds = _bounds_add(bounds, cx + r, cy + r)
    for t in texts:
        if t.get("kind") == "frame":
            continue
        tx, ty = _f(t.get("x")), _f(t.get("y"))
        txt = str(t.get("text") or "").strip()
        fsize = max(_f(t.get("size"), 8.0), 5.0)
        align = str(t.get("align") or "CENTER_MIDDLE")
        tw = len(txt) * fsize * 0.72 if txt else 0.0
        if align.startswith("LEFT"):
            x1, x2 = tx, tx + tw
        elif align.startswith("RIGHT"):
            x1, x2 = tx - tw, tx
        else:
            x1, x2 = tx - tw / 2, tx + tw / 2
        bounds = _bounds_add(bounds, x1, ty - fsize * 0.6)
        bounds = _bounds_add(bounds, x2, ty + fsize * 0.6)
    for c in components:
        bb = c.get("bbox")
        if isinstance(bb, (list, tuple)) and len(bb) == 4:
            bounds = _bounds_add(bounds, _f(bb[0]), _f(bb[1]))
            bounds = _bounds_add(bounds, _f(bb[2]), _f(bb[3]))
        else:
            bounds = _bounds_add(bounds, _f(c.get("x")), _f(c.get("y")))
    if bounds is None:
        if frame:
            bounds = [_f(frame.get("x1")), _f(frame.get("y1")), _f(frame.get("x2")), _f(frame.get("y2"))]
        else:
            bounds = [0.0, 0.0, 100.0, 100.0]
    pad = max(10.0, max(bounds[2] - bounds[0], bounds[3] - bounds[1]) * 0.06)
    bounds = [bounds[0] - pad, bounds[1] - pad, bounds[2] + pad, bounds[3] + pad]
    return {
        "ok": True,
        "available": True,
        "source": source,
        "sheet": sheet,
        "note": note,
        "page": {
            "width": bounds[2] - bounds[0],
            "height": bounds[3] - bounds[1],
            "bounds": bounds,
            "frame": frame,
            "wires": wires,
            "shapes": shapes,
            "pins": pins,
            "texts": texts,
            "components": components,
            "stats": {
                "components": len(components),
                "wires": len(wires),
                "pins": len(pins),
                "texts": len(texts),
            },
        },
    }


def empty_schematic(sheet: dict[str, Any] | None = None, note: str = "", source: str = "") -> dict[str, Any]:
    return {
        "ok": True,
        "available": False,
        "source": source,
        "sheet": sheet or {},
        "note": note or "当前没有可显示的原理图数据。",
        "page": {
            "width": 100,
            "height": 100,
            "bounds": [0, 0, 100, 100],
            "frame": None,
            "wires": [],
            "shapes": [],
            "pins": [],
            "texts": [],
            "components": [],
            "stats": {"components": 0, "wires": 0, "pins": 0, "texts": 0},
        },
    }


# ---------------------------------------------------------------------------
# V3 原理图（.esch2 / 新 .eprj2）
# ---------------------------------------------------------------------------
class _V3Symbol:
    def __init__(self, doc: dict[str, Any]) -> None:
        self.doc = doc
        self.bbox: list[float] | None = None
        self.rects: list[dict[str, Any]] = []
        self.polys: list[dict[str, Any]] = []
        self.circles: list[dict[str, Any]] = []
        self.arcs: list[dict[str, Any]] = []
        self.pins: list[dict[str, Any]] = []
        self._parse()

    def _parse(self) -> None:
        for _oid, d in _doc_items(self.doc, "PART"):
            bb = d.get("BBOX")
            if isinstance(bb, list) and len(bb) >= 4:
                self.bbox = [_f(bb[0]), _f(bb[1]), _f(bb[2]), _f(bb[3])]
        for _oid, d in _doc_items(self.doc, "RECT"):
            if "dotX1" in d or "x" in d:
                self.rects.append({
                    "x1": _f(d.get("dotX1", d.get("x"))), "y1": _f(d.get("dotY1", d.get("y"))),
                    "x2": _f(d.get("dotX2", _f(d.get("x")) + _f(d.get("width")))), "y2": _f(d.get("dotY2", _f(d.get("y")) + _f(d.get("height")))),
                    "radius": _f(d.get("radiusX", 0)),
                })
        for _oid, d in _doc_items(self.doc, "POLY"):
            pts = _flat_to_pairs(d.get("points"))
            if pts:
                self.polys.append({"points": pts, "closed": bool(d.get("closed"))})
        for _oid, d in _doc_items(self.doc, "CIRCLE"):
            self.circles.append({"cx": _f(d.get("centerX", d.get("cx"))), "cy": _f(d.get("centerY", d.get("cy"))), "r": _f(d.get("radius", d.get("r")))})
        for _oid, d in _doc_items(self.doc, "ARC"):
            self.arcs.append({
                "sx": _f(d.get("startX")), "sy": _f(d.get("startY")),
                "rx": _f(d.get("referX", d.get("startX"))), "ry": _f(d.get("referY", d.get("startY"))),
                "ex": _f(d.get("endX")), "ey": _f(d.get("endY")),
            })
        for _oid, d in _doc_items(self.doc, "PIN"):
            if d.get("display") is False:
                continue
            self.pins.append({
                "x": _f(d.get("x")), "y": _f(d.get("y")),
                "len": _f(d.get("length")), "rot": _f(d.get("rotation")),
                "number": str(d.get("number") or ""),
                "name": str(d.get("name") or ""),
            })

    def bbox_or_none(self) -> list[float] | None:
        if self.bbox and (self.bbox[2] > self.bbox[0] or self.bbox[3] > self.bbox[1]):
            return list(self.bbox)
        xs: list[float] = []
        ys: list[float] = []
        for r in self.rects:
            xs += [r["x1"], r["x2"]]
            ys += [r["y1"], r["y2"]]
        for p in self.polys:
            xs += [q[0] for q in p["points"]]
            ys += [q[1] for q in p["points"]]
        for p in self.pins:
            xs.append(p["x"]); ys.append(p["y"])
        if xs and ys:
            return [min(xs), min(ys), max(xs), max(ys)]
        return None


def _parse_v3_schematic_page(
    text: str,
    *,
    sheet: dict[str, Any],
    source: str,
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    docs = _parse_v3_docs(text)
    if not docs:
        return empty_schematic(sheet, "这个原理图图页里没有解析到图形数据。", source)
    by_type: dict[str, dict[str, dict[str, Any]]] = {}
    for d in docs:
        by_type.setdefault(d["docType"], {})[d["uuid"]] = d
    page_doc = None
    for d in docs:
        if d["docType"] == "SCH_PAGE":
            page_doc = d
            break
    if page_doc is None:
        return empty_schematic(sheet, "这个图页不是较新的 V3 原理图格式，暂时无法渲染。", source)

    symbols = {u: _V3Symbol(d) for u, d in by_type.get("SYMBOL", {}).items()}

    def local_to_world(lx: float, ly: float, cx: float, cy: float, rot: float, mirror: bool) -> tuple[float, float]:
        if mirror:
            lx = -lx
        rx, ry = _rotate(lx, ly, rot)
        return cx + rx, cy + ry

    shapes: list[dict[str, Any]] = []
    pins: list[dict[str, Any]] = []
    texts: list[dict[str, Any]] = []
    components: list[dict[str, Any]] = []
    wires: list[list[float]] = []

    # 图框尺寸（明细栏/边框属性在 page ATTR 里，parentId 为图框元件）
    page_attrs_by_parent: dict[str, dict[str, dict[str, Any]]] = {}
    for _oid, d in _doc_items(page_doc, "ATTR"):
        pid = str(d.get("parentId") or "")
        key = str(d.get("key") or "")
        if pid and key:
            page_attrs_by_parent.setdefault(pid, {})[key] = d
    frame_info = next((a for a in page_attrs_by_parent.values() if "Width" in a and "Height" in a), None)
    frame: dict[str, Any] | None = None
    if frame_info:
        fw = _f(frame_info["Width"].get("value"), 0.0)
        fh = _f(frame_info["Height"].get("value"), 0.0)
        if fw > 0 and fh > 0:
            frame = {"x1": 0.0, "y1": -fh, "x2": fw, "y2": 0.0, "width": fw, "height": fh}

    # 图页元件
    for cid, c in _doc_items(page_doc, "COMPONENT"):
        cx, cy = _f(c.get("x")), _f(c.get("y"))
        rot = _f(c.get("rotation"))
        mirror = bool(c.get("isMirror"))
        cattrs = page_attrs_by_parent.get(cid, {})
        attr_val = lambda k: str((cattrs.get(k) or {}).get("value") or "").strip()

        # 跳过 A4 图纸框（Drawing-Symbol_A4）：绘制简单边框即可，避免把整张图框当成器件
        dev_name = str(c.get("attrs", {}).get("DeviceName") or "") if isinstance(c.get("attrs"), dict) else ""
        sym_id = attr_val("Symbol")
        sym = symbols.get(sym_id)
        is_frame = "Drawing-Symbol" in dev_name or (sym is None and "Width" in cattrs and "Height" in cattrs)
        if is_frame:
            if frame_info is None and "Width" in cattrs and "Height" in cattrs:
                fw = _f(cattrs["Width"].get("value"), 0.0)
                fh = _f(cattrs["Height"].get("value"), 0.0)
                if fw > 0 and fh > 0:
                    frame = {"x1": 0.0, "y1": -fh, "x2": fw, "y2": 0.0, "width": fw, "height": fh}
            continue

        designator = attr_val("Designator")
        comp_name = attr_val("Name") or attr_val("Value") or attr_val("Part Number")
        if sym is None:
            # 找不到符号库时退化成一个占位框，仍保留位号/名称
            w, h = 30.0, 20.0
            x1, y1 = cx - w / 2, cy - h / 2
            x2, y2 = cx + w / 2, cy + h / 2
            shapes.append({"type": "rect", "x1": x1, "y1": y1, "x2": x2, "y2": y2, "stroke": "#7f8b9c", "width": 1.2, "fill": "rgba(127,139,156,0.08)"})
            comp_bbox = [x1, y1, x2, y2]
        else:
            minx = miny = float("inf")
            maxx = maxy = float("-inf")
            for r in sym.rects:
                a = local_to_world(r["x1"], r["y1"], cx, cy, rot, mirror)
                b = local_to_world(r["x2"], r["y2"], cx, cy, rot, mirror)
                x1, y1 = min(a[0], b[0]), min(a[1], b[1])
                x2, y2 = max(a[0], b[0]), max(a[1], b[1])
                shapes.append({"type": "rect", "x1": x1, "y1": y1, "x2": x2, "y2": y2, "stroke": "#9fb0c7", "width": 1.4, "fill": None})
                minx, miny, maxx, maxy = min(minx, x1), min(miny, y1), max(maxx, x2), max(maxy, y2)
            for p in sym.polys:
                pts = [local_to_world(x, y, cx, cy, rot, mirror) for x, y in p["points"]]
                shapes.append({"type": "poly", "points": [[x, y] for x, y in pts], "closed": p["closed"], "stroke": "#9fb0c7", "width": 1.4, "fill": None})
                for x, y in pts:
                    minx, miny, maxx, maxy = min(minx, x), min(miny, y), max(maxx, x), max(maxy, y)
            for cir in sym.circles:
                x, y = local_to_world(cir["cx"], cir["cy"], cx, cy, rot, mirror)
                r = abs(cir["r"])
                shapes.append({"type": "circle", "cx": x, "cy": y, "r": r, "stroke": "#9fb0c7", "width": 1.4, "fill": None})
                minx, miny, maxx, maxy = min(minx, x - r), min(miny, y - r), max(maxx, x + r), max(maxy, y + r)
            for arc in sym.arcs:
                pts = _arc_points(arc["sx"], arc["sy"], arc["rx"], arc["ry"], arc["ex"], arc["ey"])
                pts = [local_to_world(x, y, cx, cy, rot, mirror) for x, y in pts]
                shapes.append({"type": "poly", "points": [[x, y] for x, y in pts], "closed": False, "stroke": "#9fb0c7", "width": 1.4, "fill": None})
                for x, y in pts:
                    minx, miny, maxx, maxy = min(minx, x), min(miny, y), max(maxx, x), max(maxy, y)
            for p in sym.pins:
                a = local_to_world(p["x"], p["y"], cx, cy, rot, mirror)
                rad = math.radians(p["rot"])
                ex, ey = p["x"] + p["len"] * math.cos(rad), p["y"] + p["len"] * math.sin(rad)
                b = local_to_world(ex, ey, cx, cy, rot, mirror)
                pins.append({"x": a[0], "y": a[1], "x2": b[0], "y2": b[1], "number": p["number"], "name": p["name"]})
                minx, miny, maxx, maxy = min(minx, a[0], b[0]), min(miny, a[1], b[1]), max(maxx, a[0], b[0]), max(maxy, a[1], b[1])
            bb = sym.bbox_or_none()
            if bb:
                p1 = local_to_world(bb[0], bb[1], cx, cy, rot, mirror)
                p2 = local_to_world(bb[2], bb[3], cx, cy, rot, mirror)
                minx, miny = min(minx, p1[0], p2[0]), min(miny, p1[1], p2[1])
                maxx, maxy = max(maxx, p1[0], p2[0]), max(maxy, p1[1], p2[1])
            if not (minx < maxx and miny < maxy):
                minx, miny, maxx, maxy = cx - 12, cy - 8, cx + 12, cy + 8
            comp_bbox = [minx, miny, maxx, maxy]

        components.append({
            "id": cid,
            "designator": designator,
            "name": comp_name,
            "x": cx, "y": cy,
            "rotation": rot,
            "bbox": comp_bbox,
        })

        # 元件可见属性文字（位号 / 名称 / 值）
        for key, kind in (("Designator", "ref"), ("Name", "value"), ("Value", "value")):
            ad = cattrs.get(key)
            if not ad:
                continue
            val = str(ad.get("value") or "").strip()
            if not val:
                continue
            if ad.get("valueVisible") is False or ad.get("keyVisible") is None and ad.get("valueVisible") is None:
                # 没有可见标记时，如果有明确坐标就画；否则跳过
                if ad.get("x") is None:
                    continue
            tx, ty = ad.get("x"), ad.get("y")
            if tx is None or ty is None:
                tx = (comp_bbox[0] + comp_bbox[2]) / 2
                ty = comp_bbox[1] - 3 if kind == "ref" else comp_bbox[3] + 8
            texts.append({
                "x": _f(tx), "y": _f(ty), "text": val,
                "size": _f(ad.get("fontSize"), 8.0) or 8.0,
                "rotation": _f(ad.get("rotation"), 0.0),
                "color": "#e5edf7" if kind == "ref" else "#a9b8cc",
                "align": str(ad.get("align") or "CENTER_MIDDLE"),
                "kind": kind,
            })

    # 导线和网络标签：LINE.lineGroup -> WIRE id
    wire_ids = {oid for oid, _d in _doc_items(page_doc, "WIRE")}
    for _oid, d in _doc_items(page_doc, "LINE"):
        group = str(d.get("lineGroup") or "")
        if group and (group in wire_ids or True):
            wires.append([_f(d.get("startX")), _f(d.get("startY")), _f(d.get("endX")), _f(d.get("endY"))])
    # 非导线图元 LINE（没有 lineGroup）也按走线画（部分图页装饰线）
    # 网络标签
    for _oid, d in _doc_items(page_doc, "ATTR"):
        pid = str(d.get("parentId") or "")
        key = str(d.get("key") or "")
        val = str(d.get("value") or "").strip()
        if pid in wire_ids and key == "NET" and val:
            texts.append({
                "x": _f(d.get("x")), "y": _f(d.get("y")), "text": val,
                "size": 7.5, "rotation": _f(d.get("rotation"), 0.0),
                "color": "#7dd3fc", "align": "LEFT_MIDDLE", "kind": "net",
            })

    # 独立文字
    for _oid, d in _doc_items(page_doc, "TEXT"):
        val = str(d.get("content") or d.get("text") or "").strip()
        if val:
            texts.append({
                "x": _f(d.get("x")), "y": _f(d.get("y")), "text": val,
                "size": _f(d.get("fontSize"), 8.0) or 8.0,
                "rotation": _f(d.get("rotation"), 0.0),
                "color": "#cbd5e1", "kind": "text",
            })

    note = ""
    if not components and not wires:
        note = "这个图页里没有解析到元件或导线（可能为空图页）。"
    return _page_result(
        sheet=sheet, wires=wires, shapes=shapes, pins=pins, texts=texts,
        components=components, frame=frame, source=source, note=note,
    )


# ---------------------------------------------------------------------------
# V2 原理图（旧 .eprj2）
# ---------------------------------------------------------------------------
class _V2Symbol:
    def __init__(self, text: str) -> None:
        self.bbox: list[float] | None = None
        self.rects: list[tuple[float, float, float, float]] = []
        self.polys: list[dict[str, Any]] = []
        self.circles: list[tuple[float, float, float]] = []
        self.pins: list[dict[str, Any]] = []
        self._parse(text)

    def _parse(self, text: str) -> None:
        for row in _parse_v2_lines(text):
            typ = str(row[0] or "")
            if typ == "PART" and len(row) >= 3 and isinstance(row[2], dict):
                bb = row[2].get("BBOX")
                if isinstance(bb, list) and len(bb) >= 4:
                    self.bbox = [_f(bb[0]), _f(bb[1]), _f(bb[2]), _f(bb[3])]
            elif typ == "RECT" and len(row) >= 6:
                self.rects.append((_f(row[2]), _f(row[3]), _f(row[4]), _f(row[5])))
            elif typ == "POLY" and len(row) >= 4:
                pts = _flat_to_pairs(row[2])
                if pts:
                    self.polys.append({"points": pts, "closed": bool(row[3])})
            elif typ == "CIRCLE" and len(row) >= 5:
                self.circles.append((_f(row[2]), _f(row[3]), _f(row[4])))
            elif typ == "PIN" and len(row) >= 8 and row[2] not in (0, False):
                # V2 PIN: ["PIN", id, display, flag, x, y, length, rotation, ...]
                self.pins.append({
                    "x": _f(row[4]), "y": _f(row[5]), "len": _f(row[6]), "rot": _f(row[7]),
                })

    def bbox_or_none(self) -> list[float] | None:
        if self.bbox:
            return list(self.bbox)
        xs: list[float] = []
        ys: list[float] = []
        for r in self.rects:
            xs += [r[0], r[2]]; ys += [r[1], r[3]]
        for p in self.polys:
            xs += [q[0] for q in p["points"]]; ys += [q[1] for q in p["points"]]
        for p in self.pins:
            xs.append(p["x"]); ys.append(p["y"])
        if xs and ys:
            return [min(xs), min(ys), max(xs), max(ys)]
        return None


def _parse_v2_schematic_page(
    text: str,
    *,
    sheet: dict[str, Any],
    source: str,
    symbol_loader: Callable[[str], str | None],
) -> dict[str, Any]:
    rows = _parse_v2_lines(text)
    if not rows or str(rows[0][0] if rows else "") not in ("DOCTYPE", "HEAD", "COMPONENT", "WIRE"):
        return empty_schematic(sheet, "这个原理图图页的旧版 V2 数据为空或格式无法识别。", source)

    # 页内属性按 parentId 分组
    attrs_by_parent: dict[str, list[list[Any]]] = {}
    for row in rows:
        if str(row[0] or "") == "ATTR" and len(row) >= 9:
            pid = str(row[2] or "")
            if pid:
                attrs_by_parent.setdefault(pid, []).append(row)

    def attr_val(rows_: list[list[Any]], key: str) -> str:
        for r in rows_:
            if str(r[3] or "") == key:
                return str(r[4] if r[4] is not None else "").strip()
        return ""

    def local_to_world(lx: float, ly: float, cx: float, cy: float, rot: float, mirror: bool) -> tuple[float, float]:
        if mirror:
            lx = -lx
        rx, ry = _rotate(lx, ly, rot)
        return cx + rx, cy + ry

    shapes: list[dict[str, Any]] = []
    pins: list[dict[str, Any]] = []
    texts: list[dict[str, Any]] = []
    components: list[dict[str, Any]] = []
    wires: list[list[float]] = []
    symbol_cache: dict[str, _V2Symbol | None] = {}

    def get_symbol(sym_id: str) -> _V2Symbol | None:
        if sym_id in symbol_cache:
            return symbol_cache[sym_id]
        raw = symbol_loader(sym_id) if sym_id else None
        sym = _V2Symbol(raw) if raw else None
        symbol_cache[sym_id] = sym
        return sym

    comp_ids: set[str] = set()
    for row in rows:
        if str(row[0] or "") != "COMPONENT" or len(row) < 8:
            continue
        cid = str(row[1] or "")
        comp_ids.add(cid)
        cx, cy = _f(row[3]), _f(row[4])
        rot = _f(row[5])
        mirror = bool(_num(row[6], 0))
        crs = attrs_by_parent.get(cid, [])
        designator = attr_val(crs, "Designator")
        name = attr_val(crs, "Name") or attr_val(crs, "Global Net Name")
        sym_id = attr_val(crs, "Symbol")
        sym = get_symbol(sym_id)

        if sym is None:
            x1, y1, x2, y2 = cx - 15, cy - 10, cx + 15, cy + 10
            shapes.append({"type": "rect", "x1": x1, "y1": y1, "x2": x2, "y2": y2, "stroke": "#7f8b9c", "width": 1.2, "fill": "rgba(127,139,156,0.08)"})
            comp_bbox = [x1, y1, x2, y2]
        else:
            minx = miny = float("inf")
            maxx = maxy = float("-inf")
            for (rx1, ry1, rx2, ry2) in sym.rects:
                a = local_to_world(rx1, ry1, cx, cy, rot, mirror)
                b = local_to_world(rx2, ry2, cx, cy, rot, mirror)
                x1, y1, x2, y2 = min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1])
                shapes.append({"type": "rect", "x1": x1, "y1": y1, "x2": x2, "y2": y2, "stroke": "#9fb0c7", "width": 1.4, "fill": None})
                minx, miny, maxx, maxy = min(minx, x1), min(miny, y1), max(maxx, x2), max(maxy, y2)
            for p in sym.polys:
                pts = [local_to_world(x, y, cx, cy, rot, mirror) for x, y in p["points"]]
                shapes.append({"type": "poly", "points": [[x, y] for x, y in pts], "closed": p["closed"], "stroke": "#9fb0c7", "width": 1.4, "fill": None})
                for x, y in pts:
                    minx, miny, maxx, maxy = min(minx, x), min(miny, y), max(maxx, x), max(maxy, y)
            for ccx, ccy, r in sym.circles:
                x, y = local_to_world(ccx, ccy, cx, cy, rot, mirror)
                shapes.append({"type": "circle", "cx": x, "cy": y, "r": abs(r), "stroke": "#9fb0c7", "width": 1.4, "fill": None})
                minx, miny, maxx, maxy = min(minx, x - abs(r)), min(miny, y - abs(r)), max(maxx, x + abs(r)), max(maxy, y + abs(r))
            for p in sym.pins:
                a = local_to_world(p["x"], p["y"], cx, cy, rot, mirror)
                rad = math.radians(p["rot"])
                ex, ey = p["x"] + p["len"] * math.cos(rad), p["y"] + p["len"] * math.sin(rad)
                b = local_to_world(ex, ey, cx, cy, rot, mirror)
                pins.append({"x": a[0], "y": a[1], "x2": b[0], "y2": b[1], "number": "", "name": ""})
                minx, miny, maxx, maxy = min(minx, a[0], b[0]), min(miny, a[1], b[1]), max(maxx, a[0], b[0]), max(maxy, a[1], b[1])
            bb = sym.bbox_or_none()
            if bb:
                p1 = local_to_world(bb[0], bb[1], cx, cy, rot, mirror)
                p2 = local_to_world(bb[2], bb[3], cx, cy, rot, mirror)
                minx, miny = min(minx, p1[0], p2[0]), min(miny, p1[1], p2[1])
                maxx, maxy = max(maxx, p1[0], p2[0]), max(maxy, p1[1], p2[1])
            if not (minx < maxx and miny < maxy):
                minx, miny, maxx, maxy = cx - 12, cy - 8, cx + 12, cy + 8
            comp_bbox = [minx, miny, maxx, maxy]

        components.append({
            "id": cid, "designator": designator, "name": name,
            "x": cx, "y": cy, "rotation": rot, "bbox": comp_bbox,
        })

        # 可见属性文字
        for r in crs:
            key = str(r[3] or "")
            if key not in ("Designator", "Name", "Global Net Name", "Value"):
                continue
            val = str(r[4] if r[4] is not None else "").strip()
            if not val:
                continue
            visible = _truthy_visible(r[6]) if len(r) > 6 else True
            if not visible:
                continue
            tx = r[7] if len(r) > 7 and isinstance(r[7], (int, float)) else None
            ty = r[8] if len(r) > 8 and isinstance(r[8], (int, float)) else None
            if tx is None or ty is None:
                tx = (comp_bbox[0] + comp_bbox[2]) / 2
                ty = comp_bbox[1] - 3 if key == "Designator" else comp_bbox[3] + 8
            texts.append({
                "x": _f(tx), "y": _f(ty), "text": val,
                "size": 7.5, "rotation": _f(r[9]) if len(r) > 9 else 0.0,
                "color": "#e5edf7" if key == "Designator" else "#a9b8cc",
                "align": "CENTER_MIDDLE", "kind": "ref" if key == "Designator" else "value",
            })

    # 页级图元
    for row in rows:
        typ = str(row[0] or "")
        if typ == "WIRE" and len(row) >= 3:
            wires.extend(_wire_segments(row[2]))
        elif typ == "POLY" and len(row) >= 4:
            pts = _flat_to_pairs(row[2])
            if pts and len(pts) >= 2:
                # 页级大边框线（整张 A4 外框）跳过，避免撑爆内容区
                xs = [p[0] for p in pts]; ys = [p[1] for p in pts]
                if (max(xs) - min(xs)) < 1500 and (max(ys) - min(ys)) < 1500:
                    shapes.append({"type": "poly", "points": [[x, y] for x, y in pts], "closed": bool(row[3]), "stroke": "#44546a", "width": 1.2, "fill": None})
        elif typ == "CIRCLE" and len(row) >= 5:
            shapes.append({"type": "circle", "cx": _f(row[2]), "cy": _f(row[3]), "r": abs(_f(row[4])), "stroke": "#9fb0c7", "width": 1.4, "fill": None})
        elif typ == "TEXT" and len(row) >= 6:
            val = str(row[5] or "").strip()
            if val:
                texts.append({"x": _f(row[2]), "y": _f(row[3]), "text": val, "size": 8.0, "rotation": _f(row[4]), "color": "#cbd5e1", "kind": "text", "align": "LEFT_MIDDLE"})
        elif typ == "ATTR" and len(row) >= 9:
            pid = str(row[2] or "")
            key = str(row[3] or "")
            val = str(row[4] if row[4] is not None else "").strip()
            if key == "NET" and val and pid and pid not in comp_ids:
                texts.append({"x": _f(row[7]), "y": _f(row[8]), "text": val, "size": 7.5, "rotation": _f(row[9]) if len(row) > 9 else 0.0, "color": "#7dd3fc", "kind": "net"})

    return _page_result(
        sheet=sheet, wires=wires, shapes=shapes, pins=pins, texts=texts,
        components=components, frame=None, source=source,
    )


# ---------------------------------------------------------------------------
# 工程文档清单（多 PCB / 多原理图 / 多图页）
# ---------------------------------------------------------------------------
def _norm_rel(source: str, project_path: Path) -> Path | None:
    s = str(source or "").strip()
    if not s:
        return None
    p = Path(s)
    if not p.is_absolute():
        p = project_path.parent / p
    return p


def _read_eprj3_docs(path: Path) -> dict[str, Any]:
    try:
        descriptor = json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception as exc:
        raise LocalProjectError(f"无法读取 .eprj3 工程描述文件：{exc}") from exc
    if not isinstance(descriptor, dict):
        raise LocalProjectError("工程描述文件格式不正确（.eprj3 应为 JSON）")
    project_name = str(descriptor.get("name") or path.stem or "未命名工程").strip()
    profile = descriptor.get("profile") if isinstance(descriptor.get("profile"), dict) else {}
    boards = profile.get("boards") if isinstance(profile.get("boards"), dict) else {}
    pcbs_raw = profile.get("pcbs") if isinstance(profile.get("pcbs"), dict) else {}
    schematics_raw = profile.get("schematics") if isinstance(profile.get("schematics"), dict) else {}
    sheets_raw = profile.get("sheets") if isinstance(profile.get("sheets"), dict) else {}

    pcbs: list[dict[str, Any]] = []
    for k, v in pcbs_raw.items():
        if not isinstance(v, dict):
            continue
        title = str(v.get("title") or v.get("name") or k)
        board_uuid = str(v.get("board") or "")
        board_title = str((boards.get(board_uuid) or {}).get("title") or "") if isinstance(boards.get(board_uuid), dict) else ""
        pcb_file = path.parent / "pcb" / f"{title}.epcb2"
        if not pcb_file.exists():
            src = _norm_rel(str(v.get("source") or ""), path)
            if src and src.exists():
                pcb_file = src
        pcbs.append({
            "uuid": str(v.get("uuid") or k),
            "name": title,
            "title": title,
            "board": board_title or title,
            "zIndex": int(_num(v.get("zIndex"), 0)),
            "file": str(pcb_file) if pcb_file.exists() else "",
        })
    pcbs.sort(key=lambda x: x["zIndex"])

    schematics: list[dict[str, Any]] = []
    sheets_by_sch: dict[str, list[dict[str, Any]]] = {}
    for k, v in schematics_raw.items():
        if not isinstance(v, dict):
            continue
        su = str(v.get("uuid") or k)
        name = str(v.get("name") or v.get("title") or su)
        schematics.append({"uuid": su, "name": name, "board": str(v.get("board") or ""), "sheets": []})
        sheets_by_sch[su] = []
    for k, v in sheets_raw.items():
        if not isinstance(v, dict):
            continue
        su = str(v.get("schematic_uuid") or v.get("schematic") or "")
        if not su:
            continue
        sch_name = next((s["name"] for s in schematics if s["uuid"] == su), su)
        title = str(v.get("title") or v.get("name") or k)
        sheet_uuid = str(v.get("uuid") or k)
        # 文件通常在 sch/<原理图名>/<图片名>.esch2，或通过 source 指定
        cands: list[Path] = []
        src = _norm_rel(str(v.get("source") or ""), path)
        if src:
            cands.append(src)
        sch_dir = path.parent / "sch"
        if sch_dir.exists():
            cands.append(sch_dir / sch_name / f"{title}.esch2")
            cands.append(sch_dir / f"{title}.esch2")
            for p in sch_dir.glob(f"*/{title}.esch2"):
                cands.append(p)
        sheet_file = next((p for p in cands if p.exists()), None)
        sh = {
            "uuid": sheet_uuid, "id": sheet_uuid, "title": title, "name": title,
            "schematic_uuid": su, "schematic_name": sch_name,
            "index": int(_num(v.get("zIndex"), 0)),
            "file": str(sheet_file) if sheet_file else "",
        }
        sheets_by_sch.setdefault(su, []).append(sh)
    for s in schematics:
        shs = sheets_by_sch.get(s["uuid"], [])
        shs.sort(key=lambda x: x["index"])
        for i, sh in enumerate(shs):
            sh["index"] = i
            sh["label"] = f'{s["name"]} · {sh["title"]}'
        s["sheets"] = shs
    schematics.sort(key=lambda s: s["name"])
    all_sheets = [sh for s in schematics for sh in s["sheets"]]
    return {
        "ok": True,
        "format": "eprj3",
        "project_name": project_name,
        "project_uuid": str(descriptor.get("uuid") or descriptor.get("owner_uuid") or ""),
        "file_path": str(path),
        "pcbs": pcbs,
        "schematics": schematics,
        "sheets": all_sheets,
        "note": "",
    }


def _read_eprj2_docs(path: Path) -> dict[str, Any]:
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
        pcb_titles = {str(b.get("pcb")): str(b.get("name") or "") for b in boards_json if b.get("pcb")}
        sch_titles = {str(b.get("sch")): str(b.get("name") or "") for b in boards_json if b.get("sch")}

        doc_cols = {r[1] for r in cur.execute("PRAGMA table_info(documents)")}
        sel = ["uuid", "title", "display_title", "docType", "dataStr"]
        for extra in ("schematic_uuid", "sheet_id"):
            if extra in doc_cols:
                sel.append(extra)
        doc_rows = cur.execute(f"select {', '.join(sel)} from documents").fetchall()

        schematics: list[dict[str, Any]] = []
        sheets_by_sch: dict[str, list[dict[str, Any]]] = {}
        sch_order: [str] = []
        if "schematics" in tables:
            scols = {r[1] for r in cur.execute("PRAGMA table_info(schematics)")}
            order = "sort" if "sort" in scols else ("display_name" if "display_name" in scols else "uuid")
            for r in cur.execute(f"select * from schematics order by {order}"):
                sd = dict(r)
                su = str(sd.get("uuid") or "")
                name = str(sd.get("display_name") or sd.get("name") or su)
                schematics.append({"uuid": su, "name": name, "board": "", "sheets": []})
                sheets_by_sch[su] = []
                sch_order.append(su)
        sch_by_uuid = {s["uuid"]: s for s in schematics}

        pcbs: list[dict[str, Any]] = []
        page_rows: list[dict[str, Any]] = []
        for r in doc_rows:
            d = dict(r)
            dt = str(d.get("docType"))
            uuid_ = str(d.get("uuid") or "")
            title = str(d.get("display_title") or d.get("title") or uuid_)
            if dt == "3":
                board = pcb_titles.get(uuid_) or str(d.get("title") or title)
                pcbs.append({"uuid": uuid_, "name": title, "title": title, "board": board, "board_uuid": "", "zIndex": 0})
            elif dt == "1":
                data = d.get("dataStr") or ""
                # 旧版 V2 原理图：首行 ["DOCTYPE","SCH",...]；新版 V3：DOCHEAD 日志
                first = data.lstrip()[:80]
                if '"SCH"' in first or "DOCHEAD" in first or "||" in data[:2000]:
                    page_rows.append(d)

        # 优先用 documents.schematic_uuid 分组；缺失时按 schematics 表归属
        for d in page_rows:
            uuid_ = str(d.get("uuid") or "")
            title = str(d.get("display_title") or d.get("title") or uuid_)
            su = str(d.get("schematic_uuid") or "")
            if not su:
                su = str(d.get("sheet_id") or "")
            if not su:
                if len(schematics) == 1:
                    su = schematics[0]["uuid"]
                elif len(sch_order) == 1:
                    su = sch_order[0]
                else:
                    su = "schematic-default"
            if su not in sch_by_uuid:
                name = sch_titles.get(su) or ("原理图" if su == "schematic-default" else f"原理图 {len(schematics) + 1}")
                sch = {"uuid": su, "name": name, "board": "", "sheets": []}
                schematics.append(sch)
                sch_by_uuid[su] = sch
                sheets_by_sch[su] = []
            sch = sch_by_uuid[su]
            sh = {
                "uuid": uuid_, "id": uuid_, "title": title, "name": title,
                "schematic_uuid": su, "schematic_name": sch["name"],
                "index": len(sheets_by_sch[su]), "file": "",
                "source_kind": "eprj2",
            }
            sheets_by_sch[su].append(sh)
        for s in schematics:
            shs = sheets_by_sch.get(s["uuid"], [])
            for i, sh in enumerate(shs):
                sh["index"] = i
                sh["label"] = f'{s["name"]} · {sh["title"]}'
            s["sheets"] = shs
        all_sheets = [sh for s in schematics for sh in s["sheets"]]
        return {
            "ok": True,
            "format": "eprj2",
            "project_name": project_name,
            "project_uuid": project_uuid,
            "file_path": str(path),
            "pcbs": pcbs,
            "schematics": schematics,
            "sheets": all_sheets,
            "note": "" if all_sheets else "这个工程里没有找到原理图文档（可能只包含 PCB）。",
        }
    except LocalProjectError:
        raise
    except Exception as exc:
        raise LocalProjectError(f"读取原理图文档清单失败：{exc}") from exc
    finally:
        try:
            con.close()
        except Exception:
            pass


def list_local_documents(project_path: str | Path) -> dict[str, Any]:
    p = Path(str(project_path or "").strip()).expanduser()
    if not p.exists() or not p.is_file():
        raise LocalProjectError(f"工程文件不存在：{p}", "NOT_FOUND")
    ext = p.suffix.lower()
    if ext == ".eprj3":
        docs = _read_eprj3_docs(p)
    elif ext == ".eprj2":
        docs = _read_eprj2_docs(p)
    else:
        raise LocalProjectError(f"暂不支持读取 {ext or '未知格式'} 工程的原理图。", "UNSUPPORTED_FORMAT")
    docs["current_pcb_uuid"] = ""
    return docs


# ---------------------------------------------------------------------------
# 取单页原理图
# ---------------------------------------------------------------------------
def _eprj2_page_text(path: Path, sheet_uuid: str) -> tuple[str, str] | None:
    try:
        uri = "file:" + quote(str(path.resolve()).replace("\\", "/")) + "?mode=ro"
        con = sqlite3.connect(uri, uri=True)
        con.row_factory = sqlite3.Row
        row = con.execute("select uuid,title,display_title,dataStr from documents where uuid=?", (sheet_uuid,)).fetchone()
        con.close()
        if not row:
            return None
        return str(row["uuid"]), row["dataStr"] or ""
    except Exception:
        return None


def _v3_load_local_sheet(project_path: Path, sheet_uuid: str) -> dict[str, Any]:
    docs = _read_eprj3_docs(project_path)
    sheet = next((s for s in docs.get("sheets", []) if str(s.get("uuid")) == sheet_uuid), None)
    if sheet is None:
        return empty_schematic({"id": sheet_uuid, "uuid": sheet_uuid}, "没有在当前工程里找到这个原理图图页。", "local")
    f = str(sheet.get("file") or "").strip()
    if not f or not Path(f).exists():
        return empty_schematic(sheet, "没有找到这个图页对应的 .esch2 文件。", "local")
    try:
        text = Path(f).read_text(encoding="utf-8", errors="replace")
    except Exception as exc:
        return empty_schematic(sheet, f"读取原理图文件失败：{exc}", "local")
    return _parse_v3_schematic_page(text, sheet=sheet, source="local")


def _v2_symbol_loader_for(path: Path) -> Callable[[str], str | None]:
    cache: dict[str, str | None] = {}
    con: sqlite3.Connection | None = None
    try:
        uri = "file:" + quote(str(path.resolve()).replace("\\", "/")) + "?mode=ro"
        con = sqlite3.connect(uri, uri=True)
        con.row_factory = sqlite3.Row
    except Exception:
        con = None

    def loader(sym_id: str) -> str | None:
        if sym_id in cache:
            return cache[sym_id]
        val: str | None = None
        if con is not None:
            try:
                row = con.execute("select dataStr from components where uuid=?", (sym_id,)).fetchone()
                if row and row["dataStr"]:
                    val = str(row["dataStr"])
            except Exception:
                val = None
        cache[sym_id] = val
        return val

    return loader


def load_local_sheet(project_path: str | Path, sheet_uuid: str, pcb_uuid: str | None = None) -> dict[str, Any]:
    p = Path(str(project_path or "").strip()).expanduser()
    docs = list_local_documents(p)
    sheet = next((s for s in docs.get("sheets", []) if str(s.get("uuid")) == str(sheet_uuid)), None)
    if sheet is None:
        return empty_schematic({"id": sheet_uuid, "uuid": sheet_uuid}, "没有在当前工程里找到这个原理图图页。", "local")
    if docs.get("format") == "eprj3":
        return _v3_load_local_sheet(p, str(sheet_uuid))
    # eprj2
    got = _eprj2_page_text(p, str(sheet_uuid))
    if not got:
        return empty_schematic(sheet, "没有在 .eprj2 工程库中找到这个原理图图页。", "local")
    _uuid, text = got
    if "||" in text[:5000] or '"DOCHEAD"' in text[:2000] or text.lstrip().startswith("{"):
        return _parse_v3_schematic_page(text, sheet=sheet, source="local")
    return _parse_v2_schematic_page(text, sheet=sheet, source="local", symbol_loader=_v2_symbol_loader_for(p))


# ---------------------------------------------------------------------------
# 实时捕获数据归一化（jlc_schematic.js 返回）
# ---------------------------------------------------------------------------
def normalize_live_schematic(raw: Any, sheet: dict[str, Any] | None = None) -> dict[str, Any]:
    sheet = sheet or {}
    if not isinstance(raw, dict):
        return empty_schematic(sheet, "嘉立创没有返回可用的原理图数据。", "jlc")
    shapes: list[dict[str, Any]] = []
    pins: list[dict[str, Any]] = []
    texts: list[dict[str, Any]] = []
    components: list[dict[str, Any]] = []
    wires: list[list[float]] = []
    for w in raw.get("wires") or []:
        if isinstance(w, dict):
            pts = _flat_to_pairs(w.get("points") or w.get("line") or [])
            for i in range(len(pts) - 1):
                wires.append([pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1]])
        elif isinstance(w, (list, tuple)):
            wires.extend(_wire_segments([w]))
    for c in raw.get("components") or []:
        if not isinstance(c, dict):
            continue
        cx, cy = _f(c.get("x")), _f(c.get("y"))
        rot = _f(c.get("rotation"))
        designator = str(c.get("designator") or "").strip()
        name = str(c.get("name") or c.get("value") or "").strip()
        pins_raw = [p for p in (c.get("pins") or []) if isinstance(p, dict)]
        if not designator and not name:
            continue  # 空占位/图框辅助图元
        if not designator:
            # 电源/网络标签（VIN、GND、+3.3V 等）：以符号 + 文本呈现，不画成元件框
            texts.append({"x": cx, "y": cy - 7.5, "text": name, "size": 8.0, "rotation": 0, "color": "#7dd3fc", "kind": "net"})
            shapes.append({
                "type": "poly",
                "points": [[cx - 5, cy - 3], [cx, cy + 3], [cx + 5, cy - 3]],
                "closed": False, "stroke": "#7dd3fc", "width": 1.2, "fill": None,
            })
            continue
        pin_inner: list[tuple[float, float]] = []
        for p in pins_raw:
            px, py = _f(p.get("x"), cx), _f(p.get("y"), cy)
            prot = _f(p.get("rotation"))
            plen = _f(p.get("length"), 8.0)
            rad = math.radians(prot)
            # 嘉立创引脚坐标是引脚外端点，旋转角指向外侧；向元件主体方向收回 pinLength
            ex, ey = px - plen * math.cos(rad), py - plen * math.sin(rad)
            pin_inner.append((ex, ey))
            pins.append({"x": px, "y": py, "x2": ex, "y2": ey, "number": str(p.get("number") or ""), "name": str(p.get("name") or "")})
        if pin_inner:
            xs = [pt[0] for pt in pin_inner]
            ys = [pt[1] for pt in pin_inner]
            x1, x2, y1, y2 = min(xs), max(xs), min(ys), max(ys)
            if x2 - x1 < 16:
                mid = (x1 + x2) / 2
                x1, x2 = mid - 8, mid + 8
            if y2 - y1 < 10:
                mid = (y1 + y2) / 2
                y1, y2 = mid - 5, mid + 5
        else:
            x1, y1, x2, y2 = cx - 16, cy - 10, cx + 16, cy + 10
        shapes.append({"type": "rect", "x1": x1, "y1": y1, "x2": x2, "y2": y2, "stroke": "#9fb0c7", "width": 1.4, "fill": "rgba(127,139,156,0.06)"})
        components.append({"id": str(c.get("id") or ""), "designator": designator, "name": name, "x": cx, "y": cy, "rotation": rot, "bbox": [x1, y1, x2, y2]})
        if designator:
            texts.append({"x": cx, "y": y1 - 4, "text": designator, "size": 7.5, "rotation": 0, "color": "#e5edf7", "kind": "ref"})
        if name and name != designator and not name.startswith("={"):
            texts.append({"x": cx, "y": y2 + 7, "text": name, "size": 7.0, "rotation": 0, "color": "#a9b8cc", "kind": "value"})
    for t in raw.get("texts") or []:
        if not isinstance(t, dict):
            continue
        val = str(t.get("text") or "").strip()
        if val:
            texts.append({"x": _f(t.get("x")), "y": _f(t.get("y")), "text": val, "size": _f(t.get("size"), 8.0) or 8.0, "rotation": _f(t.get("rotation")), "color": str(t.get("color") or "#cbd5e1"), "kind": str(t.get("kind") or "text")})
    for s in raw.get("shapes") or []:
        if isinstance(s, dict) and s.get("type") in ("rect", "poly", "circle"):
            shapes.append(s)
    note = str(raw.get("note") or "")
    if not components and not wires:
        return empty_schematic(sheet, note or "嘉立创当前原理图页没有读到图元（可能是空图页，或界面尚未打开这张图页）。", "jlc")
    return _page_result(sheet=sheet, wires=wires, shapes=shapes, pins=pins, texts=texts, components=components, frame=None, source="jlc", note=note)