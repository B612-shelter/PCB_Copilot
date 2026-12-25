# -*- coding: utf-8 -*-
"""内置合成演示板：LumenDrive-M1 电机驱动载板（96 × 60 mm，2 层）。

说明：这块板完全由脚本合成，仅用于在尚未连接嘉立创 EDA 时展示 UI 与交互，
不代表任何真实产品设计；BOM 中的供应商编号均以 DEMO- 开头。
"""
from __future__ import annotations

import math
from typing import Any

MM = 39.37007874015748  # mil per mm
BOARD_W_MM = 96.0
BOARD_H_MM = 60.0


def _mm(v: float) -> float:
    return round(v * MM, 3)


def _pt(xy: tuple[float, float]) -> list[float]:
    return [xy[0] * MM, xy[1] * MM]


NET_COLORS = {
    "+12V": "#ff8a5b",
    "+5V": "#f6c453",
    "+3V3": "#ff6b7a",
    "GND": "#7aa2ff",
    "SW": "#ffb86b",
    "XTAL_IN": "#a78bfa",
    "XTAL_OUT": "#a78bfa",
    "RESET": "#fb7185",
    "SPI_SCK": "#34d399",
    "SPI_MOSI": "#34d399",
    "MCU_TX": "#38bdf8",
    "MCU_RX": "#38bdf8",
    "UART_TX": "#38bdf8",
    "UART_RX": "#38bdf8",
    "D+": "#c084fc",
    "D-": "#c084fc",
    "ENC_A": "#2dd4bf",
    "ENC_B": "#2dd4bf",
    "G1_CTRL": "#fbbf24",
    "G2_CTRL": "#fbbf24",
    "G1": "#fbbf24",
    "G2": "#fbbf24",
    "PHASE_A": "#ff6b4a",
    "PHASE_B": "#ff6b4a",
    "LED_A": "#a3e635",
    "SPARE_IO": "#94a3b8",
}

POWER_WIDE_NETS = {"+12V", "+5V", "+3V3", "GND", "PHASE_A", "PHASE_B"}


