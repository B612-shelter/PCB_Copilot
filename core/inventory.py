# -*- coding: utf-8 -*-
"""内嵌的「硬件物料核对清单 + 库存台账」。

由原独立桌面工具（tkinter）迁移为 PCB Copilot 的工作台模块，保留原有业务口径：
  · 导入物料表（.xlsx / .xlsm / .csv），自动识别表头与列，生成逐项打勾的核对清单；
  · 勾选进度按「文件 + 工作表」自动保存，重新读取 / 重开工作台可恢复；
  · 核对打勾或「核对库存」时询问这份 BOM 做几套：仅核对，或按套数扣库存、缺料按起订量入库；
  · 库存台账（库存 / 起订量 / 递增量 / 实物计量）、采购入库、手动盘点、变动流水、导出；
  · 可选「立创核验」：OAuth 2.0（PKCE）授权后经立创 MCP 验证型号并用器件类型命名。

本模块不依赖 tkinter；Excel 读写使用 openpyxl（仅导入 / 导出 Excel 时需要）。
"""
from __future__ import annotations

import base64
import csv
import datetime
import hashlib
import http.server
import json
import math
import os
import re
import secrets
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
import webbrowser

from .config import (
    DATA_DIR,
    EXPORT_DIR,
    INVENTORY_BOMS_DIR,
    INVENTORY_DIR,
    INVENTORY_SAMPLE_BOM,
    INVENTORY_STATE_DIR,
)

# --- 立创商城 Agent（lcsc-agent skill v1.1.31）的 OAuth 2.0 + MCP 参数 ---------
LCSC_MCP_URL = "https://agent.szlcsc.com/mcp"
LCSC_AUTHORIZE_URL = "https://passport.jlc.com/oauth/authorize"
LCSC_TOKEN_URL = "https://passport.jlc.com/oauth/token"
LCSC_REDIRECT_URI = "http://127.0.0.1:39477/oauth/callback"
LCSC_SCOPE = "mcp:invoke offline_access"
LCSC_RESOURCE = "https://agent.szlcsc.com/mcp"
LCSC_CLIENT_ID = "cli_9bc55cc3ac94437fafb4046c246ab25e"
LCSC_PROTOCOL_VERSION = "2025-06-18"
LCSC_SKILL_VERSION = "1.1.31"
LCSC_SEARCH_LIMIT = 40

FIELD_ORDER = ["name", "value", "mfr", "spec", "footprint", "qty"]
FIELD_LABELS = {
    "name": "名称（器件类型）",
    "value": "数值",
    "mfr": "厂家",
    "spec": "规格型号",
    "footprint": "封装",
    "qty": "数量（每套用量）",
}

# 关键字 -> 权重（精确命中取权重，前缀 0.82，包含 0.55）
PATTERNS = {
    "name": [("名称", 100), ("物料名称", 98), ("元件名称", 98), ("器件名称", 98),
             ("品名", 92), ("器件类型", 96), ("类型", 68), ("类别", 68),
             ("名称值", 88), ("comment", 92),
             ("元件", 58), ("器件", 58), ("描述", 58), ("description", 58)],
    "value": [("数值", 100), ("标称值", 96), ("参数值", 90), ("值", 84),
              ("阻值", 88), ("容值", 88), ("value", 100), ("val", 80)],
    "mfr": [("厂家", 100), ("制造商", 98), ("生产厂家", 98), ("厂商", 96),
            ("品牌", 92), ("原厂", 90), ("供应商", 84),
            ("manufacturer", 100), ("mfr", 92), ("vendor", 90), ("brand", 88)],
    "spec": [("规格型号", 100), ("型号规格", 98), ("规格", 88), ("型号", 88),
             ("manufacturerpart", 96), ("mpn", 90), ("partnumber", 90),
             ("料号", 90), ("物料编码", 86), ("供应商型号", 80),
             ("描述", 74), ("description", 68), ("参数", 62)],
    "footprint": [("封装", 100), ("footprint", 100), ("package", 96),
                  ("封装形式", 96), ("封装尺寸", 82)],
    "qty": [("数量", 100), ("单套用量", 98), ("每套数量", 98), ("每套用量", 98),
            ("用量", 94), ("单机用量", 94), ("单板用量", 94), ("需求数量", 90),
            ("数量perboard", 96), ("quantity", 100), ("qty", 100), ("qtyperboard", 96),
            ("个数", 72), ("数目", 72), ("pcs", 70)],
}

SKIP_LABELS = {"合计", "总计", "小计", "total", "subtotal", "小记", "共"}

SUPPLIER_PATTERNS = [("supplierpart", 100), ("供应商编号", 100), ("供应商料号", 98),
                     ("立创编号", 100), ("立创料号", 98), ("立创商城编号", 100),
                     ("lcscpart", 100), ("lcsc编号", 100), ("jlcpart", 96),
                     ("嘉立创编号", 100), ("商品编号", 96), ("商品编码", 94)]
LCSC_CODE_RE = re.compile(r"[Cc]\d{4,}")


class InventoryError(ValueError):
    """面向用户的业务错误（接口返回 400，前端直接 toast 提示）。"""


# ----------------------------------------------------------------------------
# 基础工具
# ----------------------------------------------------------------------------
def now_str() -> str:
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M")


def normalize(text) -> str:
    t = str(text or "")
    t = re.sub(r"[\s\-_/\\()（）\[\]【】:：.、,，]+", "", t)
    return t.lower()


def col_letter(n: int) -> str:
    s = ""
    n = int(n)
    while n > 0:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def natural_key(text):
    parts = re.split(r"(\d+)", str(text or ""))
    key = []
    for p in parts:
        if not p:
            continue
        if p.isdigit():
            key.append((0, int(p)))
        else:
            key.append((1, p.lower()))
    return key


def sanitize_name(text) -> str:
    t = str(text or "").strip()
    t = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", t)
    return t.strip(" ._")[:80] or "未命名"


def cell_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime.datetime):
        if value.hour == 0 and value.minute == 0 and value.second == 0:
            return value.strftime("%Y-%m-%d")
        return value.strftime("%Y-%m-%d %H:%M")
    if isinstance(value, datetime.date):
        return value.strftime("%Y-%m-%d")
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, float):
        if value.is_integer():
            return str(int(value))
        return ("%.6f" % value).rstrip("0").rstrip(".")
    return str(value).strip()


def atomic_write_json(path: str, data) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, path)


def load_json(path: str, default=None):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def unique_path(directory: str, filename: str) -> str:
    """如果同名文件已存在，自动加 _2、_3 … 后缀，避免覆盖用户上一次导出。"""
    os.makedirs(directory, exist_ok=True)
    stem, ext = os.path.splitext(filename)
    path = os.path.join(directory, filename)
    i = 2
    while os.path.exists(path):
        path = os.path.join(directory, "%s_%d%s" % (stem, i, ext))
        i += 1
    return path


# ----------------------------------------------------------------------------
# 读取表格
# ----------------------------------------------------------------------------
def read_table(path: str) -> dict:
    """返回 {工作表名: [[单元格文本, ...], ...]}"""
    ext = os.path.splitext(path)[1].lower()
    if ext == ".csv":
        return {"CSV": _read_csv(path)}
    if ext == ".xls":
        raise InventoryError("暂不支持旧版 .xls 文件。请在 Excel / WPS 里「另存为」.xlsx 后再导入。")
    if ext not in (".xlsx", ".xlsm", ".xltx", ".xltm"):
        raise InventoryError("不支持的文件类型：%s。请选择 .xlsx / .xlsm / .csv 文件。" % (ext or "未知"))
    return _read_xlsx(path)


def _read_xlsx(path: str) -> dict:
    try:
        from openpyxl import load_workbook
    except ImportError:
        raise InventoryError("缺少 openpyxl 组件，无法读取 Excel。请在命令行运行：python -m pip install openpyxl")
    try:
        wb = load_workbook(path, data_only=True)
    except PermissionError:
        raise InventoryError("文件正被其他程序占用（可能已在 Excel 里打开）。请关闭该文件后重试。")
    except Exception as exc:
        raise InventoryError("读取失败：%s" % exc)

    sheets = {}
    try:
        for ws in wb.worksheets:
            max_row = min(ws.max_row or 1, 30000)
            max_col = min(ws.max_column or 1, 80)
            if max_row < 1 or max_col < 1:
                continue
            rows = []
            for row in ws.iter_rows(min_row=1, max_row=max_row, max_col=max_col, values_only=True):
                rows.append([cell_text(v) for v in row])
            # 合并单元格：把左上角内容铺满整个合并区域
            try:
                for mr in ws.merged_cells.ranges:
                    v = ws.cell(row=mr.min_row, column=mr.min_col).value
                    txt = cell_text(v)
                    for r in range(mr.min_row, min(mr.max_row, len(rows)) + 1):
                        for c in range(mr.min_col, min(mr.max_col, max_col) + 1):
                            if r - 1 < len(rows) and c - 1 < len(rows[r - 1]):
                                rows[r - 1][c - 1] = txt
            except Exception:
                pass
            while rows and not any(str(c).strip() for c in rows[-1]):
                rows.pop()
            if rows:
                sheets[ws.title] = rows
    finally:
        try:
            wb.close()
        except Exception:
            pass
    if not sheets:
        raise InventoryError("这个文件里没有读到任何内容（空表）。")
    return sheets


def _read_csv(path: str):
    text = None
    for enc in ("utf-8-sig", "gbk", "utf-8", "gb18030", "latin-1"):
        try:
            with open(path, "r", encoding=enc, newline="") as f:
                text = f.read()
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        raise InventoryError("无法识别 CSV 文件编码。")
    first = text.splitlines()[0] if text.splitlines() else ""
    delim = ","
    if first:
        counts = {",": first.count(","), ";": first.count(";"), "\t": first.count("\t")}
        delim = max(counts, key=counts.get)
    rows = []
    for row in csv.reader(text.splitlines(), delimiter=delim):
        rows.append([cell_text(c) for c in row])
    while rows and not any(str(c).strip() for c in rows[-1]):
        rows.pop()
    if not rows:
        raise InventoryError("CSV 文件是空的。")
    return rows


# ----------------------------------------------------------------------------
# 表头识别与列对应
# ----------------------------------------------------------------------------
def header_score(field: str, text) -> float:
    t = normalize(text)
    if not t:
        return 0.0
    best = 0.0
    for kw, weight in PATTERNS[field]:
        k = normalize(kw)
        if not k:
            continue
        if t == k:
            s = float(weight)
        elif t.startswith(k):
            s = weight * 0.82
        elif k in t:
            s = weight * 0.55
        else:
            continue
        if s > best:
            best = s
    return best


def detect_header(rows, max_scan: int = 30) -> int:
    """返回表头所在行号（0 基）"""
    best_score = 0.0
    best_row = None
    for i, row in enumerate(rows[:max_scan]):
        fields = {}
        total = 0.0
        for cell in row:
            local = 0.0
            local_field = None
            for f in FIELD_ORDER:
                s = header_score(f, cell)
                if s > local:
                    local = s
                    local_field = f
            if local_field:
                fields[local_field] = max(fields.get(local_field, 0.0), local)
                total += local
        if len(fields) >= 2 and ("name" in fields):
            score = len(fields) * 1000 + total - i * 4
            if score > best_score:
                best_score = score
                best_row = i
    if best_row is not None:
        return best_row
    for i, row in enumerate(rows[:max_scan]):
        if sum(1 for c in row if str(c).strip()) >= 3:
            return i
    return 0


def map_columns(rows, header_row: int) -> dict:
    mapping = {f: None for f in FIELD_ORDER}
    if not rows:
        return mapping
    header_row = max(0, min(header_row, len(rows) - 1))
    row = rows[header_row]
    cands = []
    for c, cell in enumerate(row):
        for f in FIELD_ORDER:
            s = header_score(f, cell)
            if s > 0:
                cands.append((s, f, c))
    cands.sort(key=lambda x: (-x[0], FIELD_ORDER.index(x[1]), x[2]))
    used_cols = set()
    for score, field, col in cands:
        if mapping[field] is not None or col in used_cols:
            continue
        mapping[field] = col
        used_cols.add(col)
    return mapping


def mapping_is_usable(mapping) -> bool:
    return bool(mapping) and mapping.get("name") is not None


def supplier_header_score(text) -> float:
    """表头像不像「立创编号 / Supplier Part」列（只认编号列，不认 Supplier 供应商名列）。"""
    t = normalize(text)
    if not t:
        return 0.0
    best = 0.0
    for kw, weight in SUPPLIER_PATTERNS:
        k = normalize(kw)
        if t == k:
            s = float(weight)
        elif k in t and len(t) <= len(k) + 6:
            s = weight * 0.75
        else:
            continue
        if s > best:
            best = s
    return best


def detect_supplier_col(rows, header_row: int):
    if not rows:
        return None
    header_row = max(0, min(int(header_row or 0), len(rows) - 1))
    row = rows[header_row]
    best_s, best_c = 0.0, None
    for c, cell in enumerate(row):
        s = supplier_header_score(cell)
        if s > best_s:
            best_s, best_c = s, c
    return best_c if best_s >= 70 else None


def normalize_lcsc_code(text) -> str:
    """把单元格里的立创编号统一成 C 开头大写（如 C727060）；不是立创编号就返回空串。"""
    m = LCSC_CODE_RE.search(str(text or ""))
    return m.group(0).upper() if m else ""


# ----------------------------------------------------------------------------
# 清单条目
# ----------------------------------------------------------------------------
def parse_qty(text):
    """把数量单元格解析成 (数值, 展示文本)。空 / 无法识别时按 1 个算。"""
    raw = str(text or "").strip()
    if not raw:
        return 1, ""
    s = raw.replace(",", "").replace("，", "")
    m = re.search(r"-?\d+(?:\.\d+)?", s)
    if not m:
        return 1, raw
    try:
        val = float(m.group())
    except ValueError:
        return 1, raw
    if val < 0:
        val = 0.0
    if float(val).is_integer():
        val = int(val)
        return val, str(val)
    val = round(val, 4)
    return val, ("%g" % val)


class Item(object):
    __slots__ = ("key", "name", "value", "mfr", "spec", "footprint", "qty", "qty_text",
                 "checked", "checked_at", "order", "lcsc", "kind")

    def __init__(self, key, name, value, mfr, spec, footprint, qty=1, qty_text=""):
        self.key = key
        self.name = name
        self.value = value
        self.mfr = mfr
        self.spec = spec
        self.footprint = footprint
        self.qty = qty
        self.qty_text = qty_text
        self.checked = False
        self.checked_at = ""
        self.order = 0
        self.lcsc = ""
        self.kind = ""


def display_name(it: Item) -> str:
    """清单里「名称（器件类型）」列显示什么：核验命名过就显示器件类型，否则显示 BOM 原名称。
    库存匹配 / 扣库存仍用 it.name（原始名称），所以命名不会破坏已有库存台账的匹配。"""
    return (getattr(it, "kind", "") or it.name or "").strip()


def build_items(rows, header_row: int, mapping: dict):
    items = []
    occurrence = {}
    start = max(0, header_row) + 1
    sup_col = mapping.get("lcsc") if isinstance(mapping.get("lcsc"), int) else None
    if sup_col is None:
        sup_col = detect_supplier_col(rows, header_row)

    def cell(row, field):
        idx = mapping.get(field)
        if idx is None or idx >= len(row):
            return ""
        return str(row[idx]).strip()

    for r in range(start, len(rows)):
        row = rows[r]
        name = cell(row, "name")
        val = cell(row, "value")
        mfr = cell(row, "mfr")
        spec = cell(row, "spec")
        fp = cell(row, "footprint")
        qty, qty_text = parse_qty(cell(row, "qty"))

        if not (name or val or mfr or spec or fp):
            continue
        low = name.strip().lower()
        if low in SKIP_LABELS or low.startswith("合计") or low.startswith("总计") or low.startswith("小计"):
            continue
        if re.match(r"^备注|^说明$", low):
            continue

        base0 = "\u241f".join([name, val, mfr, spec, fp])
        occurrence[base0] = occurrence.get(base0, 0) + 1
        base = base0 + "\u241e" + str(occurrence[base0])

        it = Item(base, name, val, mfr, spec, fp, qty, qty_text)
        it.order = len(items) + 1
        if sup_col is not None and sup_col < len(row):
            it.lcsc = normalize_lcsc_code(row[sup_col])
        items.append(it)

        if len(items) > 40000:
            raise InventoryError("清单超过 40000 行，请精简物料表后再导入。")
    return items


# ----------------------------------------------------------------------------
# 立创商城核验（OAuth 2.0 + MCP）
# ----------------------------------------------------------------------------
class LcscError(Exception):
    pass


class LcscAuthError(LcscError):
    pass


_LCSC_INITED = set()     # 已经 initialize 过的 access_token


def lcsc_http_post(url, body, headers=None, timeout=25):
    if isinstance(body, str):
        body = body.encode("utf-8")
    h = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) LCSC-Agent/1.1.31",
         "Accept": "application/json, text/plain, */*"}
    if headers:
        h.update(headers)
    req = urllib.request.Request(url, data=body, headers=h, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        try:
            text = exc.read().decode("utf-8", "replace")
        except Exception:
            text = ""
        return exc.code, text
    except Exception as exc:
        reason = getattr(exc, "reason", exc)
        raise LcscError("连不上立创商城（%s）。请检查网络后再试。" % reason)


def lcsc_load_auth(auth_file: str):
    data = load_json(auth_file, None)
    return data if isinstance(data, dict) else None


def lcsc_save_auth(auth, auth_file: str) -> None:
    atomic_write_json(auth_file, auth)


def lcsc_auth_valid(auth) -> bool:
    if not isinstance(auth, dict) or not auth.get("access_token"):
        return False
    try:
        exp = float(auth.get("expires_in") or 7200)
        got = float(auth.get("obtained_at") or 0)
    except Exception:
        return False
    return time.time() < got + exp - 120


def lcsc_refresh(auth, auth_file: str):
    auth = dict(auth or {})
    rt = auth.get("refresh_token") or ""
    if not rt:
        raise LcscAuthError("立创授权已过期，请再点「立创核验」重新授权。")
    fields = {"grant_type": "refresh_token", "refresh_token": rt,
              "client_id": auth.get("client_id") or LCSC_CLIENT_ID, "resource": LCSC_RESOURCE}
    status, text = lcsc_http_post(LCSC_TOKEN_URL, urllib.parse.urlencode(fields).encode("utf-8"),
                                  {"Content-Type": "application/x-www-form-urlencoded",
                                   "Accept": "application/json"})
    data = {}
    try:
        data = json.loads(text or "{}")
    except Exception:
        data = {}
    if status != 200 or not data.get("access_token"):
        raise LcscAuthError("立创授权已过期，请再点「立创核验」重新授权。")
    auth["access_token"] = data["access_token"]
    if data.get("refresh_token"):
        auth["refresh_token"] = data["refresh_token"]
    auth["expires_in"] = to_num(data.get("expires_in"), 7200) or 7200
    auth["scope"] = data.get("scope") or auth.get("scope") or LCSC_SCOPE
    auth["token_type"] = data.get("token_type") or auth.get("token_type") or "Bearer"
    auth["obtained_at"] = time.time()
    lcsc_save_auth(auth, auth_file)
    return auth


def lcsc_ensure_token(auth_file: str, auth=None):
    auth = auth if isinstance(auth, dict) and auth.get("access_token") else lcsc_load_auth(auth_file)
    if not auth or not auth.get("access_token"):
        raise LcscAuthError("还没有授权立创商城，请先完成授权。")
    if not lcsc_auth_valid(auth):
        auth = lcsc_refresh(auth, auth_file)
    return auth


def lcsc_oauth_login(auth_file: str, timeout=300, open_browser=True):
    """弹出浏览器完成立创 OAuth 2.0（PKCE）授权：本机起 127.0.0.1:39477 接收回调，阻塞直到完成。"""
    client_id = LCSC_CLIENT_ID
    old = lcsc_load_auth(auth_file)
    if old and isinstance(old.get("client_id"), str) and old.get("client_id").startswith("cli_"):
        client_id = old["client_id"]
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")
    state = secrets.token_urlsafe(16)
    box = {"event": threading.Event(), "code": "", "state": "", "error": "", "error_description": ""}

    class _Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass

        def do_GET(self):
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path != "/oauth/callback":
                self.send_response(404)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.end_headers()
                self.wfile.write("Not Found".encode("utf-8"))
                return
            q = urllib.parse.parse_qs(parsed.query)
            box["code"] = (q.get("code") or [""])[0]
            box["state"] = (q.get("state") or [""])[0]
            box["error"] = (q.get("error") or [""])[0]
            box["error_description"] = (q.get("error_description") or [""])[0]
            box["event"].set()
            ok = bool(box["code"]) and not box["error"]
            title = "立创商城授权完成" if ok else "立创商城授权未完成"
            body = ("授权成功，可以关闭这个页面，回到「PCB Copilot · 库存」了。" if ok
                    else "授权失败：" + (box["error_description"] or box["error"] or "未知原因"))
            html = ("<!doctype html><html lang='zh-CN'><head><meta charset='utf-8'><title>%s</title>"
                    "</head><body style='font-family:Microsoft YaHei,sans-serif;padding:48px;color:#1f3c33'>"
                    "<h2>%s</h2><p style='color:#4a5a63'>%s</p></body></html>") % (title, title, body)
            raw = html.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    try:
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 39477), _Handler)
    except OSError as exc:
        raise LcscError("本机端口 39477 被占用，没法接收授权回调（%s）。请先关掉占用这个端口的程序再试。" % exc)
    server.daemon_threads = True
    th = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
    th.start()
    try:
        params = {"response_type": "code", "client_id": client_id, "redirect_uri": LCSC_REDIRECT_URI,
                  "scope": LCSC_SCOPE, "state": state, "code_challenge": challenge,
                  "code_challenge_method": "S256", "resource": LCSC_RESOURCE}
        url = LCSC_AUTHORIZE_URL + "?" + urllib.parse.urlencode(params)
        if open_browser:
            try:
                webbrowser.open(url)
            except Exception:
                pass
        deadline = time.time() + max(30, int(timeout))
        got = False
        while time.time() < deadline:
            if box["event"].wait(0.25):
                got = True
                break
        if not got:
            raise LcscError("等了 %d 秒还没完成授权。请再点一次「立创核验」，在打开的浏览器页面里登录并点「同意授权」。"
                            % int(timeout))
    finally:
        try:
            server.shutdown()
        except Exception:
            pass
        try:
            server.server_close()
        except Exception:
            pass
    if box["error"]:
        raise LcscAuthError("立创授权没有通过：%s" % (box["error_description"] or box["error"]))
    if not box["code"]:
        raise LcscAuthError("没有收到授权码，请重新点「立创核验」授权。")
    if box["state"] != state:
        raise LcscAuthError("授权校验没通过（state 不一致），请再试一次。")
    fields = {"grant_type": "authorization_code", "code": box["code"], "redirect_uri": LCSC_REDIRECT_URI,
              "client_id": client_id, "code_verifier": verifier, "resource": LCSC_RESOURCE}
    status, text = lcsc_http_post(LCSC_TOKEN_URL, urllib.parse.urlencode(fields).encode("utf-8"),
                                  {"Content-Type": "application/x-www-form-urlencoded",
                                   "Accept": "application/json"})
    data = {}
    try:
        data = json.loads(text or "{}")
    except Exception:
        data = {}
    if status != 200 or not data.get("access_token"):
        detail = data.get("error_description") or data.get("error") or ("HTTP %s" % status)
        raise LcscError("换取立创授权失败：%s。请再点一次「立创核验」重试。" % detail)
    auth = {"client_id": client_id, "redirect_uri": LCSC_REDIRECT_URI,
            "access_token": data["access_token"], "refresh_token": data.get("refresh_token") or "",
            "token_type": data.get("token_type") or "Bearer",
            "scope": data.get("scope") or LCSC_SCOPE,
            "expires_in": to_num(data.get("expires_in"), 7200) or 7200,
            "obtained_at": time.time()}
    lcsc_save_auth(auth, auth_file)
    return auth


def _lcsc_parse_mcp_body(text):
    s = (text or "").strip()
    if not s:
        return {}
    if s.startswith("event:") or s.startswith("data:") or "\ndata:" in s:
        last = None
        for line in s.splitlines():
            line = line.strip()
            if line.startswith("data:"):
                payload = line[5:].strip()
                if payload and payload != "[DONE]":
                    try:
                        last = json.loads(payload)
                    except Exception:
                        continue
        if last is not None:
            return last
    try:
        return json.loads(s)
    except Exception:
        raise LcscError("立创商城返回的内容看不懂：%s" % s[:120])


def _lcsc_mcp_post(token, payload):
    headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
               "Authorization": "Bearer " + token, "MCP-Protocol-Version": LCSC_PROTOCOL_VERSION}
    status, text = lcsc_http_post(LCSC_MCP_URL, json.dumps(payload).encode("utf-8"), headers)
    if status == 401:
        raise LcscAuthError("立创授权失效")
    if status == 429:
        raise LcscError("立创商城接口调用太频繁（HTTP 429），请稍等一会儿再点「立创核验」。")
    if status >= 400:
        raise LcscError("立创商城接口返回 HTTP %s：%s" % (status, (text or "")[:160]))
    return _lcsc_parse_mcp_body(text)


def _lcsc_ensure_initialized(token):
    if token in _LCSC_INITED:
        return
    payload = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
               "params": {"protocolVersion": LCSC_PROTOCOL_VERSION, "capabilities": {},
                          "clientInfo": {"name": "pcb-copilot-inventory", "version": "0.3"},
                          "skill_version": LCSC_SKILL_VERSION}}
    _lcsc_mcp_post(token, payload)
    try:
        _lcsc_mcp_post(token, {"jsonrpc": "2.0", "method": "notifications/initialized"})
    except LcscError:
        pass
    _LCSC_INITED.add(token)


def lcsc_mcp_tool(tool_name, arguments, auth_file: str, auth=None, _retry=True):
    auth = lcsc_ensure_token(auth_file, auth)
    token = auth["access_token"]
    try:
        _lcsc_ensure_initialized(token)
        resp = _lcsc_mcp_post(token, {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                                      "params": {"name": tool_name, "arguments": arguments or {}}})
    except LcscAuthError:
        if not _retry:
            raise
        _LCSC_INITED.discard(token)
        fresh = lcsc_refresh(auth, auth_file)
        return lcsc_mcp_tool(tool_name, arguments, auth_file, fresh, _retry=False)
    if isinstance(resp, dict) and resp.get("error"):
        err = resp.get("error") or {}
        raise LcscError("立创接口报错：%s" % (err.get("message") if isinstance(err, dict) else err))
    result = (resp or {}).get("result") or {}
    texts = []
    for c in (result.get("content") or []):
        if isinstance(c, dict) and c.get("type") == "text":
            texts.append(c.get("text") or "")
    text = "\n".join(texts).strip()
    if result.get("isError"):
        raise LcscError("立创接口报错：%s" % (text[:200] or tool_name))
    if not text:
        return {}
    for part in texts:
        part = (part or "").strip()
        if not part:
            continue
        try:
            out = json.loads(part)
        except Exception:
            continue
        if isinstance(out, dict) and ("result" in out or "code" in out or "raw" in out):
            return out
    try:
        dec = json.JSONDecoder()
        out, _end = dec.raw_decode(text)
        if isinstance(out, dict):
            return out
    except Exception:
        pass
    return {"raw": text[:2000]}


def lcsc_api(tool_name, arguments, auth_file: str, auth=None):
    out = lcsc_mcp_tool(tool_name, arguments, auth_file, auth)
    code = to_num(out.get("code"), 0)
    if code and code != 200:
        raise LcscError("立创接口返回：%s" % (out.get("msg") or ("code %s" % out.get("code"))))
    res = out.get("result")
    return res if isinstance(res, (dict, list)) else {}


def lcsc_match_key(text) -> str:
    return re.sub(r"[\s\-_/]+", "", str(text or "")).upper()


def lcsc_model_same(spec, model) -> bool:
    a, b = lcsc_match_key(spec), lcsc_match_key(model)
    return bool(a and b and a == b)


def lcsc_moq(pr, item=None) -> int:
    pr = pr or {}
    vals = [to_num(pr.get("minBuyNumber"), 0), to_num(pr.get("theRatio"), 0),
            to_num(pr.get("minOrderQuantity"), 0)]
    if isinstance(item, dict):
        vals.append(to_num(item.get("minOrderQuantity"), 0))
    m = int(max(vals + [1]) or 1)
    return max(1, m)