def build_demo_board() -> dict[str, Any]:
    comps: list[dict[str, Any]] = []
    comp_index: dict[str, dict[str, Any]] = {}
    tracks: list[dict[str, Any]] = []
    vias: list[dict[str, Any]] = []
    seq = {"t": 0, "v": 0, "p": 0}

    def add_comp(
        des: str,
        value: str,
        footprint: str,
        x: float,
        y: float,
        w: float,
        h: float,
        pads: list[dict[str, Any]],
        *,
        layer: int = 1,
        kind: str = "ic",
        name: str | None = None,
        manufacturer: str = "示例厂商",
        supplier_id: str | None = None,
        add_into_bom: bool = True,
        attrs: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        comp_id = f"demo-{des.lower()}"
        out_pads = []
        for i, p in enumerate(pads):
            seq["p"] += 1
            pad_layer = p.get("layer", 12 if p.get("hole") else layer)
            out_pads.append(
                {
                    "id": f"{comp_id}-pad-{p['number']}",
                    "number": str(p["number"]),
                    "net": p.get("net", "") or "",
                    "x": _mm(x + p["dx"]),
                    "y": _mm(y + p["dy"]),
                    "w": _mm(p["w"]),
                    "h": _mm(p["h"]),
                    "rotation": p.get("rotation", 0),
                    "shape": p.get("shape", "RECT"),
                    "layer": pad_layer,
                    "hole": _mm(p["hole"]) if p.get("hole") else None,
                }
            )
        comp = {
            "id": comp_id,
            "designator": des,
            "name": name or value,
            "value": value,
            "footprint": footprint,
            "layer": layer,
            "x": _mm(x),
            "y": _mm(y),
            "rotation": 0,
            "kind": kind,
            "body": {"w": _mm(w), "h": _mm(h), "r": _mm(0.5)},
            "pads": out_pads,
            "manufacturer": manufacturer if add_into_bom else "",
            "supplier": "演示数据" if add_into_bom else "",
            "supplier_id": supplier_id or (f"DEMO-{des}" if add_into_bom else ""),
            "add_into_bom": add_into_bom,
            "attrs": attrs or {},
            "description": "",
        }
        comps.append(comp)
        comp_index[des] = {"comp": comp, "x": x, "y": y, "pads_mm": {str(p["number"]): (x + p["dx"], y + p["dy"]) for p in pads}}
        return comp

    def S(number: Any, net: str, dx: float, dy: float, w: float = 0.9, h: float = 0.7, **kw: Any) -> dict[str, Any]:
        return {"number": str(number), "net": net, "dx": dx, "dy": dy, "w": w, "h": h, **kw}

    # ---------- 电源输入与保护 ----------
    add_comp("J1", "DC-005 12V 电源座", "DC-005 THT", 7.0, 27.0, 6.0, 9.0,
             [S(1, "+12V", 0, -3.5, 2.6, 3.0, hole=1.2, shape="ELLIPSE", layer=12),
              S(2, "GND", 0, 3.5, 2.6, 3.0, hole=1.2, shape="ELLIPSE", layer=12)],
             kind="connector", manufacturer="示例连接器", supplier_id="DEMO-J1")
    add_comp("F1", "5A 贴片保险丝", "1206", 13.0, 21.0, 4.6, 2.0,
             [S(1, "+12V", -1.0, 0, 1.4, 1.8), S(2, "+12V", 1.0, 0, 1.4, 1.8)], kind="chip")
    add_comp("D1", "SMBJ15A TVS", "SMB", 12.5, 31.5, 3.4, 2.0,
             [S(1, "+12V", -1.0, 0, 1.2, 1.8), S(2, "GND", 1.0, 0, 1.2, 1.8)], kind="chip")
    add_comp("U1", "TPS5450 降压模块", "Buck-5V Module", 22.0, 13.0, 13.0, 7.0,
             [S(1, "+12V", -4.5, 2.5, 2.4, 2.0), S(2, "GND", -4.5, -2.5, 2.4, 2.0),
              S(3, "SW", 4.5, -2.5, 2.4, 2.0), S(4, "+5V", 4.5, 2.5, 2.4, 2.0)],
             name="TPS5450 5V 降压模块", manufacturer="示例电源", supplier_id="DEMO-U1")
    add_comp("L1", "10µH / 6A", "IND-SMD 10x10", 32.0, 10.8, 4.8, 4.6,
             [S(1, "SW", -1.7, 0, 2.0, 3.2), S(2, "+5V", 1.7, 0, 2.0, 3.2)], kind="inductor")
    add_comp("U2", "AMS1117-3.3", "SOT-223", 39.0, 15.5, 5.4, 4.6,
             [S(1, "GND", -1.3, 1.1, 1.0, 1.4), S(2, "+3V3", 0.0, 1.1, 1.0, 1.4),
              S(3, "+5V", 1.3, 1.1, 1.0, 1.4), S(4, "+3V3", 0.0, -1.6, 3.2, 1.8)],
             kind="ic")
    add_comp("C5", "47µF / 25V", "C1206", 29.0, 20.0, 3.4, 2.0,
             [S(1, "+5V", -1.0, 0, 1.4, 1.8), S(2, "GND", 1.0, 0, 1.4, 1.8)], kind="chip")
    add_comp("C6", "22µF / 16V", "C0805", 44.5, 18.5, 1.8, 1.6,
             [S(1, "+3V3", 0, -0.8, 1.0, 1.2), S(2, "GND", 0, 0.8, 1.0, 1.2)], kind="chip")
    add_comp("C7", "10µF / 16V", "C0805", 41.5, 20.5, 1.8, 1.8,
             [S(1, "+3V3", 0, -0.7, 1.0, 1.2), S(2, "GND", 0, 0.7, 1.0, 1.2)], kind="chip")

    # ---------- 主控 ----------
    mcu_nets = {
        1: "+3V3", 2: "GND", 3: "+3V3", 4: "GND", 5: "RESET", 6: "GND", 7: "+3V3", 8: "GND",
        9: "XTAL_IN", 10: "XTAL_OUT", 11: "GND", 12: "+3V3",
        13: "GND", 14: "GND", 15: "+3V3", 16: "+3V3", 17: "SPI_SCK", 18: "SPI_MOSI",
        19: "SPARE_IO", 20: "", 21: "MCU_TX", 22: "MCU_RX", 23: "+3V3", 24: "GND",
        25: "GND", 26: "GND", 27: "+3V3", 28: "ENC_A", 29: "ENC_B", 30: "+3V3",
        31: "GND", 32: "+3V3", 33: "G1_CTRL", 34: "G2_CTRL", 35: "GND", 36: "+3V3",
        37: "+3V3", 38: "GND", 39: "+3V3", 40: "GND", 41: "GND", 42: "GND",
        43: "GND", 44: "+3V3", 45: "GND", 46: "+3V3", 47: "GND", 48: "+3V3",
    }
    mcu_pads: list[dict[str, Any]] = []
    for pin in range(1, 13):  # 左侧，自上而下
        mcu_pads.append(S(pin, mcu_nets[pin], -8.0, -5.5 + (pin - 1) * 1.0, 1.8, 0.55))
    for pin in range(13, 25):  # 下侧，自左向右
        mcu_pads.append(S(pin, mcu_nets[pin], -5.5 + (pin - 13) * 1.0, 8.0, 0.55, 1.8))
    for pin in range(25, 37):  # 右侧，自下而上
        mcu_pads.append(S(pin, mcu_nets[pin], 8.0, 5.5 - (pin - 25) * 1.0, 1.8, 0.55))
    for pin in range(37, 49):  # 上侧，自右向左
        mcu_pads.append(S(pin, mcu_nets[pin], 5.5 - (pin - 37) * 1.0, -8.0, 0.55, 1.8))
    add_comp("U3", "STM32F103C8T6", "LQFP-48 7x7mm", 51.0, 31.0, 14.0, 14.0, mcu_pads,
             kind="qfp", name="STM32F103C8T6", manufacturer="示例半导体", supplier_id="DEMO-U3")

    add_comp("C1", "100nF / 50V", "C0402", 41.0, 25.0, 1.8, 1.2,
             [S(1, "+3V3", 0, -0.7, 0.8, 0.7), S(2, "GND", 0, 0.7, 0.8, 0.7)], kind="chip")
    add_comp("C2", "100nF / 50V", "C0402", 41.0, 36.0, 1.8, 1.2,
             [S(1, "+3V3", 0, -0.7, 0.8, 0.7), S(2, "GND", 0, 0.7, 0.8, 0.7)], kind="chip")
    add_comp("C3", "100nF / 50V", "C0402", 61.0, 25.0, 1.8, 1.2,
             [S(1, "+3V3", 0, -0.7, 0.8, 0.7), S(2, "GND", 0, 0.7, 0.8, 0.7)], kind="chip")
    add_comp("C4", "100nF / 50V", "C0402", 61.0, 36.0, 1.8, 1.2,
             [S(1, "+3V3", 0, -0.7, 0.8, 0.7), S(2, "GND", 0, 0.7, 0.8, 0.7)], kind="chip")

    add_comp("Y1", "8MHz ±20ppm", "SMD-3225", 36.5, 31.2, 2.8, 1.8,
             [S(1, "XTAL_IN", -1.5, 0, 1.2, 1.4), S(2, "XTAL_OUT", 1.5, 0, 1.2, 1.4)], kind="crystal")
    add_comp("C8", "20pF / 50V", "C0402", 35.5, 35.2, 1.6, 1.8,
             [S(1, "XTAL_IN", 0, -0.7, 0.8, 0.7), S(2, "GND", 0, 0.7, 0.8, 0.7)], kind="chip")
    add_comp("C9", "20pF / 50V", "C0402", 38.0, 35.2, 1.6, 1.8,
             [S(1, "XTAL_OUT", 0, -0.7, 0.8, 0.7), S(2, "GND", 0, 0.7, 0.8, 0.7)], kind="chip")
    add_comp("R6", "10kΩ ±1%", "R0402", 38.5, 44.5, 2.8, 1.5,
             [S(1, "+3V3", -1.0, 0, 0.8, 0.7), S(2, "RESET", 1.0, 0, 0.8, 0.7)], kind="chip")
    add_comp("SW1", "RESET 轻触开关", "SW-SMD 3x4", 38.5, 49.5, 3.0, 2.2,
             [S(1, "RESET", -1.0, 0, 1.1, 1.0), S(2, "GND", 1.0, 0, 1.1, 1.0)], kind="switch")

    # ---------- 栅极驱动与功率级 ----------
    add_comp("U4", "双路栅极驱动", "DFN-8 3x3", 74.0, 17.0, 6.5, 7.5,
             [S(1, "+12V", -4.2, -2.5, 1.6, 0.7), S(2, "GND", -4.2, -0.5, 1.6, 0.7),
              S(3, "G1_CTRL", -4.2, 1.5, 1.6, 0.7), S(4, "GND", -4.2, 3.5, 1.6, 0.7),
              S(5, "+12V", 4.2, -2.5, 1.6, 0.7), S(6, "GND", 4.2, -0.5, 1.6, 0.7),
              S(7, "G2_CTRL", 4.2, 1.5, 1.6, 0.7), S(8, "+3V3", 4.2, 3.5, 1.6, 0.7)],
             name="双路栅极驱动", manufacturer="示例半导体", supplier_id="DEMO-U4")
    add_comp("R7", "10Ω ±1%", "R0402", 67.5, 32.0, 1.4, 2.4,
             [S(1, "G1_CTRL", 0, -1.0, 0.8, 0.7), S(2, "G1", 0, 1.0, 0.8, 0.7)], kind="chip")
    add_comp("R8", "10Ω ±1%", "R0402", 80.0, 30.5, 1.4, 2.4,
             [S(1, "G2_CTRL", 0, -1.0, 0.8, 0.7), S(2, "G2", 0, 1.0, 0.8, 0.7)], kind="chip")
    add_comp("Q1", "N-MOSFET 30V 40A", "PowerPAK 5x6", 72.5, 37.0, 5.0, 5.0,
             [S("G", "G1", -3.3, 0, 1.8, 1.6), S("D", "+12V", 0, -2.0, 2.4, 2.0),
              S("S", "PHASE_A", 0, 2.0, 2.4, 2.0)],
             name="N-MOSFET 30V 40A", manufacturer="示例功率", supplier_id="DEMO-Q1")
    add_comp("Q2", "N-MOSFET 30V 40A", "PowerPAK 5x6", 84.5, 37.0, 5.0, 5.0,
             [S("G", "G2", -3.3, 0, 1.8, 1.6), S("D", "+12V", 0, -2.0, 2.4, 2.0),
              S("S", "PHASE_B", 0, 2.0, 2.4, 2.0)],
             name="N-MOSFET 30V 40A", manufacturer="示例功率", supplier_id="DEMO-Q2")
    add_comp("C10", "1µF / 25V", "C0603", 82.0, 22.0, 2.8, 1.6,
             [S(1, "+3V3", -1.0, 0, 0.9, 0.8), S(2, "GND", 1.0, 0, 0.9, 0.8)], kind="chip")

    # ---------- 接口 ----------
    add_comp("J5", "传感器扩展接口 4P", "Header 1x4 2.0mm", 76.7, 7.5, 6.6, 2.4,
             [S(1, "+3V3", -2.7, 0, 1.0, 1.3, hole=0.6, shape="ELLIPSE", layer=12),
              S(2, "GND", -0.9, 0, 1.0, 1.3, hole=0.6, shape="ELLIPSE", layer=12),
              S(3, "SPI_SCK", 0.9, 0, 1.0, 1.3, hole=0.6, shape="ELLIPSE", layer=12),
              S(4, "SPI_MOSI", 2.7, 0, 1.0, 1.3, hole=0.6, shape="ELLIPSE", layer=12)],
             kind="connector", manufacturer="示例连接器", supplier_id="DEMO-J5")
    add_comp("J2", "XT30 电机输出", "XT30PW-M", 91.5, 31.0, 4.0, 8.5,
             [S(1, "PHASE_A", 0, -2.5, 2.2, 2.6), S(2, "PHASE_B", 0, 2.5, 2.2, 2.6)],
             kind="connector", manufacturer="示例连接器", supplier_id="DEMO-J2")
    add_comp("J3", "编码器接口 4P", "PH2.0-4P", 91.5, 47.95, 3.8, 9.0,
             [S(1, "+5V", 0, -3.45, 1.2, 1.5), S(2, "GND", 0, -1.15, 1.2, 1.5),
              S(3, "ENC_A", 0, 1.15, 1.2, 1.5), S(4, "ENC_B", 0, 3.45, 1.2, 1.5)],
             kind="connector", manufacturer="示例连接器", supplier_id="DEMO-J3")
    add_comp("J4", "USB Type-C 16P", "USB-C-SMD", 33.3, 53.5, 6.6, 3.2,
             [S(1, "+5V", -2.1, 0, 1.0, 1.2), S(2, "GND", -0.7, 0, 1.0, 1.2),
              S(3, "D+", 0.7, 0, 1.0, 1.2), S(4, "D-", 2.1, 0, 1.0, 1.2)],
             kind="connector", manufacturer="示例连接器", supplier_id="DEMO-J4")
    add_comp("U5", "CH340N", "SOP-8", 48.5, 53.2, 6.0, 4.6,
             [S(1, "+5V", -4.0, -1.0, 1.3, 0.65), S(2, "GND", -4.0, 0.0, 1.3, 0.65),
              S(3, "UART_RX", -4.0, 1.0, 1.3, 0.65), S(4, "UART_TX", -4.0, 2.0, 1.3, 0.65),
              S(5, "D+", 4.0, -0.55, 1.3, 0.65), S(6, "D-", 4.0, 0.55, 1.3, 0.65)],
             kind="ic", name="CH340N USB 转串口", manufacturer="示例半导体", supplier_id="DEMO-U5")
    add_comp("R4", "22Ω ±1%", "R0402", 56.0, 46.0, 1.4, 2.4,
             [S(1, "MCU_TX", 0, -1.0, 0.8, 0.7), S(2, "UART_TX", 0, 1.0, 0.8, 0.7)], kind="chip")
    add_comp("R5", "22Ω ±1%", "R0402", 63.5, 46.0, 1.4, 2.4,
             [S(1, "MCU_RX", 0, -1.0, 0.8, 0.7), S(2, "UART_RX", 0, 1.0, 0.8, 0.7)], kind="chip")
    add_comp("R1", "1kΩ ±1%", "R0402", 68.0, 51.0, 1.4, 2.4,
             [S(1, "+3V3", 0, -1.0, 0.8, 0.7), S(2, "LED_A", 0, 1.0, 0.8, 0.7)], kind="chip")
    add_comp("LED1", "绿色 LED", "LED-0603", 68.0, 54.8, 2.2, 2.0,
             [S(1, "LED_A", 0, -0.7, 0.9, 0.7), S(2, "GND", 0, 0.7, 0.9, 0.7)], kind="led")

    # ---------- 安装孔 ----------
    for i, (hx, hy) in enumerate(((3.0, 3.0), (93.0, 3.0), (3.0, 57.0), (93.0, 57.0)), start=1):
        add_comp(f"MH{i}", "M3 安装孔", "MountHole 3.2mm", hx, hy, 5.8, 5.8,
                 [S(1, "GND", 0, 0, 5.8, 5.8, hole=3.2, shape="ELLIPSE", layer=12)],
                 kind="hole", name="Mount Hole", add_into_bom=False)

    def P(des: str, pad: str) -> tuple[float, float]:
        return comp_index[des]["pads_mm"][str(pad)]

    def route(net: str, layer: int, width_mm: float, points: list[tuple[float, float]]) -> None:
        for a, b in zip(points, points[1:]):
            if abs(a[0] - b[0]) < 1e-6 and abs(a[1] - b[1]) < 1e-6:
                continue
            seq["t"] += 1
            tracks.append(
                {
                    "id": f"demo-track-{seq['t']}",
                    "net": net,
                    "layer": layer,
                    "x1": _mm(a[0]), "y1": _mm(a[1]),
                    "x2": _mm(b[0]), "y2": _mm(b[1]),
                    "width": _mm(width_mm),
                }
            )

    def add_via(net: str, x: float, y: float, diameter: float = 0.7, hole: float = 0.32) -> None:
        seq["v"] += 1
        vias.append({"id": f"demo-via-{seq['v']}", "net": net, "x": _mm(x), "y": _mm(y),
                     "diameter": _mm(diameter), "hole": _mm(hole)})

    # ==================== 顶层走线 ====================
    # +12V 主功率路径（1.1 ~ 1.2 mm）
    route("+12V", 1, 1.2, [P("J1", 1), (9.5, 21.0), P("F1", 1)])
    route("+12V", 1, 1.2, [P("F1", 1), P("F1", 2), (14.0, 18.5), (17.0, 15.5), P("U1", 1)])
    route("+12V", 1, 1.1, [P("F1", 2), (14.0, 25.0), (11.5, 27.5), P("D1", 1)])
    route("+12V", 1, 1.2, [P("F1", 2), (14.0, 6.5), (16.0, 4.5), (66.5, 4.5), (69.5, 7.5), (69.5, 14.5), P("U4", 1)])
    route("+12V", 1, 1.1, [P("U4", 5), (81.0, 14.5), (82.5, 16.0), (82.5, 31.5), P("Q2", "D")])
    route("+12V", 1, 1.1, [(82.5, 25.5), (76.5, 25.5), (72.5, 29.5), P("Q1", "D")])

    # GND 输入局部
    route("GND", 1, 1.1, [P("J1", 2), (7.0, 33.5), (10.0, 33.5), (12.0, 31.5), P("D1", 2)])

    # SW / +5V
    route("SW", 1, 1.3, [P("U1", 3), (29.2, 10.5), (29.5, 10.8), P("L1", 1)])
    route("+5V", 1, 1.0, [P("U1", 4), (26.5, 17.3), (28.0, 18.8), P("C5", 1)])
    route("+5V", 1, 1.0, [P("L1", 2), (35.4, 10.8), (36.6, 12.0), (36.6, 18.4), (40.3, 18.4), P("U2", 3)])
    # +5V 通过过孔去底层，再分配到 USB / CH340 / 编码器接口
    route("+5V", 1, 0.8, [P("C5", 1), (28.0, 22.0), (26.0, 24.0)])
    add_via("+5V", 26.0, 24.0)
    route("+5V", 2, 0.8, [(26.0, 24.0), (26.0, 47.0), (30.3, 51.3)])
    add_via("+5V", 30.3, 51.3)
    route("+5V", 1, 0.7, [(30.3, 51.3), (31.2, 52.2), P("J4", 1)])
    route("+5V", 2, 0.8, [(26.0, 47.0), (39.2, 47.0), (43.8, 51.6), (42.8, 51.6)])
    route("+5V", 2, 0.8, [(42.8, 51.6), (43.5, 51.0), (43.5, 52.2)])
    add_via("+5V", 43.5, 52.2)
    route("+5V", 1, 0.6, [(43.5, 52.2), P("U5", 1)])
    route("+5V", 2, 0.8, [(30.3, 51.3), (30.3, 56.4), (88.0, 56.4), (89.8, 54.6), (89.8, 44.5)])
    add_via("+5V", 89.8, 44.5)
    route("+5V", 1, 0.7, [(89.8, 44.5), P("J3", 1)])

    # +3V3 主网络
    route("+3V3", 1, 0.9, [P("U2", 4), (42.6, 13.9), P("C6", 1)])
    route("+3V3", 1, 0.9, [P("U2", 2), (39.0, 18.3), (39.4, 19.8), P("C7", 1)])
    route("+3V3", 1, 0.75, [P("C7", 1), (41.5, 22.2), (61.5, 22.2), (61.5, 23.7), P("C3", 1)])
    route("+3V3", 1, 0.7, [P("C7", 1), (41.5, 21.8), (41.0, 22.3), (41.0, 23.8), P("C1", 1)])
    for pin, x in ((37, 56.5), (39, 54.5), (44, 49.5), (46, 47.5), (48, 45.5)):
        route("+3V3", 1, 0.6, [(x, 22.2), P("U3", pin)])
    route("+3V3", 1, 0.6, [P("C1", 1), (41.0, 25.3), (41.0, 35.3), P("C2", 1)])
    route("+3V3", 1, 0.6, [P("C2", 1), (42.2, 35.3), (43.0, 36.1), P("U3", 12)])
    route("+3V3", 1, 0.6, [P("C2", 1), (39.8, 35.5), (39.8, 42.5), (37.8, 44.5), P("R6", 1)])
    route("+3V3", 1, 0.6, [P("C1", 1), (42.2, 25.1), (43.0, 25.5), P("U3", 1)])
    route("+3V3", 1, 0.7, [P("C3", 1), (62.8, 24.3), (62.8, 35.3), P("C4", 1)])
    route("+3V3", 1, 0.6, [P("C3", 1), (60.2, 24.3), (59.0, 25.5), P("U3", 36)])
    route("+3V3", 1, 0.6, [P("C4", 1), (60.2, 35.3), (59.0, 34.5), P("U3", 27)])
    # +3V3 通过过孔/底层到传感器接口、栅极驱动、LED
    route("+3V3", 1, 0.8, [P("U2", 4), (42.6, 13.9), (42.6, 12.5)])
    add_via("+3V3", 42.6, 12.5)
    route("+3V3", 2, 0.8, [(42.6, 12.5), (70.4, 12.5), (72.9, 10.0), (72.9, 8.6)])
    add_via("+3V3", 72.9, 8.6)
    route("+3V3", 1, 0.6, [(72.9, 8.6), P("J5", 1)])
    route("+3V3", 2, 0.7, [(70.4, 12.5), (70.4, 21.6), (77.6, 21.6), (78.9, 21.7)])
    add_via("+3V3", 78.9, 21.7)
    route("+3V3", 1, 0.6, [(78.9, 21.7), (78.2, 21.0), P("U4", 8)])
    route("+3V3", 2, 0.6, [(70.4, 21.6), (70.4, 48.2), (68.0, 49.2)])
    add_via("+3V3", 68.0, 49.2)
    route("+3V3", 1, 0.5, [(68.0, 49.2), P("R1", 1)])

    # 晶振
    route("XTAL_IN", 1, 0.32, [P("Y1", 1), (35.0, 33.5), (43.0, 33.5), P("U3", 9)])
    route("XTAL_IN", 1, 0.32, [P("Y1", 1), (35.0, 34.5), P("C8", 1)])
    route("XTAL_OUT", 1, 0.32, [P("Y1", 2), (38.0, 34.5), P("C9", 1), (38.6, 34.5), P("U3", 10)])
    # RESET
    route("RESET", 1, 0.35, [P("U3", 5), (41.8, 30.7), (41.8, 41.4), (39.5, 43.7), P("R6", 2)])
    route("RESET", 1, 0.35, [P("R6", 2), (39.5, 46.4), (37.5, 48.4), P("SW1", 1)])

    # 栅极控制
    # 从 MCU 右侧绕到 U4 的第 3 脚
    route("G1_CTRL", 1, 0.38, [P("U3", 33), (60.2, 28.5), (60.2, 26.6), (62.0, 24.8), (64.6, 24.8), (65.8, 23.6), (65.8, 20.0), (68.2, 17.6), (68.2, 18.5), P("U4", 3)])
    route("G1_CTRL", 1, 0.38, [(65.8, 20.6), (65.8, 31.0), P("R7", 1)])
    route("G1", 1, 0.5, [P("R7", 2), (67.5, 34.4), (69.2, 36.1), (69.2, 37.0)])
    route("G2_CTRL", 1, 0.38, [P("U3", 34), (60.2, 27.5), (63.0, 27.5), (64.4, 26.1), (66.6, 26.1), (67.8, 24.9), (67.8, 12.2), (70.0, 10.0), (80.5, 10.0), (82.4, 11.9), (82.4, 16.5), (83.4, 17.5), (83.4, 21.2), (81.0, 23.6), (81.0, 25.0), (80.0, 26.0), (80.0, 28.5), P("R8", 1)])
    route("G2_CTRL", 1, 0.38, [(81.0, 23.6), (80.8, 23.4), (80.8, 18.5), (80.6, 18.5), P("U4", 7)])
    route("G2", 1, 0.5, [P("R8", 2), (80.0, 33.2), (82.0, 35.2), (82.0, 37.0), (81.2, 37.0)])

    # 功率输出 PHASE_A / PHASE_B
    route("PHASE_A", 1, 1.15, [P("Q1", "S"), (72.5, 43.0), (78.5, 43.0), (80.0, 41.5), (80.0, 39.2), (86.8, 32.4), (86.8, 28.5), P("J2", 1)])
    route("PHASE_B", 1, 1.15, [P("Q2", "S"), (84.5, 43.4), (87.4, 43.4), (89.0, 41.8), (89.0, 36.0), P("J2", 2)])

    # 编码器
    route("ENC_A", 1, 0.35, [P("U3", 28), (60.4, 33.5)])
    add_via("ENC_A", 60.4, 33.5)
    route("ENC_A", 2, 0.35, [(60.4, 33.5), (60.4, 40.8), (60.4, 46.4), (62.6, 48.6), (82.6, 48.6), (83.6, 49.1), (89.7, 49.1)])
    add_via("ENC_A", 89.7, 49.1)
    route("ENC_A", 1, 0.35, [(89.7, 49.1), P("J3", 3)])
    route("ENC_B", 1, 0.35, [P("U3", 29), (60.4, 32.5)])
    add_via("ENC_B", 60.4, 32.5)
    route("ENC_B", 2, 0.35, [(60.4, 32.5), (62.4, 34.5), (62.4, 47.4), (65.8, 50.8), (65.8, 53.4), (72.0, 53.4), (73.8, 55.2), (87.0, 55.2), (89.6, 52.6), (89.7, 51.4)])
    add_via("ENC_B", 89.7, 51.4)
    route("ENC_B", 1, 0.35, [(89.7, 51.4), P("J3", 4)])

    # SPI：底层长线到右上角传感器接口
    route("SPI_SCK", 1, 0.32, [P("U3", 17), (49.5, 40.6)])
    add_via("SPI_SCK", 49.5, 40.6)
    route("SPI_SCK", 2, 0.32, [(49.5, 40.6), (49.5, 44.6), (84.6, 44.6), (86.4, 42.8), (86.4, 10.8), (84.8, 9.2), (78.8, 9.2), (78.8, 8.6)])
    add_via("SPI_SCK", 78.8, 8.6)
    route("SPI_SCK", 1, 0.3, [(78.8, 8.6), P("J5", 3)])
    route("SPI_MOSI", 1, 0.32, [P("U3", 18), (50.5, 40.6)])
    add_via("SPI_MOSI", 50.5, 40.6)
    route("SPI_MOSI", 2, 0.32, [(50.5, 40.6), (50.5, 43.2), (83.8, 43.2), (85.2, 42.1), (85.2, 12.4), (84.0, 11.2), (80.2, 11.2), (80.2, 8.6)])
    add_via("SPI_MOSI", 80.2, 8.6)
    route("SPI_MOSI", 1, 0.3, [(80.2, 8.6), (79.4, 8.6), P("J5", 4)])

    # 串口与 USB
    route("MCU_TX", 1, 0.32, [P("U3", 21), (53.5, 40.5), P("R4", 1)])
    route("MCU_RX", 1, 0.32, [P("U3", 22), (54.5, 41.2), (58.3, 45.0), (58.3, 46.2), (63.5, 45.0), P("R5", 1)])
    route("UART_TX", 1, 0.32, [P("R4", 2), (56.0, 48.6), (50.8, 53.8), (46.4, 53.8), (45.4, 54.8), (45.4, 55.2), P("U5", 4)])
    route("UART_RX", 1, 0.32, [P("R5", 2), (63.5, 49.0), (58.4, 54.1), (58.4, 55.4), (49.8, 55.4), (48.4, 54.2), (45.8, 54.2), P("U5", 3)])
    route("D+", 1, 0.32, [P("J4", 3), (34.0, 51.2), (40.8, 51.2), (41.6, 52.0), (41.6, 52.65), P("U5", 5)])
    route("D-", 1, 0.32, [P("J4", 4), (35.4, 54.8), (39.0, 54.8), (40.1, 53.75), P("U5", 6)])
    route("LED_A", 1, 0.35, [P("R1", 2), P("LED1", 1)])

    # GND 焊盘就近打孔（通过铺铜连接）
    skip_gnd_via = {"C7"}
    for c in comps:
        if c["kind"] == "hole":
            continue
        for p in c["pads"]:
            if p["net"] != "GND" or p["layer"] != 1 or c["designator"] in skip_gnd_via:
                continue
            info = comp_index[c["designator"]]
            px, py = p["x"] / MM, p["y"] / MM
            dx, dy = px - info["x"], py - info["y"]
            d = math.hypot(dx, dy) or 1.0
            ux, uy = dx / d, dy / d
            # 对 MCU / 驱动芯片，GND 焊盘统一朝芯片外侧打孔
            if c["designator"] == "U3":
                if abs(dx) >= abs(dy):
                    ux, uy = (1.0 if dx > 0 else -1.0), 0.0
                else:
                    ux, uy = 0.0, (1.0 if dy > 0 else -1.0)
            vx, vy = px + ux * 1.4, py + uy * 1.4
            if vx < 1.2 or vx > BOARD_W_MM - 1.2 or vy < 1.2 or vy > BOARD_H_MM - 1.2:
                continue
            route("GND", 1, 0.5, [(px, py), (vx, vy)])
            add_via("GND", vx, vy, 0.65, 0.3)

    # GND 底层局部主干（连接几个去耦电容 / 开关的地过孔）
    route("GND", 2, 0.65, [(39.5, 50.9), (40.8, 48.8), (40.8, 38.1), (41.0, 38.1)])

    # ==================== 汇总 ====================
    outline = [{"type": "rect", "x": 0.0, "y": 0.0, "w": _mm(BOARD_W_MM), "h": _mm(BOARD_H_MM), "r": _mm(3.2)}]
    layers = [
        {"id": 1, "name": "TopLayer", "label": "顶层", "type": "copper", "color": "#ff6b4a"},
        {"id": 2, "name": "BottomLayer", "label": "底层", "type": "copper", "color": "#4b8bff"},
        {"id": 3, "name": "TopSilkLayer", "label": "顶层丝印", "type": "silk", "color": "#e8e2d2"},
        {"id": 11, "name": "BoardOutLine", "label": "板框", "type": "outline", "color": "#ffd166"},
        {"id": 12, "name": "MultiLayer", "label": "多层", "type": "multi", "color": "#cfd8ea"},
    ]
    nets_meta = [{"name": n, "color": NET_COLORS.get(n, "#8fa3c8")} for n in NET_COLORS]

    drc_violation_unconnected = {
        "id": "demo-drc-1", "rule": "Common", "type": "Unconnected Net", "layer": 1,
        "x": _mm(51.5), "y": _mm(39.0),
        "obj1": "demo-u3", "obj1_type": "Component", "obj2": "demo-u3-pad-19", "obj2_type": "SMD Pad",
        "explanation": "SPARE_IO 网络只有 1 个焊盘，尚未完成布线。",
        "designator": "U3", "severity": "error",
    }
    drc_violation_clearance = {
        "id": "demo-drc-2", "rule": "Electrical", "type": "Clearance Error", "layer": 1,
        "x": _mm(73.9), "y": _mm(33.4),
        "obj1": "demo-q1", "obj1_type": "Component", "obj2": "demo-track-0", "obj2_type": "Track",
        "explanation": "PHASE_A 走线与 Q1 漏极焊盘边缘间距 0.12 mm，低于 0.20 mm 规则。",
        "designator": "Q1", "severity": "error",
    }
    drc_violation_silk = {
        "id": "demo-drc-3", "rule": "Silkscreen", "type": "Silkscreen Overlap", "layer": 3,
        "x": _mm(59.8), "y": _mm(46.1),
        "obj1": "demo-r4", "obj1_type": "Component", "obj2": "demo-r5", "obj2_type": "Component",
        "explanation": "R4 与 R5 的位号丝印重叠，建议错开位号位置。",
        "designator": "R5", "severity": "warning",
    }
    return {
        "source": "demo",
        "title": "轮腿机器人电控 · 演示工程",
        "board": "LumenDrive-M1 电机驱动载板",
        "pcb": "LumenDrive-M1_PCB",
        "pcb_uuid": "demo-pcb-lumendrive-m1",
        "project_uuid": "demo-project-lumendrive",
        "synced_at": None,
        "editor": "内置演示板（合成数据）",
        "is_demo": True,
        "layers": layers,
        "layer_count": 2,
        "outline": outline,
        "components": comps,
        "free_pads": [],
        "tracks": tracks,
        "vias": vias,
        "nets": nets_meta,
        "pours": [{"id": "demo-pour-top", "net": "GND", "layer": 1},
                  {"id": "demo-pour-bottom", "net": "GND", "layer": 2}],
        "drc": {
            "state": "failed",
            "total": 3,
            "failed_items": 0,
            "groups": [
                {"name": "Clearance Error", "count": 1},
                {"name": "Connection Error", "count": 1},
                {"name": "Silkscreen Error", "count": 1},
            ],
            "violations": [drc_violation_unconnected, drc_violation_clearance, drc_violation_silk],
            "checked_at": None,
        },
        "notes": ["内置合成演示板，仅用于界面与交互演示。"],
    }