def lcsc_result_from_item(item, status, source) -> dict:
    pr = (item or {}).get("productRecord") or {}
    return {
        "status": status, "code": str(pr.get("productCode") or "").strip().upper(),
        "model": str(pr.get("productModel") or "").strip(),
        "type": str(pr.get("productType") or "").strip(),
        "brand": str(pr.get("productGradePlateName") or "").strip(),
        "package": str(pr.get("encapsulationModel") or "").strip(),
        "moq": lcsc_moq(pr, item), "stock": str((item or {}).get("stockStatus") or "").strip(),
        "brief": str(pr.get("productName") or "").strip(),
        "price": to_num(pr.get("lowestPrice") or (item or {}).get("lowestPrice") or 0, 0),
        "url": str((item or {}).get("productUrl") or pr.get("productUrl") or "").strip(),
        "source": source, "note": "", "verified_at": now_str(),
    }


def lcsc_missing(code, note) -> dict:
    return {"status": "notfound", "code": str(code or "").upper(), "model": "", "type": "",
            "brand": "", "package": "", "moq": 0, "stock": "", "brief": "", "price": 0,
            "url": "", "source": "立创编号", "note": note, "verified_at": now_str()}


def lcsc_guess_kind_local(it) -> str:
    text = " ".join([str(getattr(it, "name", "") or ""), str(getattr(it, "spec", "") or ""),
                     str(getattr(it, "footprint", "") or "")])
    for kw, kind in (("螺钉", "螺丝"), ("螺丝", "螺丝"), ("螺母", "螺母"), ("铜柱", "铜柱"),
                     ("螺柱", "铜柱"), ("垫片", "垫片"), ("排母", "排母"), ("排针", "排针")):
        if kw in text:
            return kind
    return ""


def lcsc_local_result(kind, note) -> dict:
    return {"status": "local" if kind else "notfound", "code": "", "model": "",
            "type": kind or "", "brand": "", "package": "", "moq": 0, "stock": "",
            "brief": "", "price": 0, "url": "", "source": "本地命名" if kind else "",
            "note": note, "verified_at": now_str()}


def lcsc_verify_items(items, auth_file: str, progress=None) -> dict:
    """对清单逐项到立创商城核验（不修改 items，只返回 {item.key: 结果}）。"""
    def say(msg):
        if progress:
            try:
                progress(msg)
            except Exception:
                pass

    results = {}
    code_groups = {}
    for it in items:
        c = normalize_lcsc_code(getattr(it, "lcsc", ""))
        if c:
            code_groups.setdefault(c, []).append(it)

    # 1) 有立创编号的：批量查详情（单次最多 10 个）
    codes = list(code_groups.keys())
    total = len(codes)
    for start in range(0, total, 10):
        batch = codes[start:start + 10]
        say("正在向立创商城核验立创编号 %d / %d…" % (min(start + 10, total), total))
        data = lcsc_api("get_component_details_list", {"product_codes": batch}, auth_file)
        got = {}
        for entry in (data.get("items") or []):
            pr = (entry or {}).get("productRecord") or {}
            c = str(pr.get("productCode") or "").strip().upper()
            if c:
                got[c] = entry
        for c in batch:
            entry = got.get(c)
            for it in code_groups[c]:
                if entry is None:
                    results[it.key] = lcsc_missing(c, "立创商城查不到这个编号")
                    continue
                pr = entry.get("productRecord") or {}
                if not str(it.spec or "").strip() or lcsc_model_same(it.spec, pr.get("productModel")):
                    st = "ok"
                else:
                    st = "mismatch"
                r = lcsc_result_from_item(entry, st, "立创编号")
                r["query"] = c
                results[it.key] = r

    # 2) 没有立创编号的：有型号就按型号搜（必须 productModel 完全一致），否则本地规则命名
    searched = 0
    for it in items:
        if it.key in results:
            continue
        spec = str(it.spec or "").strip()
        kind_local = lcsc_guess_kind_local(it)
        entry = None
        search_err = ""
        if spec and len(spec) >= 2 and searched < LCSC_SEARCH_LIMIT:
            searched += 1
            say("没有立创编号，按型号搜索：%s…" % spec[:28])
            try:
                data = lcsc_api("search_components", {"keyword": spec[:52], "original_query": spec[:52],
                                                      "page_no": 1, "page_size": 10, "search_scope": "all"},
                                auth_file)
                rows = (data.get("searchResult") or {}).get("productRecordList") or []
            except LcscAuthError:
                raise
            except LcscError as exc:
                rows, search_err = [], str(exc)
            for row in rows:
                vo = (row or {}).get("productVO") or {}
                if lcsc_model_same(spec, vo.get("productModel")):
                    entry = {"productRecord": vo, "stockStatus": vo.get("stockStatus"),
                             "productUrl": vo.get("productUrl") or "",
                             "minOrderQuantity": vo.get("minOrderQuantity"), "isMro": row.get("isMro")}
                    break
        if entry is not None:
            r = lcsc_result_from_item(entry, "ok", "立创搜索")
            r["query"] = spec
            results[it.key] = r
        else:
            if not spec:
                note = "没有立创编号，也没有型号可搜"
            elif search_err:
                note = "按型号搜索失败：%s" % search_err
            elif searched > LCSC_SEARCH_LIMIT:
                note = "没有立创编号，超过 %d 项未搜索" % LCSC_SEARCH_LIMIT
            else:
                note = "没有立创编号，按型号 %s 在立创没搜到完全一致的" % spec
            results[it.key] = lcsc_local_result(kind_local, note)
    return results


def apply_lcsc_kinds(items, results) -> dict:
    """把核验结果里的「器件类型」写进 item.kind（只改显示名称，不改库存键用的 it.name）。"""
    stats = {"ok": 0, "mismatch": 0, "local": 0, "notfound": 0, "named": 0}
    for it in items:
        r = (results or {}).get(it.key)
        if not isinstance(r, dict):
            continue
        st = r.get("status") or ""
        if st in stats:
            stats[st] += 1
        if st in ("ok", "mismatch", "local") and r.get("type"):
            it.kind = str(r["type"]).strip()
            stats["named"] += 1
    return stats


# ----------------------------------------------------------------------------
# 库存台账（硬件计量存储）
# ----------------------------------------------------------------------------
LEDGER_HISTORY_MAX = 400


def to_num(v, default=0):
    try:
        f = float(v)
    except Exception:
        return default
    if f != f or f in (float("inf"), float("-inf")):
        return default
    if float(f).is_integer():
        return int(f)
    return round(f, 4)


def fmt_qty(v) -> str:
    v = to_num(v)
    if isinstance(v, int):
        return str(v)
    return ("%g" % v)


def short_item_label(rec) -> str:
    parts = [str(rec.get("name") or "").strip()]
    for f in ("value", "spec", "footprint"):
        v = str(rec.get(f) or "").strip()
        if v:
            parts.append(v)
    return " ".join(p for p in parts if p) or "（未命名）"


def stock_status(stock) -> str:
    stock = to_num(stock)
    if stock < 0:
        return "欠料 %s" % fmt_qty(-stock)
    if stock == 0:
        return "零库存"
    return "充足"


def inv_key(name, value, mfr, spec, footprint) -> str:
    """库存匹配键：名称 + 数值 + 厂家 + 规格型号 + 封装。必须完全一致才算同一个元器件。"""
    return "|".join([normalize(name), normalize(value), normalize(mfr),
                     normalize(spec), normalize(footprint)])


def item_inv_key(it) -> str:
    return inv_key(it.name, it.value, it.mfr, it.spec, it.footprint)


def usage_status(exists, before, need) -> str:
    if not exists:
        return "库存没有"
    if before <= 0:
        return "库存为0"
    if before < need:
        return "库存不足"
    return "有库存"


def guess_device_kind(name="", value="", mfr="", spec="", footprint="") -> str:
    """按原名称 / 数值 / 型号 / 封装推断「器件类型」，仅用于台账名称列展示。
    不会改动 name 本身，库存匹配仍按原名称 + 数值 + 厂家 + 规格 + 封装。"""
    n = str(name or "").strip()
    v = str(value or "").strip()
    sp = str(spec or "").strip()
    fp = str(footprint or "").strip()
    nb, vb, sb, fb = n.lower(), v.lower(), sp.lower(), fp.lower()
    text = " ".join((nb, vb, sb))
    fp0 = re.split(r"[_\-\s]", fb)[0] if fb else ""

    # 0) 五金 / 结构件
    if any(w in n for w in ("螺丝", "螺钉")):
        return "螺丝"
    if "螺母" in n:
        return "螺母"
    if any(w in n for w in ("铜柱", "螺柱")):
        return "铜柱"
    if "垫片" in n:
        return "垫片"
    # 1) 排针 / 排母
    if "排母" in n:
        return "排母"
    if ("排针" in n or "排座" in n or fp0 in ("hdr", "pin", "pinheader")
            or re.match(r"^(pz254|pz2\.54|ph2\.54|xh2\.54|zh2\.54|hdr)", sb)):
        return "排针"
    # 2) Type-C / USB / 接线端子 / 其他连接器
    if "type-c" in text or "type c" in text or fp0.startswith("type-c"):
        return "Type-C连接器"
    if "usb" in text or fp0.startswith("usb") or "microusb" in text:
        return "USB连接器"
    if ("端子" in n or re.match(r"^(wj|kf|ht|dg)\d", nb) or "terminal" in sb):
        return "接线端子"
    if (any(w in n for w in ("连接器", "接插件", "插座", "针座", "接口"))
            or fp0.startswith(("conn", "micro"))):
        return "连接器"
    # 3) 电感 / 磁珠（先于电阻电容，按 IND 封装或 uH/nH 数值识别）
    if ("电感" in n or fp0 in ("ind", "inductor") or fp0.startswith("ind-")
            or re.search(r"\d+(?:\.\d+)?\s*[nµu]h(?![a-z])", text)):
        return "功率电感"
    if "磁珠" in n or "bead" in sb:
        return "磁珠"
    # 4) 电容
    if any(w in n for w in ("电解", "钽")) or "elec" in fb:
        return "铝电解电容" if "电解" in n else "钽电容"
    if ("电容" in n or re.match(r"^c\d{3,4}$", fp0)
            or re.search(r"\d+(?:\.\d+)?\s*[pnuµ]f(?![a-z])", text)):
        return "贴片电容(MLCC)" if re.match(r"^c\d{3,4}$", fp0) else "电容"
    # 5) 电阻
    if ("电阻" in n or re.match(r"^r\d{3,4}$", fp0)
            or re.search(r"\d+(?:\.\d+)?\s*[kmr]?\s*(?:ω|ohm|欧)", text)
            or re.match(r"^\d{4}w\d", sb)):
        return "贴片电阻"
    # 6) 二极管
    is_diode = (fp0 in ("sod", "sma", "smb", "smc", "melf", "do")
                or any(w in text for w in ("二极管", "稳压管", "tvs"))
                or bool(re.search(r"(?:^|\s)(?:1n\d|ss\d|sk\d|sb\d|bat\d|mbr\d|sm[abs]j|smcj|us1|es1|rs1|m7|sm400)", text)))
    if is_diode:
        if any(w in text for w in ("tvs", "smbj", "smcj")):
            return "TVS二极管"
        if re.search(r"(?:^|\s)(?:ss\d|sk\d|sb\d|mbr\d)", text):
            return "肖特基二极管"
        if re.search(r"(?:^|\s)(?:1n\d|bat\d)", text):
            return "开关二极管"
        if "稳压" in n:
            return "稳压二极管"
        return "二极管"
    # 7) MOS 管 / 三极管
    if ("mos" in text or any(w in n for w in ("场效应", "mos管"))
            or re.search(r"(?:^|\s)(?:ao\d{4}|si\d{4}|irf|irl|bss\d|mmbt)", text)):
        return "MOS管"
    if ("三极管" in n or "晶体管" in n
            or re.search(r"(?:^|\s)(?:2n\d{3,4}|bc8\d|ss?8050|ss?8550|tip\d)", text)):
        return "三极管"
    # 8) LED / 晶振 / 按键开关 / 保险丝 / 蜂鸣器 / 继电器
    if "led" in nb or "led" in sb or fp0.startswith("led"):
        return "LED"
    if (any(w in n for w in ("晶振", "谐振", "晶体"))
            or fp0.startswith(("xtal", "crystal", "hc-49", "osc"))
            or re.match(r"^\d+(?:\.\d+)?\s*[mk]?hz$", vb)):
        return "晶振"
    if (any(w in n for w in ("按键", "轻触", "开关", "拨动", "拨码"))
            or fp0 in ("sw", "key", "tact", "button")):
        return "按键开关"
    if any(w in n for w in ("保险丝", "自恢复")) or fp0 == "fuse":
        return "保险丝"
    if "蜂鸣器" in n:
        return "蜂鸣器"
    if "继电器" in n:
        return "继电器"
    # 9) 芯片 / 电源
    if any(w in text for w in ("mp4560", "mp45", "lm2596", "tps54", "dc-dc", "buck", "降压")):
        return "DC-DC电源芯片"
    if any(w in text for w in ("ldo", "ams1117", "lm78", "ht78")):
        return "线性稳压器(LDO)"
    if any(w in n for w in ("芯片", "稳压", "运放", "比较器", "驱动", "存储")) or fp0.startswith(
            ("soic", "sop", "ssop", "msop", "tssop", "qfp", "lqfp", "tqfp", "qfn", "dfn",
             "dip", "sot-223", "sot-89", "to-252", "to-263", "to-220")):
        return "芯片"
    if any(w in n for w in ("单片机", "模块", "mcu")) or "stm32" in sb or "esp32" in sb:
        return "模块"
    return n or "其他器件"


def ledger_kind(rec) -> str:
    """库存台账记录显示用的器件类型：优先用已保存的 kind，否则按记录字段本地推断。"""
    rec = rec or {}
    return (str(rec.get("kind") or "").strip()
            or guess_device_kind(rec.get("name", ""), rec.get("value", ""), rec.get("mfr", ""),
                                 rec.get("spec", ""), rec.get("footprint", "")))


def guess_purchase_rule(name, value="", footprint="", spec=""):
    """按嘉立创商城常见商品页的最小起订量给默认值，返回 (起订量, 递增量, 依据)。"""
    n = str(name or "").strip()
    v = str(value or "").strip()
    fp = str(footprint or "").strip()
    sp = str(spec or "").strip()
    low = n.lower()
    v_low = v.lower()
    fp_low = fp.lower()
    sp_low = sp.lower()
    fp0 = re.split(r"[_\-\s]", fp_low)[0] if fp_low else ""
    text = low + " " + v_low
    # 0) 螺丝 / 五金结构件
    if any(w in n for w in ("螺丝", "螺钉", "螺帽", "螺母", "垫片", "铜柱", "铜螺柱", "轴承", "支架", "弹片")):
        return 10, 10, "螺丝 / 螺母 / 垫片等五金件：常见 10 个起"
    # 1) 电解 / 钽电容
    if any(w in n for w in ("电解", "钽")) or "elec" in fp_low:
        return 5, 5, "电解 / 钽电容：常见 5 个起"
    # 2) LED
    if "led" in low or "led" in sp_low or fp0.startswith("led"):
        return 10, 10, "LED：常见 10 个起"
    # 3) 二极管
    if (any(w in n for w in ("二极管", "稳压管", "tvs")) or "tvs" in sp_low
            or fp0 in ("sod", "sma", "smb", "smc", "melf", "do")
            or re.match(r"^(1n\d|ss\d|sk\d|sb\d|b\d{3,4}|bat\d|mbr\d|sm[abs]j|smcj|us1|es1|rs1|m7$|sm400)", sp_low)
            or re.match(r"^(1n\d|ss\d|sk\d|sb\d|b\d{3,4}|bat\d|mbr\d|m7$)", v_low)):
        return 10, 10, "二极管：常见 10 个起"
    # 4) 排针 / 排母
    if (any(w in n for w in ("排针", "排母", "排座")) or fp0 in ("hdr", "pin", "pinheader")
            or re.match(r"^(pz254|pz2\.54|ph2\.54|xh2\.54|zh2\.54|hdr)", sp_low)):
        return 10, 10, "排针 / 排母：常见 10 个起（个别 5 / 20 / 50 个）"
    # 5) 连接器 / 接插件
    if (any(w in low for w in ("usb", "type-c", "type c")) or fp_low.startswith(("conn", "type-c", "usb", "micro"))
            or any(w in n for w in ("连接器", "接插件", "端子", "插座", "针座", "接口"))):
        return 1, 1, "连接器 / 接插件：常见 1 个起"
    # 6) 晶振
    if (any(w in n for w in ("晶振", "谐振", "晶体")) or fp_low.startswith(("xtal", "crystal", "hc-49", "osc"))
            or re.match(r"^\d+(?:\.\d+)?\s*[mk]?hz$", v_low)):
        return 1, 1, "晶振：常见 1 个起"
    if any(w in n for w in ("蜂鸣器", "继电器")):
        return 1, 1, "蜂鸣器 / 继电器：常见 1 个起"
    # 7) 电感
    if (any(w in n for w in ("电感", "磁环", "共模")) or fp0 in ("ind", "inductor") or fp_low.startswith("ind-")
            or re.search(r"\d+(?:\.\d+)?\s*[nµu]h(?![a-z])", text)):
        return 1, 1, "功率电感：常见 1 个起"
    # 8) 电阻 / 磁珠
    if (any(w in n for w in ("电阻", "磁珠")) or re.match(r"^r\d{3,4}$", fp0)
            or re.search(r"\d+(?:\.\d+)?\s*[kmr]?\s*(?:ω|ohm|欧)", text)
            or re.match(r"^\d{4}w\d", sp_low)):
        return 100, 100, "贴片阻容：常见 100 个起（整盘 3000~10000 个）"
    # 9) 电容
    if (("电容" in n and "排" not in n) or re.match(r"^c\d{3,4}$", fp0)
            or re.search(r"\d+(?:\.\d+)?\s*[pnuµ]f(?![a-z])", text)):
        return 100, 100, "贴片阻容：常见 100 个起（整盘 3000~10000 个）"
    # 10) 开关 / 按键 / 保险丝
    if (any(w in low for w in ("保险丝", "自恢复", "开关", "按键", "轻触", "拨动", "fuse", "switch"))
            or fp0 in ("sw", "key", "tact", "button", "fuse")):
        return 10, 10, "开关 / 按键 / 保险丝：常见 10 个起"
    # 11) 芯片 / 模块
    if (any(w in low for w in ("mcu", "ic", "ldo", "adc", "dac", "flash", "opamp", "regulator", "driver", "sensor"))
            or any(w in n for w in ("芯片", "稳压", "运放", "比较器", "驱动", "存储", "模块", "单片机"))
            or fp_low.startswith(("soic", "sop", "ssop", "msop", "tssop", "qfp", "lqfp", "tqfp", "qfn", "dfn",
                                  "dip-", "sot-223", "sot-89", "to-252", "to-263", "to-220"))):
        return 1, 1, "芯片 / 模块：常见 1 个起"
    # 12) 三极管 / MOS 管
    if ("mos" in low or "mos" in sp_low or any(w in n for w in ("三极管", "晶体管", "场效应"))
            or fp_low.startswith(("sot-23", "sot-323", "sot-523", "sot-723", "to-92", "to-126"))
            or re.match(r"^(ao\d{4}|si\d{4}|2n\d{3,4}|irf|irl|bss\d|mmbt|bc8\d|ss?8050|ss?8550|tip\d)", sp_low)):
        return 10, 10, "三极管 / MOS 管：常见 10 个起"
    return 1, 1, "未识别类别：默认 1 个起（可手动改）"


def suggest_buy(need, stock, moq, step, use_stock=True) -> int:
    """按起订量 / 递增量算建议采购量：买 0 个，或者 起订量 + k × 递增量（k ≥ 0）。"""
    need = to_num(need)
    stock = to_num(stock) if use_stock else 0
    avail = stock if stock > 0 else 0
    short = need - avail
    if short <= 0:
        return 0
    short = int(math.ceil(short - 1e-9))
    moq = max(1, int(to_num(moq, 1) or 1))
    step = max(1, int(to_num(step, moq) or moq))
    if short <= moq:
        return moq
    k = int(math.ceil((short - moq) / float(step)))
    return moq + k * step


def new_ledger_record(key, name, value, mfr, spec, footprint, kind="") -> dict:
    moq, step, why = guess_purchase_rule(name, value, footprint, spec)
    kind = str(kind or "").strip() or guess_device_kind(name, value, mfr, spec, footprint)
    return {
        "key": key, "name": str(name or "").strip(), "kind": kind,
        "value": str(value or "").strip(),
        "mfr": str(mfr or "").strip(), "spec": str(spec or "").strip(),
        "footprint": str(footprint or "").strip(),
        "stock": 0, "moq": moq, "step": step, "moq_custom": False, "rule_note": why,
        "bought": 0, "used": 0, "created": now_str(), "last": "",
    }


def load_ledger(path: str) -> dict:
    data = load_json(path, None)
    if not isinstance(data, dict):
        data = {}
    items = []
    seen = set()
    raw_items = data.get("items")
    if isinstance(raw_items, list):
        for rec in raw_items:
            if not isinstance(rec, dict):
                continue
            name = str(rec.get("name", "")).strip()
            if not name:
                continue
            key = inv_key(name, rec.get("value", ""), rec.get("mfr", ""),
                          rec.get("spec", ""), rec.get("footprint", ""))
            if key in seen:
                continue
            seen.add(key)
            base = new_ledger_record(key, name, rec.get("value", ""), rec.get("mfr", ""),
                                     rec.get("spec", ""), rec.get("footprint", ""),
                                     kind=rec.get("kind", ""))
            base["kind"] = str(rec.get("kind") or "").strip() or ledger_kind(base)
            base["stock"] = to_num(rec.get("stock", 0))
            base["bought"] = to_num(rec.get("bought", 0))
            base["used"] = to_num(rec.get("used", 0))
            if rec.get("moq_custom"):
                if rec.get("moq") is not None:
                    base["moq"] = max(1, int(to_num(rec.get("moq"), 1) or 1))
                if rec.get("step") is not None:
                    base["step"] = max(1, int(to_num(rec.get("step"), base["moq"]) or base["moq"]))
                base["moq_custom"] = True
            base["created"] = str(rec.get("created") or base["created"])
            base["last"] = str(rec.get("last") or "")
            items.append(base)
    history = data.get("history")
    if not isinstance(history, list):
        history = []
    return {"version": 1, "updated": str(data.get("updated") or ""), "items": items,
            "history": history[-LEDGER_HISTORY_MAX:]}


def save_ledger(ledger: dict, path: str) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    ledger["updated"] = now_str()
    ledger["history"] = (ledger.get("history") or [])[-LEDGER_HISTORY_MAX:]
    for h in ledger["history"]:
        if isinstance(h, dict) and isinstance(h.get("lines"), list) and len(h["lines"]) > 200:
            h["lines"] = h["lines"][:200]
    atomic_write_json(path, ledger)


def ledger_index(ledger) -> dict:
    return {rec["key"]: rec for rec in ledger.get("items", [])}


def aggregate_usage(items, sets=1):
    """把清单按库存键合并：名称、数值、厂家、规格、封装完全一致的多行，每套用量相加。"""
    sets = to_num(sets, 1)
    if sets < 0:
        sets = 0
    order = []
    agg = {}
    for it in items:
        k = item_inv_key(it)
        rec = agg.get(k)
        kind = str(getattr(it, "kind", "") or "").strip()
        if rec is None:
            rec = {"key": k, "name": it.name, "value": it.value, "mfr": it.mfr,
                   "spec": it.spec, "footprint": it.footprint, "kind": kind,
                   "per_set": 0, "rows": 0}
            agg[k] = rec
            order.append(k)
        elif kind and not rec.get("kind"):
            rec["kind"] = kind
        rec["per_set"] = to_num(rec["per_set"] + to_num(it.qty, 1))
        rec["rows"] += 1
    out = []
    for k in order:
        rec = agg[k]
        rec["need"] = to_num(rec["per_set"] * sets)
        out.append(rec)
    return out


def plan_usage(ledger, items, sets, auto_buy=True, use_stock=True):
    """只看不写：算这次登记会扣多少、补多少。"""
    idx = ledger_index(ledger)
    out = []
    for g in aggregate_usage(items, sets):
        rec = idx.get(g["key"])
        if rec is None:
            moq, step, why = guess_purchase_rule(g["name"], g["value"], g["footprint"], g["spec"])
        else:
            moq, step, why = rec.get("moq", 1), rec.get("step", 1), rec.get("rule_note", "")
        before = to_num(rec.get("stock", 0)) if rec else 0
        need = to_num(g["need"])
        status = usage_status(rec is not None, before, need)
        bought = suggest_buy(need, before, moq, step, use_stock) if auto_buy else 0
        after = to_num(before - need + bought)
        out.append({"key": g["key"], "name": g["name"], "value": g["value"], "mfr": g["mfr"],
                    "spec": g["spec"], "footprint": g["footprint"], "per_set": g["per_set"],
                    "need": need, "before": before, "moq": moq, "step": step,
                    "bought": bought, "after": after, "status": status,
                    "is_new": rec is None, "why": why})
    return out


def apply_usage(ledger, items, sets, bom_name="", auto_buy=True, use_stock=True):
    """登记一次 BOM 用料：把物料记进台账并从库存扣掉用量；auto_buy=True 时按起订规则补货入库。"""
    sets = to_num(sets, 1)
    idx = ledger_index(ledger)
    now = now_str()
    lines = []
    for g in aggregate_usage(items, sets):
        rec = idx.get(g["key"])
        exists = rec is not None
        if rec is None:
            rec = new_ledger_record(g["key"], g["name"], g["value"], g["mfr"], g["spec"],
                                    g["footprint"], kind=g.get("kind", ""))
            ledger["items"].append(rec)
            idx[g["key"]] = rec
        elif g.get("kind") and rec.get("kind") != g["kind"]:
            rec["kind"] = g["kind"]
        elif not rec.get("mfr") and g.get("mfr"):
            rec["mfr"] = g["mfr"]
        before = to_num(rec.get("stock", 0))
        used = to_num(g["need"])
        status = usage_status(exists, before, used)
        bought = suggest_buy(used, before, rec.get("moq", 1), rec.get("step", 1), use_stock) if auto_buy else 0
        after = to_num(before - used + bought)
        rec["stock"] = after
        rec["used"] = to_num(rec.get("used", 0) + used)
        if bought:
            rec["bought"] = to_num(rec.get("bought", 0) + bought)
        bits = []
        if used:
            bits.append("用 -%s" % fmt_qty(used))
        if bought:
            bits.append("补货 +%s" % fmt_qty(bought))
        rec["last"] = "%s %s" % (now[5:], "，".join(bits) if bits else "登记")
        lines.append({"key": g["key"], "name": rec["name"], "value": rec["value"],
                      "mfr": rec.get("mfr", ""), "spec": rec["spec"], "footprint": rec["footprint"],
                      "per_set": g["per_set"], "need": used, "before": before,
                      "bought": bought, "after": after, "moq": rec["moq"], "step": rec["step"],
                      "status": status})
    if lines:
        n_buy = sum(1 for l in lines if l["bought"])
        n_miss = sum(1 for l in lines if l["status"] in ("库存没有", "库存为0"))
        note = "扣减 %d 项用料" % len(lines)
        if n_miss:
            note += "（其中 %d 项库存没有 / 为 0）" % n_miss
        if auto_buy:
            note += "，缺的按起订量入库 %d 项共 %s 个" % (n_buy, fmt_qty(sum(to_num(l["bought"]) for l in lines)))
        else:
            note += "，未补货"
        ledger.setdefault("history", []).append({
            "time": now, "type": "核对登记", "sets": sets, "bom": bom_name,
            "auto_buy": bool(auto_buy), "note": note,
            "lines": [{"name": l["name"], "value": l["value"], "spec": l["spec"],
                       "footprint": l["footprint"], "used": l["need"], "bought": l["bought"],
                       "before": l["before"], "after": l["after"]} for l in lines],
        })
    return lines


def plan_purchase(ledger, items, sets, use_stock=True):
    """只看不写：按当前 BOM 的 N 套算每项共需、库存、起订量 / 递增量、建议采购量。"""
    idx = ledger_index(ledger)
    out = []
    for g in aggregate_usage(items, sets):
        rec = idx.get(g["key"])
        if rec is None:
            moq, step, why = guess_purchase_rule(g["name"], g["value"], g["footprint"], g["spec"])
        else:
            moq, step, why = rec.get("moq", 1), rec.get("step", 1), rec.get("rule_note", "")
        before = to_num(rec.get("stock", 0)) if rec else 0
        need = to_num(g["need"])
        buy = suggest_buy(need, before, moq, step, use_stock)
        avail = before if (use_stock and before > 0) else 0
        short = to_num(need - avail)
        out.append({"key": g["key"], "name": g["name"], "value": g["value"], "mfr": g["mfr"],
                    "spec": g["spec"], "footprint": g["footprint"], "per_set": g["per_set"],
                    "need": need, "before": before, "moq": moq, "step": step, "buy": buy,
                    "after": to_num(before + buy), "short": short if short > 0 else 0,
                    "is_new": rec is None, "why": why})
    return out


def apply_purchase(ledger, items, sets, bom_name="", use_stock=True):
    """按当前 BOM 采购入库：把建议采购量加进库存并记流水。返回明细列表。"""
    sets = to_num(sets, 1)
    idx = ledger_index(ledger)
    now = now_str()
    lines = []
    for g in aggregate_usage(items, sets):
        rec = idx.get(g["key"])
        if rec is None:
            rec = new_ledger_record(g["key"], g["name"], g["value"], g["mfr"], g["spec"],
                                    g["footprint"], kind=g.get("kind", ""))
            ledger["items"].append(rec)
            idx[g["key"]] = rec
        elif g.get("kind") and rec.get("kind") != g["kind"]:
            rec["kind"] = g["kind"]
        elif not rec.get("mfr") and g.get("mfr"):
            rec["mfr"] = g["mfr"]
        before = to_num(rec.get("stock", 0))
        need = to_num(g["need"])
        buy = suggest_buy(need, before, rec.get("moq", 1), rec.get("step", 1), use_stock)
        after = to_num(before + buy)
        if buy:
            rec["stock"] = after
            rec["bought"] = to_num(rec.get("bought", 0) + buy)
            rec["last"] = "%s 采购 +%s" % (now[5:], fmt_qty(buy))
        avail = before if (use_stock and before > 0) else 0
        short = to_num(need - avail)
        lines.append({"key": g["key"], "name": rec["name"], "value": rec["value"],
                      "spec": rec["spec"], "footprint": rec["footprint"],
                      "per_set": g["per_set"], "need": need, "before": before,
                      "moq": rec["moq"], "step": rec["step"], "buy": buy, "after": after,
                      "short": short if short > 0 else 0})
    bought_lines = [l for l in lines if l["buy"]]
    if bought_lines:
        total = sum(to_num(l["buy"]) for l in bought_lines)
        ledger.setdefault("history", []).append({
            "time": now, "type": "采购入库", "sets": sets, "bom": bom_name, "auto_buy": True,
            "note": "采购 %d 项，共入库 %s 个" % (len(bought_lines), fmt_qty(total)),
            "lines": [{"name": l["name"], "value": l["value"], "spec": l["spec"],
                       "footprint": l["footprint"], "used": 0, "bought": l["buy"],
                       "before": l["before"], "after": l["after"]} for l in bought_lines],
        })
    return lines


def adjust_ledger_item(ledger, key, stock=None, moq=None, step=None, note="手动调整"):
    """手动改库存（盘点）/ 起订量 / 递增量，并记一条流水。"""
    rec = ledger_index(ledger).get(key)
    if rec is None:
        return None
    now = now_str()
    bits = []
    if stock is not None:
        v = to_num(stock, rec["stock"])
        if v != to_num(rec["stock"]):
            bits.append("库存 %s→%s" % (fmt_qty(rec["stock"]), fmt_qty(v)))
            rec["stock"] = v
    if moq is not None:
        m = max(1, int(to_num(moq, rec["moq"]) or 1))
        if m != rec["moq"]:
            bits.append("起订量 %s→%s" % (rec["moq"], m))
            rec["moq"] = m
            rec["moq_custom"] = True
    if step is not None:
        s = max(1, int(to_num(step, rec["step"]) or 1))
        if s != rec["step"]:
            bits.append("递增量 %s→%s" % (rec["step"], s))
            rec["step"] = s
            rec["moq_custom"] = True
    if bits:
        rec["last"] = "%s %s" % (now[5:], note)
        ledger.setdefault("history", []).append({
            "time": now, "type": "手动调整", "sets": 0, "bom": "",
            "note": "%s：%s" % (short_item_label(rec), "，".join(bits)), "lines": []})
    return rec


# ----------------------------------------------------------------------------
# 导出
# ----------------------------------------------------------------------------
EXPORT_HEADERS = ["序号", "核对", "名称", "数值", "厂家", "规格型号", "封装", "数量", "核对时间"]
EXPORT_WIDTHS = [6, 7, 22, 16, 24, 32, 16, 8, 18]
LEDGER_EXPORT_HEADERS = ["序号", "名称（器件类型）", "规格型号", "封装", "厂家", "库存", "状态", "最近更新"]
LEDGER_EXPORT_WIDTHS = [6, 22, 32, 18, 24, 9, 12, 20]


def _import_openpyxl():
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
        from openpyxl.utils import get_column_letter
        from openpyxl.worksheet.properties import PageSetupProperties
    except ImportError:
        raise InventoryError("缺少 openpyxl 组件，无法导出 Excel。请在命令行运行：python -m pip install openpyxl")
    return Workbook, Font, PatternFill, Alignment, Border, Side, get_column_letter, PageSetupProperties


def _fill_sheet(ws, title, meta_text, items, start_no=1, styles=None):
    _Workbook, Font, PatternFill, Alignment, Border, Side, get_column_letter, PageSetupProperties = styles
    ncol = len(EXPORT_HEADERS)
    for i, w in enumerate(EXPORT_WIDTHS, 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=ncol)
    c = ws.cell(row=1, column=1, value=title)
    c.font = Font(name="微软雅黑", size=15, bold=True, color="1F3C33")
    c.alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[1].height = 32

    ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=ncol)
    c = ws.cell(row=2, column=1, value=meta_text)
    c.font = Font(name="微软雅黑", size=9, color="60707A")
    c.alignment = Alignment(horizontal="left", vertical="center")
    ws.row_dimensions[2].height = 22

    thin = Side(style="thin", color="D5DFD9")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    head_fill = PatternFill("solid", fgColor="3C6E5B")
    for i, h in enumerate(EXPORT_HEADERS, 1):
        c = ws.cell(row=3, column=i, value=h)
        c.font = Font(name="微软雅黑", size=10.5, bold=True, color="FFFFFF")
        c.fill = head_fill
        c.alignment = Alignment(horizontal="center", vertical="center")
        c.border = border
    ws.row_dimensions[3].height = 26

    row = 4
    for idx, it in enumerate(items):
        no = start_no + idx
        values = [no, "√" if it.checked else "□", display_name(it), it.value, it.mfr,
                  it.spec, it.footprint, it.qty_text or fmt_qty(it.qty), it.checked_at]
        for i, v in enumerate(values, 1):
            c = ws.cell(row=row, column=i, value=v)
            c.font = Font(name="微软雅黑", size=10,
                          color=("5C7A66" if it.checked else "333333"),
                          bold=(i == 2 and it.checked))
            c.border = border
            if it.checked:
                c.fill = PatternFill("solid", fgColor="EAF4EC")
            elif idx % 2 == 1:
                c.fill = PatternFill("solid", fgColor="F7FAF9")
            if i in (1, 2, 8, 9):
                c.alignment = Alignment(horizontal="center", vertical="center")
            else:
                c.alignment = Alignment(horizontal="left", vertical="center", wrap_text=False)
        ws.row_dimensions[row].height = 22
        row += 1

    ws.freeze_panes = "A4"
    last = max(3, row - 1)
    try:
        ws.auto_filter.ref = "A3:I%d" % last
    except Exception:
        pass
    ws.print_title_rows = "3:3"
    try:
        ws.page_setup.orientation = "landscape"
        ws.page_setup.fitToWidth = 1
        ws.page_setup.fitToHeight = 0
        ws.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)
        ws.print_options.horizontalCentered = True
    except Exception:
        pass


def export_xlsx(path: str, meta: dict, items) -> None:
    Workbook, Font, PatternFill, Alignment, Border, Side, get_column_letter, PageSetupProperties = _import_openpyxl()
    styles = (Workbook, Font, PatternFill, Alignment, Border, Side, get_column_letter, PageSetupProperties)
    wb = Workbook()
    ws = wb.active
    ws.title = "核对清单"
    meta_text = "物料表：%s    工作表：%s    共 %d 项，已核对 %d 项（%s）    导出时间：%s" % (
        meta["file"], meta["sheet"], meta["total"], meta["done"], meta["pct"], meta["time"])
    _fill_sheet(ws, "硬件物料核对清单", meta_text, items, 1, styles)
    remain = [it for it in items if not it.checked]
    if remain:
        ws2 = wb.create_sheet("未核对项")
        meta2 = "以下 %d 项尚未核对（来源：%s / %s）" % (len(remain), meta["file"], meta["sheet"])
        _fill_sheet(ws2, "未核对项清单", meta2, remain, 1, styles)
    wb.save(path)


def export_csv(path: str, items) -> None:
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["序号", "核对", "名称", "数值", "厂家", "规格型号", "封装", "数量", "核对时间"])
        for idx, it in enumerate(items, 1):
            w.writerow([idx, "已核对" if it.checked else "未核对", display_name(it), it.value, it.mfr,
                        it.spec, it.footprint, it.qty_text or fmt_qty(it.qty), it.checked_at])


def export_ledger_xlsx(path: str, ledger) -> None:
    Workbook, Font, PatternFill, Alignment, Border, Side, get_column_letter, PageSetupProperties = _import_openpyxl()
    wb = Workbook()
    ws = wb.active
    ws.title = "库存台账"
    ncol = len(LEDGER_EXPORT_HEADERS)
    for i, w in enumerate(LEDGER_EXPORT_WIDTHS, 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=ncol)
    c = ws.cell(row=1, column=1, value="硬件库存台账")
    c.font = Font(name="微软雅黑", size=15, bold=True, color="1F3C33")
    c.alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[1].height = 30
    recs = ledger.get("items", [])
    ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=ncol)
    c = ws.cell(row=2, column=1, value="导出时间：%s" % now_str())
    c.font = Font(name="微软雅黑", size=9, color="60707A")
    c.alignment = Alignment(horizontal="left", vertical="center")
    thin = Side(style="thin", color="D5DFD9")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    head_fill = PatternFill("solid", fgColor="3C6E5B")
    for i, h in enumerate(LEDGER_EXPORT_HEADERS, 1):
        c = ws.cell(row=3, column=i, value=h)
        c.font = Font(name="微软雅黑", size=10.5, bold=True, color="FFFFFF")
        c.fill = head_fill
        c.alignment = Alignment(horizontal="center", vertical="center")
        c.border = border
    ws.row_dimensions[3].height = 26
    row = 4
    for idx, r in enumerate(recs, 1):
        stock = to_num(r.get("stock", 0))
        vals = [idx, ledger_kind(r), r.get("spec", ""), r.get("footprint", ""), r.get("mfr", ""),
                fmt_qty(stock), stock_status(stock), r.get("last", "")]
        for i, v in enumerate(vals, 1):
            c = ws.cell(row=row, column=i, value=v)
            color = "B03A2E" if (i == 6 and stock < 0) else "333333"
            c.font = Font(name="微软雅黑", size=10, color=color, bold=(i == 6 and stock < 0))
            c.border = border
            if i in (1, 6, 7):
                c.alignment = Alignment(horizontal="center", vertical="center")
            else:
                c.alignment = Alignment(horizontal="left", vertical="center")
        ws.row_dimensions[row].height = 22
        row += 1
    ws.freeze_panes = "A4"
    try:
        ws.auto_filter.ref = "A3:H%d" % max(3, row - 1)
    except Exception:
        pass
    try:
        ws.print_title_rows = "3:3"
        ws.page_setup.orientation = "landscape"
        ws.page_setup.fitToWidth = 1
        ws.page_setup.fitToHeight = 0
        ws.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)
    except Exception:
        pass

    hist = list(reversed(ledger.get("history") or []))
    if hist:
        ws2 = wb.create_sheet("变动流水")
        heads = ["时间", "类型", "套数", "BOM / 来源", "说明"]
        widths = [18, 12, 8, 26, 70]
        for i, w in enumerate(widths, 1):
            ws2.column_dimensions[get_column_letter(i)].width = w
        for i, h in enumerate(heads, 1):
            c = ws2.cell(row=1, column=i, value=h)
            c.font = Font(name="微软雅黑", size=10.5, bold=True, color="FFFFFF")
            c.fill = head_fill
            c.alignment = Alignment(horizontal="center", vertical="center")
            c.border = border
        r2 = 2
        for h in hist:
            vals = [h.get("time", ""), h.get("type", ""), fmt_qty(h.get("sets", 0)) if h.get("sets") else "",
                    h.get("bom", ""), h.get("note", "")]
            for i, v in enumerate(vals, 1):
                c = ws2.cell(row=r2, column=i, value=v)
                c.font = Font(name="微软雅黑", size=10, color="333333")
                c.border = border
                c.alignment = Alignment(horizontal="center" if i in (1, 2, 3) else "left", vertical="center")
            r2 += 1
        ws2.freeze_panes = "A2"
    wb.save(path)


# ============================================================================
# 内嵌服务：持有当前清单 / 台账 / 立创核验任务，供 HTTP 层调用
# ============================================================================
class InventoryService:
    def __init__(self, base_dir: str | None = None):
        self.lock = threading.RLock()
        self.base_dir = base_dir or str(INVENTORY_DIR)
        self.state_dir = os.path.join(self.base_dir, "核对进度") if base_dir is not None else str(INVENTORY_STATE_DIR)
        self.boms_dir = os.path.join(self.base_dir, "boms") if base_dir is not None else str(INVENTORY_BOMS_DIR)
        self.ledger_path = os.path.join(self.base_dir, "库存台账.json")
        self.auth_path = os.path.join(self.base_dir, "立创授权.json")
        self.settings_path = os.path.join(self.base_dir, "settings.json")
        for d in (self.base_dir, self.state_dir, self.boms_dir):
            os.makedirs(d, exist_ok=True)

        self.settings = self._load_settings()
        self.ledger = load_ledger(self.ledger_path)
        self.items: list[Item] = []
        self.source_path = ""
        self.source_sheet = ""
        self.header_row = 0
        self.mapping: dict = {}
        self.raw_rows: list = []
        self.usage_record: dict = {}
        self.usage_pending = False
        self._state_has_usage = False
        self._saved_kinds: dict = {}
        self.progress_updated = ""
        self.last_sets = to_num(self.settings.get("last_sets"), 1) or 1
        self.uploads: dict[str, str] = {}
        self.lcsc_job: dict | None = None
        self._sample_path = str(INVENTORY_SAMPLE_BOM)
        self._autoload()

    # ---------- 路径 / 配置 ----------
    def _load_settings(self) -> dict:
        data = load_json(self.settings_path, {}) or {}
        return data if isinstance(data, dict) else {}

    def _save_settings(self) -> None:
        try:
            data = {
                "last_path": self.source_path,
                "sheet": self.source_sheet,
                "header_row": self.header_row,
                "mapping": self.mapping,
                "last_sets": self.last_sets,
                "updated": now_str(),
            }
            atomic_write_json(self.settings_path, data)
            self.settings = data
        except Exception:
            traceback.print_exc()

    def _state_filename(self, path: str, sheet: str) -> str:
        return "%s__%s.json" % (sanitize_name(os.path.basename(path)), sanitize_name(sheet or "sheet"))

    def _state_path(self) -> str:
        return os.path.join(self.state_dir, self._state_filename(self.source_path, self.source_sheet))

    def _load_progress(self) -> dict:
        """载入当前清单的进度文件，返回勾选映射 {key: 时间}；同时填充 _saved_kinds / usage_record。"""
        self._saved_kinds = {}
        self.usage_record = {}
        self._state_has_usage = False
        self.progress_updated = ""
        data = load_json(self._state_path(), {}) if self.source_path else {}
        if not isinstance(data, dict):
            return {}
        self.progress_updated = str(data.get("updated") or "")
        kinds = data.get("kinds")
        if isinstance(kinds, dict):
            self._saved_kinds = {str(k): str(v) for k, v in kinds.items() if v}
        elif isinstance(kinds, list):
            for rec in kinds:
                try:
                    if rec.get("k") and rec.get("n"):
                        self._saved_kinds[str(rec["k"])] = str(rec["n"])
                except Exception:
                    continue
        usage = data.get("usage")
        if isinstance(usage, dict):
            self._state_has_usage = True
            self.usage_record = usage
        checked = data.get("checked")
        out = {}
        if isinstance(checked, dict):
            out = {str(k): str(v) for k, v in checked.items()}
        elif isinstance(checked, list):
            for rec in checked:
                try:
                    out[str(rec["k"])] = str(rec.get("t", ""))
                except Exception:
                    continue
        return out

    def _save_state(self) -> None:
        if not self.source_path:
            return
        stamp = now_str()
        payload = {
            "source": self.source_path, "sheet": self.source_sheet, "updated": stamp,
            "total": len(self.items),
            "checked": [{"k": it.key, "t": it.checked_at} for it in self.items if it.checked],
            "usage": self.usage_record,
            "kinds": [{"k": it.key, "n": it.kind} for it in self.items if it.kind],
        }
        try:
            atomic_write_json(self._state_path(), payload)
            self.progress_updated = stamp
        except Exception:
            traceback.print_exc()

    def _autoload(self) -> None:
        path = str(self.settings.get("last_path") or "")
        if not path or not os.path.isfile(path):
            return
        try:
            book = read_table(path)
            if not book:
                return
            sheet = self.settings.get("sheet") if self.settings.get("sheet") in book else list(book.keys())[0]
            rows = book[sheet]
            if not rows:
                return
            hdr = self.settings.get("header_row")
            hdr = hdr if isinstance(hdr, int) and 0 <= hdr < len(rows) else detect_header(rows)
            saved_mapping = self.settings.get("mapping")
            mapping = dict(saved_mapping) if isinstance(saved_mapping, dict) and saved_mapping.get("name") is not None else map_columns(rows, hdr)
            mapping["lcsc"] = detect_supplier_col(rows, hdr)
            self._apply_import_data(path, sheet, hdr, mapping, rows, arm_usage=False)
        except Exception:
            # 自动载入失败不影响工作台启动，用户可重新导入
            traceback.print_exc()

    # ---------- 状态快照 ----------
    def _snapshot_locked(self) -> dict:
        total = len(self.items)
        checked = sum(1 for it in self.items if it.checked)
        pct = (checked * 100.0 / total) if total else 0.0
        items_out = []
        named = 0
        for it in self.items:
            if it.kind:
                named += 1
            items_out.append({
                "no": it.order, "name": it.name, "display_name": display_name(it),
                "value": it.value, "mfr": it.mfr, "spec": it.spec, "footprint": it.footprint,
                "qty": it.qty, "qty_text": it.qty_text or fmt_qty(it.qty),
                "checked": bool(it.checked), "checked_at": it.checked_at,
                "lcsc": it.lcsc, "kind": it.kind,
            })
        recs = self.ledger.get("items", [])
        stock_sum = sum(to_num(r.get("stock", 0)) for r in recs)
        short_count = sum(1 for r in recs if to_num(r.get("stock", 0)) < 0)
        zero_count = sum(1 for r in recs if to_num(r.get("stock", 0)) == 0)
        ledger_items = []
        for r in recs:
            stock = to_num(r.get("stock", 0))
            ledger_items.append({
                "key": r.get("key", ""), "name": r.get("name", ""), "kind": ledger_kind(r),
                "display_name": ledger_kind(r), "value": r.get("value", ""),
                "mfr": r.get("mfr", ""), "spec": r.get("spec", ""), "footprint": r.get("footprint", ""),
                "stock": stock, "stock_text": stock_status(stock),
                "moq": to_num(r.get("moq", 1)) or 1, "step": to_num(r.get("step", 1)) or 1,
                "moq_custom": bool(r.get("moq_custom")), "rule_note": r.get("rule_note", ""),
                "bought": to_num(r.get("bought", 0)), "used": to_num(r.get("used", 0)),
                "created": r.get("created", ""), "last": r.get("last", ""),
            })
        history = [h for h in (self.ledger.get("history") or []) if isinstance(h, dict)]
        job = self.lcsc_job
        return {
            "checklist": {
                "loaded": bool(self.items),
                "source_path": self.source_path,
                "source_name": os.path.basename(self.source_path) if self.source_path else "",
                "source_sheet": self.source_sheet,
                "total": total, "checked": checked, "unchecked": total - checked,
                "percent": round(pct, 1), "named": named,
                "items": items_out,
                "usage": self.usage_record or {}, "usage_pending": bool(self.usage_pending),
                "progress_updated": self.progress_updated,
            },
            "ledger": {
                "items": ledger_items,
                "updated": self.ledger.get("updated", ""),
                "history": history,
                "stats": {
                    "total_items": len(recs), "stock_sum": stock_sum,
                    "stock_sum_text": fmt_qty(stock_sum),
                    "short_count": short_count, "zero_count": zero_count,
                },
            },
            "last_sets": self.last_sets,
            "sample": {"available": os.path.isfile(self._sample_path), "name": os.path.basename(self._sample_path)},
            "export_dir": str(EXPORT_DIR),
            "lcsc": {"running": bool(job and job.get("state") == "running")},
        }

    def snapshot(self) -> dict:
        with self.lock:
            return self._snapshot_locked()

    # ---------- 导入：上传 → 预览 → 生成清单 ----------
    def _resolve_upload(self, upload_id: str) -> str:
        upload_id = str(upload_id or "").strip()
        if not upload_id or "/" in upload_id or "\\" in upload_id or ".." in upload_id:
            raise InventoryError("上传标识无效，请重新选择文件。")
        path = self.uploads.get(upload_id)
        if not path or not os.path.isfile(path):
            folder = os.path.join(self.boms_dir, upload_id)
            if os.path.isdir(folder):
                files = [os.path.join(folder, n) for n in os.listdir(folder) if os.path.isfile(os.path.join(folder, n))]
                if files:
                    path = files[0]
                    self.uploads[upload_id] = path
        if not path or not os.path.isfile(path):
            raise InventoryError("上传的文件已不存在，请重新选择物料表。")
        return path

    def _save_upload(self, filename: str, data: bytes) -> tuple[str, str]:
        filename = os.path.basename(str(filename or "").strip())
        if not filename:
            raise InventoryError("没有收到文件名，请重新选择物料表。")
        ext = os.path.splitext(filename)[1].lower()
        if ext not in (".xlsx", ".xlsm", ".xltx", ".xltm", ".csv", ".xls"):
            raise InventoryError("不支持的文件类型：%s。请选择 .xlsx / .xlsm / .csv 文件。" % (ext or "未知"))
        if not data:
            raise InventoryError("文件内容为空，请重新选择物料表。")
        if len(data) > 32 * 1024 * 1024:
            raise InventoryError("文件超过 32 MB，请精简后再导入。")
        token = hashlib.sha1(data).hexdigest()[:12]
        folder = os.path.join(self.boms_dir, token)
        os.makedirs(folder, exist_ok=True)
        safe_name = sanitize_name(os.path.splitext(filename)[0]) + ext
        path = os.path.join(folder, safe_name)
        with open(path, "wb") as f:
            f.write(data)
        self.uploads[token] = path
        # 只保留最近 30 个上传目录，避免无限增长
        try:
            dirs = sorted(
                (os.path.join(self.boms_dir, d) for d in os.listdir(self.boms_dir)
                 if os.path.isdir(os.path.join(self.boms_dir, d))),
                key=lambda p: os.path.getmtime(p), reverse=True)
            for old in dirs[30:]:
                if os.path.abspath(old) == os.path.abspath(folder):
                    continue
                for root, _dirs, files in os.walk(old, topdown=False):
                    for fn in files:
                        try:
                            os.remove(os.path.join(root, fn))
                        except Exception:
                            pass
                    try:
                        os.rmdir(root)
                    except Exception:
                        pass
        except Exception:
            pass
        return token, path

    def import_preview(self, filename=None, data_base64=None, upload_id=None, sheet=None, header_row=None) -> dict:
        with self.lock:
            if data_base64 is not None:
                try:
                    raw = base64.b64decode(str(data_base64), validate=False)
                except Exception:
                    raise InventoryError("文件内容解码失败，请重新选择物料表。")
                token, path = self._save_upload(str(filename or ""), raw)
            elif upload_id:
                token = str(upload_id).strip()
                path = self._resolve_upload(token)
            else:
                raise InventoryError("请选择要导入的物料表文件。")
            book = read_table(path)
            sheets = list(book.keys())
            if not sheets:
                raise InventoryError("这个文件里没有读到任何工作表。")
            if sheet not in book:
                sheet = sheets[0]
            rows = book[sheet]
            if not rows:
                raise InventoryError("这个工作表没有内容。")
            if isinstance(header_row, int) and 0 <= header_row < len(rows):
                hdr = header_row
            else:
                try:
                    header_row_val = int(header_row) if header_row is not None else None
                except Exception:
                    header_row_val = None
                hdr = header_row_val if (header_row_val is not None and 0 <= header_row_val < len(rows)) else detect_header(rows)
            mapping = map_columns(rows, hdr)
            mapping["lcsc"] = detect_supplier_col(rows, hdr)
            ncols = max([len(r) for r in rows[:50]] + [len(rows[hdr]) if hdr < len(rows) else 0, 1])
            ncols = min(ncols, 80)
            columns = []
            hdr_row = rows[hdr] if hdr < len(rows) else []
            for i in range(ncols):
                text = str(hdr_row[i]).strip() if i < len(hdr_row) else ""
                columns.append({"index": i, "letter": col_letter(i + 1), "label": text or "（空）"})
            preview_rows = []
            for r in range(min(8, len(rows))):
                cells = [str(rows[r][i]) if i < len(rows[r]) else "" for i in range(ncols)]
                preview_rows.append({"row_index": r, "line": r + 1, "cells": cells, "is_header": r == hdr})
            missing_name = mapping.get("name") is None
            if missing_name:
                tip = {"tone": "err", "text": "未识别到：名称（器件类型）（可在下方手动指定）"}
            elif mapping.get("qty") is None:
                tip = {"tone": "warn", "text": "未识别到数量列，扣库存时每项按 1 个算（可手动指定）"}
            else:
                sup = mapping.get("lcsc")
                text = "识别正常"
                if sup is not None:
                    text += " · 已识别立创编号列（%s）" % col_letter(sup + 1)
                tip = {"tone": "ok", "text": text}
            fields = [{"key": f, "label": FIELD_LABELS[f]} for f in FIELD_ORDER]
            choices = []
            for col in columns:
                choices.append({"index": col["index"], "label": "%s ｜ %s" % (col["letter"], col["label"][:40])})
            return {
                "upload_id": token, "filename": os.path.basename(path),
                "sheets": sheets, "sheet": sheet,
                "header_row": hdr, "header_line": hdr + 1, "nrows": len(rows), "ncols": ncols,
                "mapping": {f: mapping.get(f) for f in FIELD_ORDER},
                "supplier_col": mapping.get("lcsc"),
                "supplier_letter": col_letter(mapping["lcsc"] + 1) if mapping.get("lcsc") is not None else "",
                "fields": fields, "choices": choices,
                "preview_rows": preview_rows, "tip": tip,
            }

    def _apply_import_data(self, path: str, sheet: str, hdr: int, mapping: dict, rows, arm_usage: bool) -> dict:
        items = build_items(rows, hdr, mapping)
        self.source_path = path
        self.source_sheet = sheet
        self.header_row = hdr
        self.mapping = dict(mapping)
        self.raw_rows = rows
        checked = self._load_progress()
        for it in items:
            if it.key in checked:
                it.checked = True
                it.checked_at = checked[it.key]
            if self._saved_kinds.get(it.key):
                it.kind = self._saved_kinds[it.key]
        self.items = items
        if arm_usage:
            self.usage_record = {}
            self.usage_pending = True
            self._save_state()
        elif self.usage_record.get("registered"):
            self.usage_pending = False
        elif self._state_has_usage:
            self.usage_pending = True
        else:
            self.usage_pending = not any(it.checked for it in self.items)
        return {"total": len(items), "checked": sum(1 for it in items if it.checked)}

    def import_apply(self, upload_id, sheet, header_row, mapping) -> dict:
        with self.lock:
            path = self._resolve_upload(upload_id)
            book = read_table(path)
            if sheet not in book:
                raise InventoryError("工作表不存在，请重新选择工作表。")
            rows = book[sheet]
            if not rows:
                raise InventoryError("这个工作表没有内容。")
            try:
                hdr = int(header_row)
            except Exception:
                raise InventoryError("表头行号无效。")
            hdr = max(0, min(hdr, len(rows) - 1))
            clean_mapping = {}
            for f in FIELD_ORDER:
                v = (mapping or {}).get(f) if isinstance(mapping, dict) else None
                if isinstance(v, bool) or v is None:
                    clean_mapping[f] = None
                else:
                    try:
                        idx = int(v)
                    except Exception:
                        idx = None
                    clean_mapping[f] = idx if (idx is not None and 0 <= idx < 80) else None
            if not mapping_is_usable(clean_mapping):
                raise InventoryError("列对应不完整：请至少指定「名称（器件类型）」这一列。")
            if hdr + 1 >= len(rows):
                raise InventoryError("没有数据：表头行下面没有数据，请检查表头行是否选对。")
            clean_mapping["lcsc"] = detect_supplier_col(rows, hdr)
            try:
                info = self._apply_import_data(path, sheet, hdr, clean_mapping, rows, arm_usage=True)
            except InventoryError:
                raise
            except Exception as exc:
                raise InventoryError("生成清单失败：%s" % exc)
            self._save_settings()
            text = "已生成清单：%s · %s · 共 %d 项" % (os.path.basename(path), sheet, info["total"])
            if info["checked"]:
                text += " · 已恢复 %d 项勾选" % info["checked"]
            if self.usage_pending:
                text += " · 开始核对（打第一个勾）时会询问这份 BOM 做几套、扣库存"
            return {"inventory": self._snapshot_locked(), "notice": text}

    def import_sample(self) -> dict:
        with self.lock:
            path = self._sample_path
            if not os.path.isfile(path):
                raise InventoryError("示例 BOM 文件不存在（samples/inventory/示例BOM.xlsx）。")
            book = read_table(path)
            sheets = list(book.keys())
            sheet = sheets[0]
            rows = book[sheet]
            hdr = detect_header(rows)
            mapping = map_columns(rows, hdr)
            mapping["lcsc"] = detect_supplier_col(rows, hdr)
            if not mapping_is_usable(mapping):
                raise InventoryError("示例 BOM 列识别失败。")
            info = self._apply_import_data(path, sheet, hdr, mapping, rows, arm_usage=True)
            self._save_settings()
            text = "已载入示例 BOM：%s · 共 %d 项" % (os.path.basename(path), info["total"])
            if info["checked"]:
                text += " · 已恢复 %d 项勾选" % info["checked"]
            return {"inventory": self._snapshot_locked(), "notice": text}

    # ---------- 核对打勾 / 核对库存 / 清空 / 重读 ----------
    def toggle(self, no=None, key=None, checked=None) -> dict:
        with self.lock:
            target = None
            for it in self.items:
                if no is not None and it.order == int(no):
                    target = it
                    break
                if key is not None and it.key == key:
                    target = it
                    break
            if target is None:
                raise InventoryError("清单项不存在，可能清单已更新，请重试。")
            want = (not target.checked) if checked is None else bool(checked)
            prompt = False
            if target.checked != want:
                target.checked = want
                target.checked_at = now_str() if want else ""
                self._save_state()
                if want and self.usage_pending:
                    self.usage_pending = False
                    prompt = True
            return {"inventory": self._snapshot_locked(), "prompt_usage": prompt}

    def check_stock(self) -> dict:
        with self.lock:
            if not self.items:
                raise InventoryError("请先导入物料表生成清单，再点「核对库存」。")
            if not self.ledger.get("items"):
                raise InventoryError("库存台账里还没有任何物料，没法核对。先在清单里打勾核对（会问做几套并登记用料），或进「库存台账」采购入库后再来点「核对库存」。")
            idx = ledger_index(self.ledger)
            stamp = now_str()
            n_in = 0
            for it in self.items:
                rec = idx.get(item_inv_key(it))
                ok = rec is not None and to_num(rec.get("stock", 0)) > 0
                it.checked = ok
                it.checked_at = stamp if ok else ""
                if ok:
                    n_in += 1
            total = len(self.items)
            self.usage_record = {}
            self.usage_pending = False
            self._save_state()
            msg = "核对库存：共 %d 项，库存里有 %d 项（已打勾），库存没有 %d 项（未打勾）" % (total, n_in, total - n_in)
            return {"inventory": self._snapshot_locked(), "prompt_usage": True, "message": msg}

    def reload_file(self) -> dict:
        with self.lock:
            if not self.source_path or not os.path.exists(self.source_path):
                raise InventoryError("没有可读取的文件，请先导入一个物料表。")
            try:
                book = read_table(self.source_path)
            except Exception as exc:
                raise InventoryError("重新读取失败：%s" % exc)
            sheet = self.source_sheet if self.source_sheet in book else list(book.keys())[0]
            rows = book[sheet]
            if not rows:
                raise InventoryError("重新读取失败：工作表没有内容。")
            hdr = self.header_row if 0 <= self.header_row < len(rows) else detect_header(rows)
            mapping = dict(self.mapping) if mapping_is_usable(self.mapping) else map_columns(rows, hdr)
            mapping["lcsc"] = detect_supplier_col(rows, hdr)
            old = {it.key: (it.checked, it.checked_at, it.kind) for it in self.items}
            try:
                new_items = build_items(rows, hdr, mapping)
            except Exception as exc:
                raise InventoryError("重新读取失败：%s" % exc)
            kept = 0
            for it in new_items:
                if it.key in old:
                    it.kind = old[it.key][2]
                    if old[it.key][0]:
                        it.checked = True
                        it.checked_at = old[it.key][1]
                        kept += 1
            self.source_sheet = sheet
            self.header_row = hdr
            self.mapping = mapping
            self.raw_rows = rows
            self.items = new_items
            self._save_settings()
            return {"inventory": self._snapshot_locked(),
                    "notice": "已重新读取：%s · 共 %d 项，保留了 %d 项勾选" % (
                        os.path.basename(self.source_path), len(new_items), kept)}

    def clear_checklist(self) -> dict:
        with self.lock:
            if not self.items and not self.source_path:
                raise InventoryError("当前还没有导入物料表。")
            name = os.path.basename(self.source_path) if self.source_path else "当前清单"
            try:
                if self.source_path and os.path.exists(self._state_path()):
                    os.remove(self._state_path())
            except Exception:
                pass
            self.items = []
            self.source_path = ""
            self.source_sheet = ""
            self.header_row = 0
            self.mapping = {}
            self.raw_rows = []
            self.usage_record = {}
            self.usage_pending = False
            self._state_has_usage = False
            self._saved_kinds = {}
            self.progress_updated = ""
            self._save_settings()
            return {"inventory": self._snapshot_locked(),
                    "notice": "已清空清单「%s」及其核对进度（库存台账不受影响）" % name}

    # ---------- 登记用料 ----------
    def usage_plan(self, sets=1, auto_buy=True) -> dict:
        with self.lock:
            if not self.items:
                raise InventoryError("还没有清单，请先导入物料表。")
            sv = to_num(sets, 0)
            if sv <= 0:
                return {"valid": False, "sets": sv,
                        "message": "请填这份 BOM 要做几套（大于 0 的数字）；只想核对、不扣库存，直接点「仅核对（不扣库存）」。",
                        "rows": [], "summary": {"tone": "warn", "text": "套数需大于 0"}, "detail": {"tone": "muted", "text": ""}}
            plan = plan_usage(self.ledger, self.items, sv, auto_buy=bool(auto_buy), use_stock=True)
            rows = []
            total_need = 0
            n_keep = 0
            n_buy = 0
            total_buy = 0
            n_short = 0
            miss_names = []
            short_names = []
            for x in plan:
                need = to_num(x["need"])
                before = to_num(x["before"])
                bought = to_num(x["bought"])
                after = to_num(x["after"])
                total_need += need
                if before > 0 and need <= before:
                    n_keep += 1
                if bought:
                    n_buy += 1
                    total_buy += bought
                if after < 0:
                    n_short += 1
                    short_names.append(short_item_label(x))
                if x["status"] in ("库存没有", "库存为0"):
                    miss_names.append(short_item_label(x))
                row_cls = "short" if after < 0 else ("restock" if bought else "")
                rows.append({
                    "key": x["key"], "name": x["name"], "value": x["value"], "spec": x["spec"],
                    "footprint": x["footprint"], "per_set": fmt_qty(x["per_set"]),
                    "before": fmt_qty(before), "status": x["status"],
                    "need": fmt_qty(need), "moq": fmt_qty(x["moq"]), "step": fmt_qty(x["step"]),
                    "bought": fmt_qty(bought) if bought else "—",
                    "after": fmt_qty(after), "after_neg": after < 0, "row_cls": row_cls,
                })
            if n_buy:
                if miss_names:
                    summary = "共 %d 项 · 本次用量合计 %s 个 · 库存没有 / 为 0 的 %d 项、加上不够的，按起订量入库 %d 项共 %s 个" % (
                        len(plan), fmt_qty(total_need), len(miss_names), n_buy, fmt_qty(total_buy))
                else:
                    summary = "共 %d 项 · 本次用量合计 %s 个 · 库存不够的 %d 项按起订量入库一次共 %s 个" % (
                        len(plan), fmt_qty(total_need), n_buy, fmt_qty(total_buy))
                tone = "warn"
            elif auto_buy:
                summary = "共 %d 项 · 本次用量合计 %s 个 · 库存里都有，这次只扣库存、不再入库" % (len(plan), fmt_qty(total_need))
                tone = "ok"
            else:
                summary = "共 %d 项 · 本次用量合计 %s 个 · 未勾选自动补货，只扣库存" % (len(plan), fmt_qty(total_need))
                tone = "warn" if n_short else "ok"
            if n_short:
                summary += " · 扣完后欠料 %d 项" % n_short
            if auto_buy and miss_names:
                detail = "提示：库存里没有 / 为 0 的有 %d 项（%s）→ 将按起订量各入库一次。" % (
                    len(miss_names), "、".join(miss_names[:3]) + ("…" if len(miss_names) > 3 else ""))
                dtone = "warn"
            elif auto_buy and n_buy:
                detail = "提示：有 %d 项库存不够 → 不足部分按起订量 / 递增量入库一次。" % n_buy
                dtone = "warn"
            elif not auto_buy and (miss_names or n_short):
                detail = "未勾选自动补货：库存没有 / 不够的会记为欠料（负库存），之后可在库存台账里补货。"
                dtone = "warn"
            else:
                detail = "库存够用，这次只扣库存。"
                dtone = "muted"
            return {"valid": True, "sets": sv, "auto_buy": bool(auto_buy), "rows": rows,
                    "total_need": total_need, "n_keep": n_keep, "n_buy": n_buy,
                    "total_buy": total_buy, "n_short": n_short,
                    "summary": {"tone": tone, "text": summary}, "detail": {"tone": dtone, "text": detail}}

    def usage_confirm(self, mode="deduct", sets=1, auto_buy=True) -> dict:
        with self.lock:
            if not self.items:
                raise InventoryError("还没有清单，请先导入物料表。")
            bom = os.path.basename(self.source_path) if self.source_path else "当前清单"
            mode = str(mode or "deduct")
            if mode in ("skip", "check") or mode == "":
                self.usage_record = {"registered": True, "skipped": True, "sets": 0, "time": now_str()}
                self.usage_pending = False
                self._save_state()
                if mode == "check":
                    msg = "仅核对：%s · 不扣库存、不入库（只保留这次的核对打勾）" % bom
                elif mode == "skip":
                    msg = "这次没有登记用料（库存没动）· 想登记请重新导入这份 BOM，核对打勾或点「核对库存」时会再问"
                else:
                    msg = "这次没有登记用料（库存没动）"
                return {"inventory": self._snapshot_locked(), "message": msg, "mode": mode}
            sv = to_num(sets, 0)
            if sv <= 0:
                raise InventoryError("套数不对：请填写这份 BOM 要做几套（大于 0 的数字）。只想核对、不扣库存的话，点「仅核对（不扣库存）」。")
            auto = bool(auto_buy)
            lines = apply_usage(self.ledger, self.items, sv, bom, auto, True)
            save_ledger(self.ledger, self.ledger_path)
            self.ledger = load_ledger(self.ledger_path)
            self.usage_record = {"registered": True, "skipped": False, "sets": sv, "time": now_str()}
            self.usage_pending = False
            self.last_sets = sv
            self._save_state()
            self._save_settings()
            total_used = sum(to_num(l["need"]) for l in lines)
            n_buy = sum(1 for l in lines if l["bought"])
            total_buy = sum(to_num(l["bought"]) for l in lines)
            n_miss = sum(1 for l in lines if l.get("status") in ("库存没有", "库存为0"))
            n_short = sum(1 for l in lines if to_num(l["after"]) < 0)
            msg = "已核对登记：%s × %s 套 · 扣库存 %d 项共 %s 个" % (bom, fmt_qty(sv), len(lines), fmt_qty(total_used))
            if auto and n_buy:
                if n_miss:
                    msg += " · 库存没有 / 为 0 的 %d 项、加上不够的，按起订量入库 %d 项共 %s 个" % (
                        n_miss, n_buy, fmt_qty(total_buy))
                else:
                    msg += " · 库存不够的 %d 项按起订量入库一次共 %s 个" % (n_buy, fmt_qty(total_buy))
            elif auto:
                msg += " · 库存里都有，这次没有再入库"
            elif n_miss:
                msg += " · 库存没有 / 为 0 的 %d 项记为欠料" % n_miss
            if n_short:
                msg += " · 欠料 %d 项（可在库存台账里补货）" % n_short
            return {"inventory": self._snapshot_locked(), "message": msg, "mode": "deduct",
                    "short_count": n_short, "bought_count": n_buy, "total_buy": total_buy,
                    "total_used": total_used,
                    "plan": {"n_miss": n_miss, "n_buy": n_buy, "total_buy": total_buy, "n_short": n_short}}

    # ---------- 导出 ----------
    def export_checklist(self, fmt="xlsx") -> dict:
        with self.lock:
            if not self.items:
                raise InventoryError("还没有清单，请先导入物料表生成清单。")
            fmt = "csv" if str(fmt).lower() == "csv" else "xlsx"
            stem = sanitize_name(os.path.splitext(os.path.basename(self.source_path))[0] if self.source_path else "核对清单")
            ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
            filename = "%s_核对结果_%s.%s" % (stem, ts, fmt)
            path = unique_path(str(EXPORT_DIR), filename)
            filename = os.path.basename(path)
            self._save_state()
            self._save_settings()
            total = len(self.items)
            done = sum(1 for it in self.items if it.checked)
            pct = ("%.1f%%" % (done * 100.0 / total)) if total else "0.0%"
            try:
                if fmt == "csv":
                    export_csv(path, self.items)
                else:
                    meta = {"file": os.path.basename(self.source_path) if self.source_path else "当前清单",
                            "sheet": self.source_sheet or "", "total": total, "done": done,
                            "pct": pct, "time": now_str()}
                    export_xlsx(path, meta, self.items)
            except PermissionError:
                raise InventoryError("目标文件正被占用（可能已在 Excel 里打开），请关闭后重试。")
            except InventoryError:
                raise
            except Exception as exc:
                raise InventoryError("写入导出文件出错：%s" % exc)
            return {"file": {"name": filename, "url": "/api/exports/" + urllib.parse.quote(filename)},
                    "total": total, "done": done}

    def export_ledger(self) -> dict:
        with self.lock:
            recs = self.ledger.get("items", [])
            if not recs:
                raise InventoryError("库存台账是空的，还没有可导出的库存记录。")
            ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
            filename = "库存台账_%s.xlsx" % ts
            path = unique_path(str(EXPORT_DIR), filename)
            filename = os.path.basename(path)
            try:
                export_ledger_xlsx(path, self.ledger)
            except PermissionError:
                raise InventoryError("目标文件正被占用（可能已在 Excel 里打开），请关闭后重试。")
            except InventoryError:
                raise
            except Exception as exc:
                raise InventoryError("写入导出文件出错：%s" % exc)
            return {"file": {"name": filename, "url": "/api/exports/" + urllib.parse.quote(filename)},
                    "count": len(recs)}

    # ---------- 采购入库 ----------
    def purchase_plan(self, sets=1, use_stock=True) -> dict:
        with self.lock:
            if not self.items:
                raise InventoryError("请先在核对清单导入物料表，再回来按这份 BOM 采购入库。")
            sv = to_num(sets, 0)
            if sv <= 0:
                return {"valid": False, "sets": sv, "use_stock": bool(use_stock),
                        "message": "套数不对：请输入这份 BOM 要做几套（大于 0 的数字）。",
                        "rows": [], "summary": {"tone": "warn", "text": "套数需大于 0"}}
            use = bool(use_stock)
            plan = plan_purchase(self.ledger, self.items, sv, use)
            rows = []
            total_need = 0
            n_buy = 0
            total_buy = 0
            for x in plan:
                need = to_num(x["need"])
                buy = to_num(x["buy"])
                total_need += need
                if buy:
                    n_buy += 1
                    total_buy += buy
                rows.append({
                    "key": x["key"], "name": x["name"], "value": x["value"], "spec": x["spec"],
                    "footprint": x["footprint"], "per_set": fmt_qty(x["per_set"]),
                    "need": fmt_qty(need), "before": fmt_qty(x["before"]),
                    "moq": fmt_qty(x["moq"]), "step": fmt_qty(x["step"]),
                    "buy": fmt_qty(buy) if buy else "—", "buy_raw": buy,
                    "after": fmt_qty(x["after"]), "row_cls": "buy" if buy else "",
                })
            n_free = len(plan) - n_buy
            if n_buy:
                summary = "共 %d 项 · 共需 %s 个 · 需采购 %d 项共 %s 个 · 库存已够或无需买的 %d 项不采购" % (
                    len(plan), fmt_qty(total_need), n_buy, fmt_qty(total_buy), n_free)
                tone = "warn"
            else:
                summary = "共 %d 项 · 共需 %s 个 · 库存已经够用，这次无需采购" % (len(plan), fmt_qty(total_need))
                tone = "ok"
            if not use:
                summary += "（按共需全量采购，未扣现有库存）"
            return {"valid": True, "sets": sv, "use_stock": use, "rows": rows,
                    "total_need": total_need, "n_buy": n_buy, "total_buy": total_buy,
                    "summary": {"tone": tone, "text": summary}}

    def purchase_confirm(self, sets=1, use_stock=True) -> dict:
        with self.lock:
            if not self.items:
                raise InventoryError("请先在核对清单导入物料表，再回来按这份 BOM 采购入库。")
            sv = to_num(sets, 0)
            if sv <= 0:
                raise InventoryError("套数不对：请填写这份 BOM 要做几套（大于 0 的数字）。")
            bom = os.path.basename(self.source_path) if self.source_path else "当前清单"
            lines = apply_purchase(self.ledger, self.items, sv, bom, bool(use_stock))
            save_ledger(self.ledger, self.ledger_path)
            self.ledger = load_ledger(self.ledger_path)
            bought_lines = [l for l in lines if l["buy"]]
            total_buy = sum(to_num(l["buy"]) for l in bought_lines)
            remaining_short = sum(1 for rec in self.ledger.get("items", []) if to_num(rec.get("stock", 0)) < 0)
            if bought_lines:
                msg = "已采购入库：%s × %s 套，%d 项共 %s 个" % (bom, fmt_qty(sv), len(bought_lines), fmt_qty(total_buy))
            else:
                msg = "库存已经够 %s × %s 套用，这次无需采购" % (bom, fmt_qty(sv))
            return {"inventory": self._snapshot_locked(), "message": msg,
                    "bought_count": len(bought_lines), "total_buy": total_buy,
                    "remaining_short": remaining_short}

    # ---------- 库存台账：编辑 / 删除 / 清空 ----------
    def ledger_update(self, key, stock, moq=None, step=None) -> dict:
        with self.lock:
            rec = ledger_index(self.ledger).get(str(key or ""))
            if rec is None:
                raise InventoryError("物料不在库存台账中，可能已被删除，请刷新后重试。")
            try:
                stock_v = float(str(stock).strip())
            except Exception:
                raise InventoryError("库存要填数字（可以是负数，表示欠料）。")
            if stock_v != stock_v or stock_v in (float("inf"), float("-inf")):
                raise InventoryError("库存要填数字（可以是负数，表示欠料）。")
            stock_v = int(stock_v) if float(stock_v).is_integer() else round(stock_v, 4)
            moq_v = None
            step_v = None
            if moq is not None and str(moq).strip() != "":
                try:
                    moq_v = int(float(str(moq).strip()))
                except Exception:
                    raise InventoryError("起订量要填大于 0 的整数。")
                if moq_v < 1:
                    raise InventoryError("起订量要填大于 0 的整数。")
            if step is not None and str(step).strip() != "":
                try:
                    step_v = int(float(str(step).strip()))
                except Exception:
                    raise InventoryError("递增量要填大于 0 的整数。")
                if step_v < 1:
                    raise InventoryError("递增量要填大于 0 的整数。")
            before = (to_num(rec.get("stock", 0)), int(to_num(rec.get("moq", 1)) or 1), int(to_num(rec.get("step", 1)) or 1))
            adjust_ledger_item(self.ledger, rec["key"], stock=stock_v, moq=moq_v, step=step_v)
            changed = before != (to_num(rec.get("stock", 0)), int(to_num(rec.get("moq", 1)) or 1), int(to_num(rec.get("step", 1)) or 1))
            if changed:
                save_ledger(self.ledger, self.ledger_path)
                self.ledger = load_ledger(self.ledger_path)
                msg = "已更新库存：%s" % short_item_label(rec)
            else:
                msg = "没有变化，库存保持原样"
            return {"inventory": self._snapshot_locked(), "changed": changed, "message": msg}

    def ledger_delete(self, key) -> dict:
        with self.lock:
            rec = ledger_index(self.ledger).get(str(key or ""))
            if rec is None:
                raise InventoryError("物料不在库存台账中，可能已被删除，请刷新后重试。")
            label = short_item_label(rec)
            self.ledger["items"] = [r for r in self.ledger.get("items", []) if r.get("key") != rec["key"]]
            self.ledger.setdefault("history", []).append({
                "time": now_str(), "type": "删除物料", "sets": 0, "bom": "",
                "note": "删除物料：%s（原库存 %s）" % (label, fmt_qty(rec.get("stock", 0))), "lines": []})
            save_ledger(self.ledger, self.ledger_path)
            self.ledger = load_ledger(self.ledger_path)
            return {"inventory": self._snapshot_locked(), "message": "已从库存台账删除：%s" % label}

    def ledger_clear(self) -> dict:
        with self.lock:
            if not self.ledger.get("items"):
                return {"inventory": self._snapshot_locked(), "message": "库存台账已经是空的", "changed": False}
            count = len(self.ledger.get("items", []))
            backup = {"items": [], "history": [], "updated": now_str(), "version": 1}
            save_ledger(backup, self.ledger_path)
            self.ledger = load_ledger(self.ledger_path)
            return {"inventory": self._snapshot_locked(),
                    "message": "已清空库存台账（共 %d 种物料）" % count, "changed": True}

    # ---------- 立创核验（后台任务） ----------
    def _lcsc_public(self, job: dict | None, include_state: bool = False) -> dict:
        if not job:
            return {"state": "idle", "phase": "idle", "message": "尚未发起立创核验", "done": True,
                    "error": None, "summary": "", "stats": None, "rows": []}
        out = {
            "state": job.get("state"), "phase": job.get("phase"),
            "message": job.get("message") or "", "done": bool(job.get("done")),
            "error": job.get("error"), "summary": job.get("summary") or "",
            "stats": job.get("stats"), "rows": job.get("rows") or [],
        }
        if include_state and job.get("state") in ("done", "error"):
            out["inventory"] = self._snapshot_locked()
        return out

    def lcsc_start(self) -> dict:
        with self.lock:
            if not self.items:
                raise InventoryError("还没有清单，请先导入物料表生成清单，再点「立创核验」。")
            job = self.lcsc_job
            if job and job.get("state") == "running":
                return {"job": self._lcsc_public(job)}
            job = {"state": "running", "phase": "auth", "message": "正在连接立创商城…",
                   "done": False, "error": None, "summary": "", "stats": None, "rows": [],
                   "result": None, "started": time.time()}
            self.lcsc_job = job
            th = threading.Thread(target=self._lcsc_worker, args=(job,), daemon=True)
            th.start()
            return {"job": self._lcsc_public(job)}

    def lcsc_status(self) -> dict:
        with self.lock:
            return {"job": self._lcsc_public(self.lcsc_job, include_state=True)}

    def _lcsc_worker(self, job: dict) -> None:
        def set_msg(msg, phase=None):
            job["message"] = msg
            if phase:
                job["phase"] = phase

        try:
            items = list(self.items)
            set_msg("正在检查立创商城授权…", "auth")
            auth = lcsc_load_auth(self.auth_path)
            if not (auth and lcsc_auth_valid(auth)):
                renewed = None
                if auth and auth.get("refresh_token"):
                    try:
                        renewed = lcsc_refresh(auth, self.auth_path)
                    except Exception:
                        renewed = None
                if renewed is None:
                    set_msg("已打开浏览器：请登录立创商城并点「同意授权」，授权完成后会自动继续核验…", "auth")
                    lcsc_oauth_login(self.auth_path)
                    set_msg("立创商城授权成功，正在核验元器件…", "verify")
                else:
                    set_msg("立创授权已自动续期，正在核验元器件…", "verify")
            else:
                set_msg("正在核验元器件…", "verify")
            try:
                results = lcsc_verify_items(items, self.auth_path, progress=lambda s: set_msg(s, "verify"))
            except LcscAuthError:
                set_msg("立创授权已失效，正在打开浏览器重新授权…", "auth")
                lcsc_oauth_login(self.auth_path)
                set_msg("重新授权成功，正在核验元器件…", "verify")
                results = lcsc_verify_items(items, self.auth_path, progress=lambda s: set_msg(s, "verify"))
            with self.lock:
                # 核验期间用户可能重新导入了别的 BOM：只按 key 应用到当前清单里仍存在的项
                stats = apply_lcsc_kinds(self.items, results)
                self._save_state()
                summary = "立创核验完成：已验证 %d 项" % stats["ok"]
                if stats["mismatch"]:
                    summary += "，型号不符 %d 项" % stats["mismatch"]
                if stats["local"]:
                    summary += "，本地命名 %d 项" % stats["local"]
                if stats["notfound"]:
                    summary += "，未找到 %d 项" % stats["notfound"]
                summary += "；已按器件类型命名 %d 项（名称列已更新）" % stats["named"]
                rows = []
                for it in self.items:
                    r = results.get(it.key) if isinstance(results, dict) else None
                    r = r if isinstance(r, dict) else {"status": "notfound", "note": "未核验"}
                    rows.append({
                        "no": it.order, "name": it.name, "spec": it.spec or it.value,
                        "status": r.get("status") or "notfound", "type": r.get("type") or "",
                        "code": r.get("code") or "", "model": r.get("model") or "",
                        "brand": r.get("brand") or "", "package": r.get("package") or "",
                        "moq": r.get("moq") or 0, "stock": r.get("stock") or "",
                        "url": r.get("url") or "", "source": r.get("source") or "",
                        "note": r.get("note") or "",
                    })
                job["stats"] = stats
                job["rows"] = rows
                job["summary"] = summary
                job["message"] = summary
                job["state"] = "done"
                job["phase"] = "done"
                job["done"] = True
        except LcscAuthError as exc:
            job["error"] = {"kind": "auth", "message": str(exc)}
        except LcscError as exc:
            job["error"] = {"kind": "lcsc", "message": str(exc)}
        except Exception as exc:
            traceback.print_exc()
            job["error"] = {"kind": "other", "message": "出错了：%s: %s" % (type(exc).__name__, exc)}
        finally:
            if job.get("error"):
                job["state"] = "error"
                job["phase"] = "error"
                job["message"] = "立创核验未完成：" + str((job.get("error") or {}).get("message") or "")
                job["done"] = True