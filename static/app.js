/* ==========================================================================
   PCB Copilot · AI PCB 本地工作台 — 前端应用
   零依赖原生 JS：状态管理 / Canvas 板图渲染 / SSE AI 副驾 / 嘉立创桥接
   ========================================================================== */
(() => {
  'use strict';

  // ========================================================================
  // 基础工具
  // ========================================================================
  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
  const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
  const MIL_TO_MM = 0.0254;
  const PI2 = Math.PI * 2;
  const FONT_MONO = '"Cascadia Mono", "Cascadia Code", Consolas, monospace';
  const FONT_SANS = '"Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI", sans-serif';
  const VIEWS = ['overview', 'board', 'review', 'bom', 'inventory', 'connect', 'settings'];
  const icon = (name, cls = 'ic') => `<svg class="${cls}"><use href="#i-${name}"/></svg>`;

  const fmtNum = (n, digits = 1) => {
    const v = Number(n);
    if (!isFinite(v)) return '—';
    return v.toFixed(digits).replace(/\.0+$/, '').replace(/(\.\d*?)0+$/, '$1');
  };
  const milToMm = (v, digits = 2) => fmtNum(Number(v || 0) * MIL_TO_MM, digits);
  const fmtTime = (ts) => {
    if (!ts) return '—';
    let d;
    if (typeof ts === 'number') d = new Date(ts < 1e12 ? ts * 1000 : ts);
    else d = new Date(ts);
    if (isNaN(d.getTime())) return String(ts);
    const now = new Date();
    const pad = (x) => String(x).padStart(2, '0');
    const hm = `${pad(d.getHours())}:${pad(d.getMinutes())}`;
    if (d.toDateString() === now.toDateString()) return `今天 ${hm}`;
    return `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${hm}`;
  };
  const urlHost = (u) => {
    try { return new URL(u).host; } catch (e) { return u ? u.replace(/^https?:\/\//, '').split('/')[0] : '自定义'; }
  };
  const unique = (arr) => Array.from(new Set(arr.filter(Boolean)));
  const COMP_KIND_LABELS = {
    connector: '连接器 / 接头', hole: '安装孔', ic: '芯片', qfp: '芯片', qfn: '芯片',
    led: 'LED', switch: '开关', crystal: '晶振', inductor: '电感',
  };
  const compKindLabel = (comp) => COMP_KIND_LABELS[comp?.kind] || '';

  // ---------- 网络配色 ----------
  const POWER_NET_COLORS = {
    GND: '#8fa3bf', AGND: '#8fa3bf', DGND: '#7c93b3', PGND: '#6f86a6', '-12V': '#a78bfa',
    '+12V': '#ff7a6b', '12V': '#ff7a6b', '+5V': '#ffb454', '5V': '#ffb454', VCC: '#ffcc66',
    VDD: '#ffcc66', '+3V3': '#ffd166', '3V3': '#ffd166', '+3.3V': '#ffd166', VBUS: '#f97316',
    VIN: '#fb923c', VBAT: '#f59e0b', VREF: '#c084fc', 'VCCIO': '#ffcc66',
  };
  const NET_FALLBACK = ['#5b9dff', '#2dd4bf', '#c084fc', '#f472b6', '#a3e635', '#38bdf8', '#fb7185', '#fbbf24', '#818cf8', '#34d399'];
  const hashStr = (s) => { let h = 0; for (let i = 0; i < s.length; i++) h = ((h << 5) - h + s.charCodeAt(i)) | 0; return Math.abs(h); };
  const netColor = (name, net) => {
    if (net && net.color) return net.color;
    const n = String(name || '');
    if (POWER_NET_COLORS[n]) return POWER_NET_COLORS[n];
    const up = n.toUpperCase();
    if (up.includes('GND')) return '#8fa3bf';
    if (/VCC|VDD|3V3|5V|12V|VIN|VBAT|VBUS|VREF/.test(up)) return '#ffd166';
    return NET_FALLBACK[hashStr(n) % NET_FALLBACK.length];
  };

  // ---------- 铺铜配色 / 图例 ----------
  const POUR_PALETTES = {
    1: ['#ff6b4a', '#ffa53d', '#ff5e8a', '#ff8b5c', '#f97316', '#fb7185', '#facc15', '#fb923c', '#ef4444', '#f59e0b'],
    2: ['#4b8bff', '#3ec7e8', '#7b7cff', '#4d9fff', '#38bdf8', '#818cf8', '#22d3ee', '#60a5fa', '#a78bfa', '#0ea5e9'],
    other: ['#22d3ee', '#34d399', '#a78bfa', '#f59e0b', '#f472b6'],
  };
  const hexToRgba = (hex, alpha) => {
    const h = String(hex || '').replace('#', '');
    const full = h.length === 3 ? h.split('').map((c) => c + c).join('') : h;
    if (!/^[0-9a-fA-F]{6}$/.test(full)) return `rgba(148,163,184,${alpha})`;
    const n = parseInt(full, 16);
    return `rgba(${(n >> 16) & 255},${(n >> 8) & 255},${n & 255},${alpha})`;
  };
  const pourLayerLabel = (layer) => {
    const id = Number(layer);
    if (id === 1) return '顶层';
    if (id === 2) return '底层';
    if (id >= 15) return `内层 ${id - 14}`;
    return `层 ${id}`;
  };
  const pourColor = (layer, idx) => {
    const id = Number(layer);
    const pal = POUR_PALETTES[id] || POUR_PALETTES.other;
    return pal[((idx % pal.length) + pal.length) % pal.length];
  };
  const pourBlocksOf = (snap) => {
    const blocks = [];
    const seqByLayer = new Map();
    for (const p of (snap?.pours || [])) {
      const fills = Array.isArray(p.fills) ? p.fills : [];
      const layer = Number(p.layer || 1);
      for (const f of fills) {
        if (!f || !Array.isArray(f.rings) || !f.rings.length) continue;
        const idx = seqByLayer.get(layer) || 0;
        seqByLayer.set(layer, idx + 1);
        blocks.push({
          layer, idx, color: pourColor(layer, idx),
          key: `${layer}:${idx}`,
          net: p.net || '', pourName: p.name || '', pourId: p.id || '',
          fillId: f.id || '', area: Number(f.area_mm2 || 0),
          fillCount: fills.length,
          source: p.source || (p.fill_method === 'fill' ? 'fill' : 'pour'),
        });
      }
    }
    blocks.sort((a, b) => (a.layer - b.layer) || (a.idx - b.idx));
    return blocks;
  };

  // ========================================================================
  // 全局状态
  // ========================================================================
  const S = {
    app: null,
    providers: [],
    settings: null,
    board: { snapshot: null, state: {} },
    inventory: null,
    jlc: { installed: false, sessions: [], attached_session: null, connected: false, recent_projects: [], version: '', exe_path: '', mcp: null, easyeda_skill: null, allow_ai_writes: true },
    view: 'overview',
    viewer: null,
    schViewer: null,
    ui: {
      docs: null,
      docsLoading: false,
      docsSeq: 0,
      schSheet: '',
      schSeq: 0,
      schMode: 'pcb',
      schCollapsed: false,
      changes: { byId: {}, order: [] },
      changeBusy: {},
      mcpBusy: false,
      launching: false,
      skillBusy: false,
      syncing: false,
      sendingSettings: false,
      chat: [],
      chatProjectKey: null,
      chatPersistTimer: null,
      chatLoadSeq: 0,
      streaming: false,
      abort: null,
      balance: { state: 'idle', loading: false, data: null, error: null, ts: 0 },
      balanceWarned: false,
      msgSeq: 0,
      toolSeq: 0,
      thinkOpen: {},
      netQuery: '',
      layers: { 1: true, 2: true, silk: true, outline: true, drc: true },
      hiddenPours: {},
      constraint: { loaded: false, loading: false, text: '', saved_text: '', is_custom: false, sections: [], builtin_chars: 0, total_chars: 0, busy: false, aiBusy: false, aiInstruction: '', aiNotice: '', aiError: '', error: '' },
      selectedViolationId: null,
      bomQuery: '',
      bomFilter: 'all',
      invTab: 'checklist',
      invQuery: '',
      invFilter: 'all',
      invSort: { field: '', asc: true },
      invLedgerQuery: '',
      invBusy: {},
      invNotice: null,
      invImport: null,
      invUsage: null,
      invUsageSeq: 0,
      invPurchase: null,
      invPurchaseSeq: 0,
      invEdit: null,
      invHistory: null,
      invLcsc: null,
      invConfirm: null,
      invPlanTimer: null,
      lastDrCRefresh: 0,
      sd: null,
      modal: null,
      projects: [],
      projectOpening: false,
      projectPicking: false,
      connectAiTest: null,
      dragged: false,
      toolRefreshTimer: null,
      syncPromise: null,
    },
  };

  const getSnap = () => S.board.snapshot;
  const getState = () => S.board.state || {};
  const getComp = (des) => {
    const d = String(des || '').trim().toUpperCase();
    if (!d) return null;
    return (getSnap()?.components || []).find((c) => String(c.designator || '').toUpperCase() === d) || null;
  };
  const getNet = (name) => (getSnap()?.nets || []).find((n) => n.name === name) || null;

  // 给所有网络补齐颜色（就地写回快照，供侧栏 / 画布 / 检查条共用）
  const ensureNetColors = (snap) => {
    if (!snap) return;
    const nets = snap.nets || [];
    nets.forEach((n, i) => {
      if (!n.color) n.color = netColor(n.name, n) || NET_FALLBACK[i % NET_FALLBACK.length];
    });
    (snap.components || []).forEach((c) => {
      (c.pads || []).forEach((p) => {
        if (!p.net) return;
        const net = nets.find((n) => n.name === p.net);
        p._color = net ? net.color : netColor(p.net);
      });
    });
    const drc = snap.drc || {};
    (drc.violations || []).forEach((v, i) => { if (!v.id) v.id = `drc-${i}`; });
    if (!snap.bounds) {
      const b = { minX: 0, minY: 0, maxX: 1000, maxY: 800 };
      snap.bounds = { minX: 0, minY: 0, maxX: b.maxX, maxY: b.maxY, w: b.maxX, h: b.maxY };
    }
  };

  const sourceInfo = (snap = getSnap(), state = getState()) => {
    if (!snap) return { text: '未载入', cls: 'demo' };
    if (snap.source === 'demo') return { text: '合成演示板', cls: 'demo' };
    if (snap.source === 'local' || snap.offline) {
      const fmt = String(snap.local_format || '').toUpperCase();
      return { text: `本地工程 · ${fmt ? fmt + ' ' : ''}离线只读`, cls: 'jlc' };
    }
    if (state.stale) return { text: '上次同步缓存', cls: 'cache' };
    return { text: '嘉立创实时同步', cls: 'jlc' };
  };
  const isLocalSnapshot = (snap = getSnap()) => !!(snap && (snap.source === 'local' || snap.offline));
  const providerById = (id) => S.providers.find((p) => p.id === id) || { id, label: id || '自定义', base_url: '', models: [], accent: '#94a3b8', hint: '' };

  // ========================================================================
  // API / Toast / Markdown
  // ========================================================================
  async function apiGet(url) {
    const resp = await fetch(url, { cache: 'no-store' });
    let data = null;
    try { data = await resp.json(); } catch (e) { data = null; }
    if (!resp.ok) throw new Error((data && data.error && data.error.message) || `请求失败（HTTP ${resp.status}）`);
    return data || {};
  }
  async function apiPost(url, body = {}) {
    const resp = await fetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body || {}),
    });
    let data = null;
    try { data = await resp.json(); } catch (e) { data = null; }
    if (!resp.ok) {
      const err = new Error((data && data.error && data.error.message) || `请求失败（HTTP ${resp.status}）`);
      err.payload = data;
      throw err;
    }
    return data || {};
  }

  function toast(message, type = 'info', ms = 3600) {
    const root = $('#toastRoot');
    if (!root) return;
    const ico = { success: 'check', error: 'alert', warn: 'alert', info: 'info' }[type] || 'info';
    const el = document.createElement('div');
    el.className = `toast ${type}`;
    el.innerHTML = `${icon(ico)}<span>${esc(message)}</span>`;
    root.appendChild(el);
    setTimeout(() => { el.classList.add('leaving'); setTimeout(() => el.remove(), 230); }, ms);
  }

  /** 极简 Markdown → 安全 HTML（全部内容先转义，支持标题 / 粗体 / 行内代码 / 列表 / 表格 / 引用 / 代码块） */
  function md(src) {
    let text = String(src ?? '').replace(/\r\n/g, '\n');
    const codeBlocks = [];
    text = text.replace(/```([\w+#.-]*)[ \t]*\n?([\s\S]*?)```/g, (m, lang, code) => {
      const i = codeBlocks.length;
      codeBlocks.push(`<pre class="code"><code>${esc(code.replace(/\n$/, ''))}</code></pre>`);
      return `\u0000CB${i}\u0000`;
    });
    const lines = text.split('\n');
    const out = [];
    let para = [];
    let list = null;
    const inline = (s) => esc(s)
      .replace(/`([^`\n]+)`/g, '<code class="inline">$1</code>')
      .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
      .replace(/(^|[^*])\*([^*\n]+)\*/g, '$1<em>$2</em>');
    const flushPara = () => { if (para.length) { out.push(`<p>${inline(para.join('\n')).replace(/\n/g, '<br>')}</p>`); para = []; } };
    const closeList = () => { if (list) { out.push(list.type === 'ul' ? '</ul>' : '</ol>'); list = null; } };
    const parseRow = (r) => r.trim().replace(/^\|/, '').replace(/\|$/, '').split('|').map((c) => c.trim());
    const isTableRow = (l) => /^\s*\|.*\|\s*$/.test(l);
    const isTableSep = (l) => /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)+\|?\s*$/.test(l);
    let i = 0;
    while (i < lines.length) {
      const line = lines[i];
      if (/^\s*\u0000CB\d+\u0000\s*$/.test(line)) { flushPara(); closeList(); out.push(line.trim()); i++; continue; }
      if (!line.trim()) { flushPara(); closeList(); i++; continue; }
      if (isTableRow(line) && i + 1 < lines.length && isTableSep(lines[i + 1])) {
        flushPara(); closeList();
        const head = parseRow(line);
        i += 2;
        const rows = [];
        while (i < lines.length && isTableRow(lines[i])) { rows.push(parseRow(lines[i])); i++; }
        out.push(`<div class="md-table-wrap"><table><thead><tr>${head.map((c) => `<th>${inline(c)}</th>`).join('')}</tr></thead><tbody>${rows.map((r) => `<tr>${head.map((_, ci) => `<td>${inline(r[ci] ?? '')}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`);
        continue;
      }
      let m;
      if ((m = line.match(/^\s*(#{1,4})\s+(.*)$/))) {
        flushPara(); closeList();
        const lvl = Math.min(4, m[1].length + 2);
        out.push(`<h${lvl}>${inline(m[2])}</h${lvl}>`); i++; continue;
      }
      if (/^\s*(-{3,}|\*{3,}|_{3,})\s*$/.test(line)) { flushPara(); closeList(); out.push('<hr>'); i++; continue; }
      if (/^\s*>\s?/.test(line)) {
        flushPara(); closeList();
        const q = [];
        while (i < lines.length && /^\s*>\s?/.test(lines[i])) { q.push(lines[i].replace(/^\s*>\s?/, '')); i++; }
        out.push(`<blockquote>${inline(q.join('\n')).replace(/\n/g, '<br>')}</blockquote>`); continue;
      }
      if ((m = line.match(/^\s*[-*+]\s+(.*)$/))) {
        flushPara();
        if (!list || list.type !== 'ul') { closeList(); out.push('<ul>'); list = { type: 'ul' }; }
        out.push(`<li>${inline(m[1])}</li>`); i++; continue;
      }
      if ((m = line.match(/^\s*(\d+)[.)]\s+(.*)$/))) {
        flushPara();
        if (!list || list.type !== 'ol') { closeList(); out.push('<ol>'); list = { type: 'ol' }; }
        out.push(`<li>${inline(m[2])}</li>`); i++; continue;
      }
      if (list) closeList();
      para.push(line.trim()); i++;
    }
    flushPara(); closeList();
    return out.join('\n').replace(/\u0000CB(\d+)\u0000/g, (m, idx) => codeBlocks[Number(idx)] || '');
  }

  // ========================================================================
  // Canvas 板图查看器
  // ========================================================================
  class BoardViewer {
    constructor(canvas, wrap) {
      this.canvas = canvas;
      this.wrap = wrap;
      this.ctx = canvas.getContext('2d');
      this.snap = null;
      this.state = {};
      this.layers = S.ui.layers;
      this.cssW = 0; this.cssH = 0; this.dpr = 1;
      this.view = { s: 1, ox: 0, oy: 0, fit: 1 };
      this._fitted = false;
      this.hover = null;
      this.drag = null;
      this.pulse = null;
      this._animToken = 0;
      this._raf = 0; this._rafPulse = 0; this._rafDraw = 0; this._rafHover = 0;
      this._markers = [];
      this.onSelect = () => {};
      this.onViolation = () => {};
      this.onHover = () => {};
      this.onViewChange = () => {};
      this._bind();
      try {
        this.ro = new ResizeObserver(() => this.resize());
        this.ro.observe(wrap);
      } catch (e) { /* ignore */ }
    }

    // ---------- 快照 / 尺寸 ----------
    setSnapshot(snap, { fit = false } = {}) {
      this.snap = snap;
      ensureNetColors(snap);
      this.hover = null;
      this.pulse = null;
      cancelAnimationFrame(this._rafPulse);
      if (fit) {
        this._fitted = false;
        if (this.cssW > 0) this.fit(false);
      } else if (this.cssW > 0) {
        if (!this._fitted) this.fit(false); else this.draw();
      }
    }

    onShow() {
      this.resize();
      if (!this._fitted) this.fit(false);
      else { this.draw(); this._updateHud(); }
    }

    resize() {
      const cw = this.wrap.clientWidth, ch = this.wrap.clientHeight;
      if (cw < 10 || ch < 10) return;
      if (cw === this.cssW && ch === this.cssH) return;
      const oldW = this.cssW, oldH = this.cssH;
      this.cssW = cw; this.cssH = ch;
      this.dpr = Math.min(window.devicePixelRatio || 1, 2);
      this.canvas.width = Math.round(cw * this.dpr);
      this.canvas.height = Math.round(ch * this.dpr);
      if (!this._fitted) { if (this.snap) this.fit(false); }
      else {
        this.view.ox += (cw - oldW) / 2;
        this.view.oy += (ch - oldH) / 2;
        this.draw(); this._updateHud();
      }
    }

    fit(animate = false) {
      if (!this.snap || this.cssW < 10 || this.cssH < 10) return;
      const b = this.snap.bounds || { minX: 0, minY: 0, w: 1000, h: 800 };
      const bw = Math.max(b.w || 1, 1), bh = Math.max(b.h || 1, 1);
      const pad = Math.min(64, Math.max(24, Math.min(this.cssW, this.cssH) * 0.09));
      const s = Math.max(0.0005, Math.min((this.cssW - pad * 2) / bw, (this.cssH - pad * 2) / bh));
      const ox = (this.cssW - bw * s) / 2 - (b.minX || 0) * s;
      const oy = (this.cssH - bh * s) / 2 - (b.minY || 0) * s;
      this.view.fit = s;
      if (animate) this._animateTo(s, ox, oy, 320);
      else {
        this._cancelAnim();
        this.view.s = s; this.view.ox = ox; this.view.oy = oy;
        this._fitted = true;
        this.draw(); this._updateHud();
      }
    }

    _cancelAnim() { this._animToken++; cancelAnimationFrame(this._raf); }

    _animateTo(s, ox, oy, ms = 380, done) {
      this._cancelAnim();
      const token = this._animToken;
      const from = { ...this.view };
      const t0 = performance.now();
      const step = (now) => {
        if (token !== this._animToken) return;
        const t = Math.min(1, (now - t0) / ms);
        const e = 1 - Math.pow(1 - t, 3);
        this.view.s = from.s + (s - from.s) * e;
        this.view.ox = from.ox + (ox - from.ox) * e;
        this.view.oy = from.oy + (oy - from.oy) * e;
        this._fitted = true;
        this.draw();
        if (t < 1) this._raf = requestAnimationFrame(step);
        else { this._updateHud(); if (done) done(); }
      };
      this._raf = requestAnimationFrame(step);
    }

    zoomAt(px, py, factor) {
      if (!this.snap) return;
      const wx = (px - this.view.ox) / this.view.s, wy = (py - this.view.oy) / this.view.s;
      const ns = clamp(this.view.s * factor, this.view.fit * 0.35, this.view.fit * 22);
      this._cancelAnim();
      this.view.s = ns;
      this.view.ox = px - wx * ns;
      this.view.oy = py - wy * ns;
      this._fitted = true;
      this.draw(); this._updateHud();
    }

    zoomBy(factor) { this.zoomAt(this.cssW / 2, this.cssH / 2, factor); }

    worldToScreen(x, y) { return [x * this.view.s + this.view.ox, y * this.view.s + this.view.oy]; }
    screenToWorld(px, py) { return [(px - this.view.ox) / this.view.s, (py - this.view.oy) / this.view.s]; }

    // ---------- 聚焦 / 飞行 ----------
    flyToComp(des, { pulse = true } = {}) {
      const c = getComp(des);
      if (!c || this.cssW < 10) return;
      const bb = this.compBBox(c);
      const fit = this.view.fit;
      const bySize = Math.min((this.cssW * 0.62) / Math.max(bb.w, 40), (this.cssH * 0.6) / Math.max(bb.h, 40));
      const targetS = Math.max(fit * 1.25, Math.min(fit * 2.15, bySize));
      const ns = Math.max(this.view.s, targetS);
      const ox = this.cssW / 2 - bb.cx * ns;
      const oy = this.cssH / 2 - bb.cy * ns;
      this._animateTo(ns, ox, oy, 420, () => {
        if (pulse) this._startPulse(bb.cx, bb.cy, Math.max(bb.w, bb.h));
      });
    }

    flyToPoint(wx, wy, { scale = 2.1, pulse = true, pulseR = 140 } = {}) {
      if (!isFinite(wx) || !isFinite(wy) || this.cssW < 10) return;
      const ns = Math.max(this.view.s, this.view.fit * scale);
      this._animateTo(ns, this.cssW / 2 - wx * ns, this.cssH / 2 - wy * ns, 380, () => {
        if (pulse) this._startPulse(wx, wy, pulseR);
      });
    }

    /** 把待确认变更的「起点 → 目标」一起框进视野（用于 move 预览） */
    flyToPreview(pv) {
      if (!this.snap || !pv || !pv.before || !pv.after || this.cssW < 10) return;
      const srcComp = (this.snap.components || []).find((c) => c.designator === pv.designator);
      const bb = srcComp ? this.compBBox(srcComp) : { w: 1200, h: 800 };
      const pad = Math.max(bb.w, bb.h) * 0.55 + 120;
      const x1 = Number(pv.before.x_mm) / MIL_TO_MM, y1 = Number(pv.before.y_mm) / MIL_TO_MM;
      const x2 = Number(pv.after.x_mm) / MIL_TO_MM, y2 = Number(pv.after.y_mm) / MIL_TO_MM;
      if (![x1, y1, x2, y2].every((v) => isFinite(v))) return;
      const minx = Math.min(x1, x2) - bb.w / 2 - pad, maxx = Math.max(x1, x2) + bb.w / 2 + pad;
      const miny = Math.min(y1, y2) - bb.h / 2 - pad - 180, maxy = Math.max(y1, y2) + bb.h / 2 + pad + 120;
      const bw = Math.max(maxx - minx, 1), bh = Math.max(maxy - miny, 1);
      const edge = Math.min(40, Math.max(18, Math.min(this.cssW, this.cssH) * 0.06));
      const fit = this.view.fit || 1;
      const ns = clamp(Math.min((this.cssW - edge * 2) / bw, (this.cssH - edge * 2) / bh), fit * 0.9, fit * 2.0);
      const cx = (x1 + x2) / 2, cy = (y1 + y2) / 2;
      this._animateTo(ns, this.cssW / 2 - cx * ns, this.cssH / 2 - cy * ns, 420, () => {
        this._startPulse(x2, y2, Math.max(bb.w, bb.h) * 0.8);
      });
    }

    /** 把待确认的走线/铺铜/过孔变更（before → after）框进视野 */
    flyToPrimitivePreview(pv) {
      if (!this.snap || !pv || this.cssW < 10) return;
      const states = [pv.before, pv.after].filter(Boolean);
      if (!states.length) return;
      let minx = Infinity, miny = Infinity, maxx = -Infinity, maxy = -Infinity;
      const addPt = (xmm, ymm, pad = 0) => {
        const x = Number(xmm) / MIL_TO_MM, y = Number(ymm) / MIL_TO_MM;
        if (!Number.isFinite(x) || !Number.isFinite(y)) return;
        minx = Math.min(minx, x - pad); maxx = Math.max(maxx, x + pad);
        miny = Math.min(miny, y - pad); maxy = Math.max(maxy, y + pad);
      };
      for (const st of states) {
        if (st.x1_mm !== undefined && st.x1_mm !== null) {
          const pad = Math.max((Number(st.width_mm) || 0) / MIL_TO_MM / 2, 4) + 30;
          addPt(st.x1_mm, st.y1_mm, pad); addPt(st.x2_mm, st.y2_mm, pad);
        } else if (st.x_mm !== undefined && st.x_mm !== null && st.y_mm !== undefined && st.y_mm !== null) {
          const pad = Math.max((Number(st.diameter_mm) || 0.6) / 2 / MIL_TO_MM, 4) + 35;
          addPt(st.x_mm, st.y_mm, pad);
        } else if (Array.isArray(st.rings_mm)) {
          for (const ring of st.rings_mm) for (const pt of (ring || [])) addPt(pt[0], pt[1], 35);
        }
      }
      if (![minx, miny, maxx, maxy].every(Number.isFinite)) return;
      const bw = Math.max(maxx - minx, 600), bh = Math.max(maxy - miny, 500);
      const edge = Math.min(50, Math.max(20, Math.min(this.cssW, this.cssH) * 0.07));
      const fit = this.view.fit || 1;
      const ns = clamp(Math.min((this.cssW - edge * 2) / bw, (this.cssH - edge * 2) / bh), fit * 0.85, fit * 2.1);
      const cx = (minx + maxx) / 2, cy = (miny + maxy) / 2;
      this._animateTo(ns, this.cssW / 2 - cx * ns, this.cssH / 2 - cy * ns, 420, () => {
        this._startPulse(cx, cy, Math.max(bw, bh) * 0.42);
      });
    }

    _drawPrimitivePreview(ctx, pv, view) {
      const { sx, sy, s, now } = view;
      const W = this.cssW, H = this.cssH;
      const target = pv.target_type;
      const before = pv.before, after = pv.after;
      const mm2px = (x, y) => [sx(Number(x) / MIL_TO_MM), sy(Number(y) / MIL_TO_MM)];
      const drawLabel = (text, cx, cy) => {
        ctx.save();
        ctx.font = `600 10.5px ${FONT_MONO}`;
        const tw = ctx.measureText(text).width + 14;
        const lx = clamp(cx - tw / 2, 6, W - tw - 6);
        const ly = clamp(cy, 6, H - 24);
        ctx.fillStyle = 'rgba(5,24,26,0.94)';
        ctx.beginPath(); ctx.roundRect(lx, ly, tw, 20, 5); ctx.fill();
        ctx.strokeStyle = 'rgba(45,212,191,0.85)'; ctx.lineWidth = 1.1;
        ctx.shadowColor = 'rgba(45,212,191,0.45)'; ctx.shadowBlur = 10; ctx.stroke();
        ctx.shadowBlur = 0;
        ctx.fillStyle = '#a7f3e4'; ctx.textBaseline = 'middle';
        ctx.fillText(text, lx + 7, ly + 10.5);
        ctx.restore();
      };
      ctx.save();
      ctx.lineCap = 'round'; ctx.lineJoin = 'round';
      if (target === 'track') {
        const drawT = (st, stroke, fill, dashed, glow) => {
          if (!st) return null;
          const [x1, y1] = mm2px(st.x1_mm, st.y1_mm);
          const [x2, y2] = mm2px(st.x2_mm, st.y2_mm);
          if (![x1, y1, x2, y2].every(Number.isFinite)) return null;
          ctx.save();
          ctx.strokeStyle = stroke; ctx.fillStyle = fill;
          ctx.lineWidth = Math.max(2.2, (Number(st.width_mm || 0.25) / MIL_TO_MM) * s + (dashed ? 0 : 1.8));
          if (dashed) ctx.setLineDash([7, 5]);
          if (glow) { ctx.shadowColor = 'rgba(45,212,191,0.7)'; ctx.shadowBlur = 12; }
          ctx.beginPath(); ctx.moveTo(x1, y1); ctx.lineTo(x2, y2); ctx.stroke();
          if (!dashed) {
            ctx.setLineDash([]); ctx.shadowBlur = 0;
            for (const [px, py] of [[x1, y1], [x2, y2]]) {
              ctx.beginPath(); ctx.arc(px, py, 4.2, 0, Math.PI * 2); ctx.fill();
            }
          }
          ctx.restore();
          return [x1, y1, x2, y2];
        };
        drawT(before, 'rgba(255,255,255,0.55)', 'rgba(255,255,255,0.75)', true, false);
        const pts = drawT(after, 'rgba(45,212,191,0.95)', 'rgba(45,212,191,1)', false, true);
        const ref = pts || (before ? mm2px(before.x1_mm, before.y1_mm).concat(mm2px(before.x2_mm, before.y2_mm)) : null);
        if (ref && ref.every(Number.isFinite)) {
          const text = pv.action === 'add_track' ? '待确认：新增走线' : pv.action === 'delete_track' ? '待确认：删除走线' : '待确认：修改走线';
          drawLabel(text, (ref[0] + ref[2]) / 2, Math.min(ref[1], ref[3]) - 30);
        }
      } else if (target === 'via') {
        const drawV = (st, stroke, fill, dashed, glow) => {
          if (!st) return null;
          const [px, py] = mm2px(st.x_mm, st.y_mm);
          if (![px, py].every(Number.isFinite)) return null;
          const r = Math.max((Number(st.diameter_mm || 0.6) / 2 / MIL_TO_MM) * s, 6);
          const hr = Math.max((Number(st.hole_mm || 0.3) / 2 / MIL_TO_MM) * s, 2.5);
          ctx.save();
          if (dashed) ctx.setLineDash([5, 4]);
          if (glow) { ctx.shadowColor = 'rgba(45,212,191,0.7)'; ctx.shadowBlur = 12; }
          ctx.beginPath(); ctx.arc(px, py, r, 0, Math.PI * 2);
          ctx.fillStyle = fill; ctx.fill();
          ctx.strokeStyle = stroke; ctx.lineWidth = 2; ctx.stroke();
          ctx.setLineDash([]); ctx.shadowBlur = 0;
          ctx.beginPath(); ctx.arc(px, py, hr, 0, Math.PI * 2);
          ctx.fillStyle = 'rgba(5,18,26,0.85)'; ctx.fill();
          ctx.strokeStyle = stroke; ctx.lineWidth = 1.2; ctx.stroke();
          ctx.restore();
          return [px, py];
        };
        drawV(before, 'rgba(255,255,255,0.65)', 'rgba(255,255,255,0.08)', true, false);
        const pt = drawV(after, 'rgba(45,212,191,0.95)', 'rgba(45,212,191,0.32)', false, true);
        const ref = pt || (before ? mm2px(before.x_mm, before.y_mm) : null);
        if (ref && ref.every(Number.isFinite)) {
          const text = pv.action === 'add_via' ? '待确认：新增过孔' : pv.action === 'delete_via' ? '待确认：删除过孔' : '待确认：修改过孔';
          drawLabel(text, ref[0], ref[1] - 32);
        }
      } else if (target === 'pour') {
        const drawRings = (st, fill, stroke, dashed, glow) => {
          if (!st || !Array.isArray(st.rings_mm) || !st.rings_mm.length) return null;
          let minx = Infinity, miny = Infinity, maxx = -Infinity, maxy = -Infinity;
          ctx.save();
          ctx.beginPath();
          for (const ring of st.rings_mm) {
            const pts = (ring || []).map(([x, y]) => mm2px(x, y)).filter(([x, y]) => Number.isFinite(x) && Number.isFinite(y));
            if (!pts.length) continue;
            pts.forEach(([px, py], i) => {
              if (i === 0) ctx.moveTo(px, py); else ctx.lineTo(px, py);
              minx = Math.min(minx, px); maxx = Math.max(maxx, px);
              miny = Math.min(miny, py); maxy = Math.max(maxy, py);
            });
            ctx.closePath();
          }
          if (!Number.isFinite(minx)) { ctx.restore(); return null; }
          ctx.fillStyle = fill; ctx.fill('evenodd');
          ctx.strokeStyle = stroke; ctx.lineWidth = 2;
          if (dashed) ctx.setLineDash([8, 5]);
          if (glow) { ctx.shadowColor = 'rgba(45,212,191,0.65)'; ctx.shadowBlur = 12; }
          ctx.stroke();
          ctx.restore();
          return { cx: (minx + maxx) / 2, cy: miny };
        };
        drawRings(before, 'rgba(255,255,255,0.06)', 'rgba(255,255,255,0.55)', true, false);
        const box = drawRings(after, 'rgba(45,212,191,0.14)', 'rgba(45,212,191,0.95)', false, true);
        const ref = box || (before && before.rings_mm && before.rings_mm[0] && before.rings_mm[0][0] ? (() => {
          const [px, py] = mm2px(before.rings_mm[0][0][0], before.rings_mm[0][0][1]);
          return { cx: px, cy: py };
        })() : null);
        if (ref) {
          const text = pv.action === 'add_pour' ? '待确认：新增铺铜' : pv.action === 'delete_pour' ? '待确认：删除铺铜' : '待确认：修改铺铜';
          drawLabel(text, ref.cx, ref.cy - 30);
        }
      }
      ctx.restore();
    }

    _startPulse(x, y, rWorld) {
      this.pulse = { x, y, r: Math.max(50, rWorld * 0.55), t0: performance.now() + 140 };
      cancelAnimationFrame(this._rafPulse);
      const loop = () => {
        if (!this.pulse) return;
        this.draw();
        if (this.pulse) this._rafPulse = requestAnimationFrame(loop);
      };
      this._rafPulse = requestAnimationFrame(loop);
    }

    // ---------- 几何 ----------
    compBBox(comp) {
      if (comp.body && comp.body.w > 0 && comp.body.h > 0) {
        return {
          cx: Number.isFinite(comp.body.cx) ? comp.body.cx : comp.x,
          cy: Number.isFinite(comp.body.cy) ? comp.body.cy : comp.y,
          w: comp.body.w,
          h: comp.body.h,
        };
      }
      const pads = comp.pads || [];
      if (!pads.length) return { cx: comp.x || 0, cy: comp.y || 0, w: 80, h: 80 };
      let minx = Infinity, miny = Infinity, maxx = -Infinity, maxy = -Infinity;
      for (const p of pads) {
        const r = ((p.rotation || 0) % 180) * Math.PI / 180;
        const c = Math.abs(Math.cos(r)), sn = Math.abs(Math.sin(r));
        const hw = (c * (p.w || 10) + sn * (p.h || 10)) / 2;
        const hh = (sn * (p.w || 10) + c * (p.h || 10)) / 2;
        minx = Math.min(minx, p.x - hw); maxx = Math.max(maxx, p.x + hw);
        miny = Math.min(miny, p.y - hh); maxy = Math.max(maxy, p.y + hh);
      }
      const w = Math.max(maxx - minx, 30), h = Math.max(maxy - miny, 30);
      const m = Math.max(8, Math.max(w, h) * 0.07);
      return { cx: (minx + maxx) / 2, cy: (miny + maxy) / 2, w: w + m * 2, h: h + m * 2 };
    }

    compHasNet(comp, net) {
      if (!net) return true;
      return (comp.pads || []).some((p) => p.net === net);
    }

    _outlinePath() {
      const p = new Path2D();
      const snap = this.snap, { s, ox, oy } = this.view;
      let any = false;
      for (const o of snap.outline || []) {
        if (o.type === 'rect') {
          const x = ox + o.x * s, y = oy + o.y * s, w = Math.max(o.w * s, 1), h = Math.max(o.h * s, 1);
          const r = Math.max(0, Math.min((o.r || 0) * s, Math.min(w, h) / 2));
          if (r > 0.5) p.roundRect(x, y, w, h, r); else p.rect(x, y, w, h);
          any = true;
        } else if (o.type === 'poly' && o.points && o.points.length > 2) {
          p.moveTo(ox + o.points[0][0] * s, oy + o.points[0][1] * s);
          for (let k = 1; k < o.points.length; k++) p.lineTo(ox + o.points[k][0] * s, oy + o.points[k][1] * s);
          p.closePath(); any = true;
        } else if (o.type === 'circle') {
          const cx = ox + o.cx * s, cy = oy + o.cy * s, r = Math.max(o.r * s, 1);
          p.moveTo(cx + r, cy); p.arc(cx, cy, r, 0, PI2); any = true;
        }
      }
      if (!any) {
        const b = snap.bounds || { minX: 0, minY: 0, w: 1000, h: 800 };
        p.roundRect(ox + b.minX * s, oy + b.minY * s, b.w * s, b.h * s, 8);
      }
      return p;
    }

    // ---------- 铺铜绘制 ----------
    _pourPath(rings) {
      const p = new Path2D(), { s, ox, oy } = this.view;
      for (const ring of rings || []) {
        if (!Array.isArray(ring) || ring.length < 2) continue;
        p.moveTo(ox + ring[0][0] * s, oy + ring[0][1] * s);
        for (let i = 1; i < ring.length; i++) p.lineTo(ox + ring[i][0] * s, oy + ring[i][1] * s);
        p.closePath();
      }
      return p;
    }

    _drawPours(ctx, snap, hiNet, L) {
      this._pourLabels = [];
      const pours = (snap.pours || []).filter((p) => p && Array.isArray(p.fills) && p.fills.some((f) => f && Array.isArray(f.rings) && f.rings.length));
      if (!pours.length) return;
      const { s } = this.view;
      const outline = this._outlinePath();
      const seqByLayer = new Map();
      const sorted = pours.slice().sort((a, b) => Number(b.layer || 1) - Number(a.layer || 1));
      ctx.save();
      ctx.clip(outline);
      // 底层先画、顶层后画：顶层铜皮会压住底层，隐藏顶层即可单独看底层
      const hiddenPours = S.ui.hiddenPours || {};
      for (const p of sorted) {
        const layer = Number(p.layer || 1);
        if (L[String(layer)] === false) continue;
        const onHi = !hiNet || p.net === hiNet;
        const baseColor = layer === 1 ? '#ff8f6e' : layer === 2 ? '#7fb0ff' : (this._layerColor(layer) || '#22d3ee');
        const startBlock = seqByLayer.get(layer) || 0;
        let visCount = 0, visCursor = startBlock;
        for (const f0 of (p.fills || [])) {
          if (!f0 || !Array.isArray(f0.rings) || !f0.rings.length) continue;
          if (!hiddenPours[`${layer}:${visCursor}`]) visCount += 1;
          visCursor += 1;
        }
        const zoneVisible = visCount > 0;
        // 铺铜边框（分铜区范围）：虚线；实际填充之外的区域就是未铺铜/避让区
        if (zoneVisible && Array.isArray(p.zone_rings) && p.zone_rings.length) {
          const zp = this._pourPath(p.zone_rings);
          ctx.save();
          ctx.globalAlpha = onHi ? 0.5 : 0.1;
          ctx.strokeStyle = baseColor;
          ctx.lineWidth = 1;
          ctx.setLineDash([5, 4]);
          ctx.stroke(zp);
          ctx.restore();
        }
        let keyCursor = startBlock;
        for (const f of (p.fills || [])) {
          if (!f || !Array.isArray(f.rings) || !f.rings.length) continue;
          const blockIdx = keyCursor;
          keyCursor += 1;
          seqByLayer.set(layer, keyCursor);
          if (hiddenPours[`${layer}:${blockIdx}`]) continue;
          const color = pourColor(layer, blockIdx);
          const path = this._pourPath(f.rings);
          // 顶层更实、底层略透：默认俯视时顶层铜区颜色与图例一致，底层仅从顶层避让/未铺处透出；隐藏顶层即可看全底层
          const fillAlpha = layer === 1 ? 0.8 : layer === 2 ? 0.5 : 0.4;
          // 实心铜区：使用 nonzero 规则保留内部避让孔洞（孔洞显示为板底深色）
          ctx.save();
          ctx.globalAlpha = onHi ? fillAlpha : 0.08;
          ctx.fillStyle = color;
          ctx.fill(path, 'nonzero');
          ctx.restore();
          // 每块铜的边缘（含孔洞边缘）
          ctx.save();
          ctx.globalAlpha = onHi ? 0.95 : 0.22;
          ctx.strokeStyle = color;
          ctx.lineWidth = 1.25;
          ctx.lineJoin = 'round';
          ctx.stroke(path);
          ctx.restore();
          // 铜区标签（等走线/焊盘/丝印画完后再统一叠在最上层）
          const bnd = f.bounds;
          const bw = bnd ? (bnd.maxX - bnd.minX) * s : 0;
          const bh = bnd ? (bnd.maxY - bnd.minY) * s : 0;
          if (onHi && bw >= 44 && bh >= 16) {
            const la = f.label_at || (bnd ? { x: (bnd.minX + bnd.maxX) / 2, y: (bnd.minY + bnd.maxY) / 2 } : null);
            if (la) this._pourLabels.push({
              x: la.x, y: la.y, layer, idx: blockIdx + 1, color,
              text: `${pourLayerLabel(layer)}铜区 ${blockIdx + 1}`,
              net: p.net || '', fillId: f.id || '', area: Number(f.area_mm2 || 0),
            });
          }
        }
      }
      ctx.restore();
    }

    _drawPourLabels(ctx, W, H) {
      const items = (this._pourLabels || []).slice().sort((a, b) => (a.layer - b.layer) || (a.idx - b.idx));
      if (!items.length) return;
      const { s, ox, oy } = this.view;
      const boxes = [];
      ctx.save();
      ctx.textBaseline = 'middle';
      ctx.font = `600 10px ${FONT_SANS}`;
      for (const it of items) {
        const px = ox + it.x * s, py = oy + it.y * s;
        if (px < -40 || px > W + 40 || py < -30 || py > H + 30) continue;
        const tw = ctx.measureText(it.text).width + 29;
        const th = 20;
        const baseX = px - tw / 2, baseY = py - th / 2;
        let chosen = null;
        for (const dy of [0, 25, -25, 50, -50, 75, -75]) {
          const x = clamp(baseX, 8, Math.max(8, W - tw - 8));
          const y = clamp(baseY + dy, 8, Math.max(8, H - th - 8));
          const hit = boxes.some((b) => !(x + tw + 4 < b.x || x > b.x + b.w + 4 || y + th + 3 < b.y || y > b.y + b.h + 3));
          if (!hit) { chosen = { x, y, w: tw, h: th }; break; }
        }
        if (!chosen) chosen = { x: clamp(baseX, 8, Math.max(8, W - tw - 8)), y: clamp(baseY, 8, Math.max(8, H - th - 8)), w: tw, h: th };
        boxes.push(chosen);
        ctx.beginPath(); ctx.roundRect(chosen.x, chosen.y, tw, th, 7);
        ctx.fillStyle = 'rgba(5,12,24,0.86)'; ctx.fill();
        ctx.strokeStyle = hexToRgba(it.color, 0.8); ctx.lineWidth = 1; ctx.stroke();
        ctx.beginPath(); ctx.arc(chosen.x + 10, chosen.y + th / 2, 3.5, 0, PI2);
        ctx.fillStyle = it.color; ctx.fill();
        ctx.fillStyle = '#eef5ff';
        ctx.fillText(it.text, chosen.x + 17, chosen.y + th / 2 + 0.5);
      }
      ctx.restore();
    }

    _layerColor(id) {
      const l = (this.snap?.layers || []).find((x) => x.id === id);
      if (l && l.color) return l.color;
      if (id === 1) return '#ff7e5c';
      if (id === 2) return '#6b9cff';
      if (id === 12) return '#e7b45c';
      return '#7dd3fc';
    }

    _netColor(name) {
      const n = getNet(name);
      return netColor(name, n);
    }

    // ---------- 命中测试 ----------
    _hitMarker(px, py) {
      let best = null, bestD = Infinity;
      for (const mk of this._markers) {
        const d = Math.hypot(px - mk.x, py - mk.y);
        const lim = mk.id === S.ui.selectedViolationId ? 18 : 13;
        if (d <= lim && d < bestD) { bestD = d; best = mk; }
      }
      return best;
    }

    _hitComp(px, py) {
      const snap = this.snap;
      if (!snap) return null;
      const { s, ox, oy } = this.view;
      let best = null, bestArea = Infinity;
      for (const c of snap.components || []) {
        let hit = false;
        for (const p of c.pads || []) {
          const cx = ox + p.x * s, cy = oy + p.y * s;
          const rad = Math.max(p.w || 10, p.h || 10) * s * 0.72 + 5;
          if (Math.abs(px - cx) > rad || Math.abs(py - cy) > rad) continue;
          const ang = -(p.rotation || 0) * Math.PI / 180;
          const dx = px - cx, dy = py - cy;
          const lx = dx * Math.cos(ang) - dy * Math.sin(ang);
          const ly = dx * Math.sin(ang) + dy * Math.cos(ang);
          const hw = Math.max((p.w || 10) * s / 2, 3.2) + 3;
          const hh = Math.max((p.h || 10) * s / 2, 2.6) + 3;
          if (Math.abs(lx) <= hw && Math.abs(ly) <= hh) { hit = true; break; }
        }
        if (!hit) {
          const bb = this.compBBox(c);
          const x1 = ox + (bb.cx - bb.w / 2) * s - 2, y1 = oy + (bb.cy - bb.h / 2) * s - 2;
          const x2 = ox + (bb.cx + bb.w / 2) * s + 2, y2 = oy + (bb.cy + bb.h / 2) * s + 2;
          if (px >= x1 && px <= x2 && py >= y1 && py <= y2) hit = true;
        }
        if (hit) {
          const bb = this.compBBox(c);
          const area = c.kind === 'hole' ? -1 : bb.w * bb.h;
          if (area < bestArea) { bestArea = area; best = c; }
        }
      }
      return best;
    }

    // ---------- 事件 ----------
    _local(e) {
      const r = this.canvas.getBoundingClientRect();
      return { x: e.clientX - r.left, y: e.clientY - r.top };
    }

    _bind() {
      const cv = this.canvas;
      cv.addEventListener('pointerdown', (e) => {
        if (e.button !== 0) return;
        const pt = this._local(e);
        this.drag = { id: e.pointerId, x: e.clientX, y: e.clientY, ox: this.view.ox, oy: this.view.oy, moved: false, start: pt };
        try { cv.setPointerCapture(e.pointerId); } catch (err) { /* ignore */ }
        this._cancelAnim();
      });
      cv.addEventListener('pointermove', (e) => {
        const pt = this._local(e);
        if (this.drag) {
          const dx = e.clientX - this.drag.x, dy = e.clientY - this.drag.y;
          if (!this.drag.moved && Math.hypot(dx, dy) > 4) {
            this.drag.moved = true;
            cv.classList.add('dragging');
            this.onHover(null);
            this.hover = null;
            this.pulse = null;
          }
          if (this.drag.moved) {
            this.view.ox = this.drag.ox + dx;
            this.view.oy = this.drag.oy + dy;
            this._fitted = true;
            this.draw(); this._updateHud(true);
          }
          return;
        }
        cancelAnimationFrame(this._rafHover);
        this._rafHover = requestAnimationFrame(() => {
          const mk = this.snap ? this._hitMarker(pt.x, pt.y) : null;
          const comp = mk ? null : this._hitComp(pt.x, pt.y);
          const prevKind = this.hover ? this.hover.kind : null;
          const prevComp = this.hover && this.hover.comp ? this.hover.comp.designator : null;
          const prevMk = this.hover && this.hover.marker ? this.hover.marker.id : null;
          if (mk) this.hover = { kind: 'marker', marker: mk };
          else if (comp) this.hover = { kind: 'comp', comp };
          else this.hover = null;
          const changed = prevKind !== (this.hover ? this.hover.kind : null)
            || prevComp !== (this.hover && this.hover.comp ? this.hover.comp.designator : null)
            || prevMk !== (this.hover && this.hover.marker ? this.hover.marker.id : null);
          cv.style.cursor = this.hover ? 'pointer' : 'grab';
          if (changed) this._scheduleDraw();
          this.onHover(this.hover, pt);
        });
      });
      const endDrag = (e) => {
        if (!this.drag || e.pointerId !== this.drag.id) return;
        const drag = this.drag;
        this.drag = null;
        cv.classList.remove('dragging');
        try { cv.releasePointerCapture(e.pointerId); } catch (err) { /* ignore */ }
        if (!drag.moved && e.type === 'pointerup') {
          const pt = this._local(e);
          const mk = this._hitMarker(pt.x, pt.y);
          if (mk) { this.onViolation(mk.v, mk.index); return; }
          const comp = this._hitComp(pt.x, pt.y);
          if (comp) this.onSelect(comp.designator);
        }
      };
      cv.addEventListener('pointerup', endDrag);
      cv.addEventListener('pointercancel', endDrag);
      cv.addEventListener('pointerleave', () => {
        if (this.drag) return;
        if (this.hover) { this.hover = null; this._scheduleDraw(); }
        cv.style.cursor = 'grab';
        this.onHover(null);
      });
      cv.addEventListener('dblclick', (e) => {
        const pt = this._local(e);
        const comp = this._hitComp(pt.x, pt.y);
        if (comp) this.flyToComp(comp.designator, { pulse: true });
      });
      cv.addEventListener('wheel', (e) => {
        e.preventDefault();
        if (!this.snap) return;
        const pt = this._local(e);
        const factor = Math.exp(-e.deltaY * 0.0012);
        this.zoomAt(pt.x, pt.y, factor);
      }, { passive: false });
    }

    _scheduleDraw() {
      if (this._rafDraw) return;
      this._rafDraw = requestAnimationFrame(() => { this._rafDraw = 0; this.draw(); });
    }

    _updateHud(panOnly = false) {
      this.onViewChange({ panOnly });
    }

    // ---------- 绘制 ----------
    draw() {
      if (!this.snap || this.cssW < 10 || this.cssH < 10) return;
      const ctx = this.ctx, snap = this.snap;
      const { s, ox, oy } = this.view;
      const W = this.cssW, H = this.cssH;
      const now = performance.now();
      ctx.setTransform(this.dpr, 0, 0, this.dpr, 0, 0);
      ctx.clearRect(0, 0, W, H);

      const L = this.layers || {};
      const state = this.state || {};
      const hiNet = state.highlighted_net || null;
      const selDes = state.selected_component || null;
      const comps = snap.components || [];
      const selComp = selDes ? comps.find((c) => c.designator === selDes) : null;
      const hoverComp = this.hover && this.hover.kind === 'comp' ? this.hover.comp : null;
      const sx = (x) => ox + x * s, sy = (y) => oy + y * s;
      const b = snap.bounds || { minX: 0, minY: 0, maxX: 1000, maxY: 800, w: 1000, h: 800 };
      const bx = sx(b.minX), by = sy(b.minY), bw = b.w * s, bh = b.h * s;
      const viewL = -40, viewR = W + 40, viewT = -40, viewB = H + 40;
      const inView = (x1, y1, x2, y2) => Math.max(x1, x2) >= viewL && Math.min(x1, x2) <= viewR && Math.max(y1, y2) >= viewT && Math.min(y1, y2) <= viewB;

      // ---------- 1. 板框底色 ----------
      const path = this._outlinePath();
      ctx.save();
      ctx.shadowColor = 'rgba(0,0,0,0.55)'; ctx.shadowBlur = 34; ctx.shadowOffsetY = 14;
      ctx.fillStyle = '#0a2822';
      ctx.fill(path);
      ctx.restore();

      ctx.save();
      ctx.clip(path);
      const grad = ctx.createLinearGradient(bx, by, bx + bw, by + bh);
      grad.addColorStop(0, '#144237'); grad.addColorStop(0.42, '#0d3129'); grad.addColorStop(1, '#08221d');
      ctx.fillStyle = grad; ctx.fillRect(bx - 2, by - 2, bw + 4, bh + 4);
      const sheen = ctx.createRadialGradient(bx + bw * 0.16, by + bh * 0.1, 0, bx + bw * 0.16, by + bh * 0.1, bw * 0.82);
      sheen.addColorStop(0, 'rgba(255,196,120,0.10)'); sheen.addColorStop(1, 'rgba(255,196,120,0)');
      ctx.fillStyle = sheen; ctx.fillRect(bx, by, bw, bh);
      const sheen2 = ctx.createRadialGradient(bx + bw * 0.86, by + bh * 0.9, 0, bx + bw * 0.86, by + bh * 0.9, bw * 0.6);
      sheen2.addColorStop(0, 'rgba(70,220,200,0.07)'); sheen2.addColorStop(1, 'rgba(70,220,200,0)');
      ctx.fillStyle = sheen2; ctx.fillRect(bx, by, bw, bh);

      // 轻微铜箔网格
      let gridMm = 2;
      while ((gridMm / MIL_TO_MM) * s < 15 && gridMm < 128) gridMm *= 2;
      const gridMil = gridMm / MIL_TO_MM;
      const step = gridMil * s;
      if (step >= 12) {
        ctx.strokeStyle = 'rgba(190,235,220,0.05)'; ctx.lineWidth = 1;
        ctx.beginPath();
        const gx0 = ox + Math.ceil((b.minX || 0) / gridMil) * gridMil * s;
        for (let x = gx0; x <= bx + bw; x += step) { ctx.moveTo(Math.round(x) + 0.5, by); ctx.lineTo(Math.round(x) + 0.5, by + bh); }
        const gy0 = oy + Math.ceil((b.minY || 0) / gridMil) * gridMil * s;
        for (let y = gy0; y <= by + bh; y += step) { ctx.moveTo(bx, Math.round(y) + 0.5); ctx.lineTo(bx + bw, Math.round(y) + 0.5); }
        ctx.stroke();
      }
      ctx.restore();

      // 板框描边
      if (L.outline !== false) {
        ctx.save();
        ctx.strokeStyle = '#d9b46a'; ctx.lineWidth = Math.max(1.6, Math.min(3, s * 6));
        ctx.shadowColor = 'rgba(217,180,106,0.28)'; ctx.shadowBlur = 10;
        ctx.stroke(path);
        ctx.restore();
        ctx.save();
        ctx.strokeStyle = 'rgba(255,238,196,0.16)'; ctx.lineWidth = 1; ctx.stroke(path);
        ctx.restore();
      }

      // ---------- 1.5 铺铜（实际填充 + 避让孔洞 + 分铜区边框） ----------
      this._drawPours(ctx, snap, hiNet, L);

      // ---------- 2. 走线 ----------
      const tracks = snap.tracks || [];
      if (tracks.length) {
        ctx.save(); ctx.lineCap = 'round'; ctx.lineJoin = 'round';
        const drawTrack = (t, dim, glow) => {
          const p1x = sx(t.x1), p1y = sy(t.y1), p2x = sx(t.x2), p2y = sy(t.y2);
          if (!inView(p1x, p1y, p2x, p2y)) return;
          const baseW = Math.max(1.2, (t.width || 6) * s * 0.94);
          ctx.globalAlpha = dim ? 0.15 : (hiNet ? 1 : 0.9);
          ctx.strokeStyle = this._layerColor(t.layer);
          ctx.lineWidth = baseW;
          if (glow) { ctx.save(); ctx.shadowColor = this._netColor(t.net); ctx.shadowBlur = 14; }
          ctx.beginPath(); ctx.moveTo(p1x, p1y); ctx.lineTo(p2x, p2y); ctx.stroke();
          if (glow) ctx.restore();
        };
        for (const t of tracks) {
          if (t.x1 == null || t.y1 == null || t.x2 == null || t.y2 == null) continue;
          if (L[String(t.layer)] === false) continue;
          if (hiNet) { if (t.net !== hiNet) drawTrack(t, true, false); }
          else drawTrack(t, false, false);
        }
        if (hiNet) {
          for (const t of tracks) {
            if (t.x1 == null || t.y2 == null) continue;
            if (L[String(t.layer)] === false || t.net !== hiNet) continue;
            const p1x = sx(t.x1), p1y = sy(t.y1), p2x = sx(t.x2), p2y = sy(t.y2);
            if (!inView(p1x, p1y, p2x, p2y)) continue;
            ctx.globalAlpha = 1;
            ctx.lineWidth = Math.max(1.9, (t.width || 6) * s);
            ctx.save();
            ctx.shadowColor = this._netColor(t.net); ctx.shadowBlur = 14;
            ctx.strokeStyle = '#ffdf8e';
            ctx.beginPath(); ctx.moveTo(p1x, p1y); ctx.lineTo(p2x, p2y); ctx.stroke();
            ctx.restore();
            ctx.strokeStyle = '#fff4d6';
            ctx.lineWidth = Math.max(1.0, (t.width || 6) * s * 0.5);
            ctx.beginPath(); ctx.moveTo(p1x, p1y); ctx.lineTo(p2x, p2y); ctx.stroke();
          }
        }
        ctx.restore();
      }

      // ---------- 3. 器件体 ----------
      const compOnHi = hiNet ? comps.map((c) => this.compHasNet(c, hiNet)) : null;
      for (let i = 0; i < comps.length; i++) {
        const c = comps[i];
        if (c.kind === 'hole') continue;
        const bb = this.compBBox(c);
        const x = sx(bb.cx - bb.w / 2), y = sy(bb.cy - bb.h / 2), w = bb.w * s, h = bb.h * s;
        if (x > W + 50 || y > H + 50 || x + w < -50 || y + h < -50) continue;
        if (w < 2 || h < 2) continue;
        ctx.save();
        ctx.globalAlpha = hiNet && !compOnHi[i] ? 0.2 : 1;
        this._drawBody(ctx, c, x, y, w, h);
        ctx.restore();
      }

      // ---------- 4. 焊盘 ----------
      for (let ci = 0; ci < comps.length; ci++) {
        const c = comps[ci];
        for (const p of c.pads || []) {
          const layer = Number(p.layer || 1);
          const multi = layer === 12;
          if (multi) { if (L['1'] === false && L['2'] === false) continue; }
          else if (L[String(layer)] === false) continue;
          const px = sx(p.x), py = sy(p.y);
          const pw = Math.max((p.w || 10) * s, 1.4), ph = Math.max((p.h || 10) * s, 1.4);
          if (px + pw < -20 || px - pw > W + 20 || py + ph < -20 || py - ph > H + 20) continue;
          ctx.save();
          ctx.globalAlpha = hiNet && p.net !== hiNet ? 0.2 : 1;
          ctx.translate(px, py);
          ctx.rotate(((p.rotation || 0) * Math.PI) / 180);
          const isBottom = layer === 2;
          const color = isBottom ? '#6f9dff' : (layer >= 15 && layer < 20 ? this._layerColor(layer) : '#e8b45c');
          ctx.fillStyle = color;
          if (String(p.shape || '').toUpperCase() === 'ELLIPSE') {
            ctx.beginPath(); ctx.ellipse(0, 0, pw / 2, ph / 2, 0, 0, PI2); ctx.fill();
          } else {
            const rr = Math.min(pw, ph) * 0.2;
            ctx.beginPath(); ctx.roundRect(-pw / 2, -ph / 2, pw, ph, rr); ctx.fill();
          }
          ctx.strokeStyle = 'rgba(255,255,255,0.2)'; ctx.lineWidth = 0.8;
          ctx.stroke();
          ctx.restore();
          if (p.hole) {
            const hr = Math.max((p.hole || 10) * s / 2, 1.25);
            ctx.save();
            ctx.globalAlpha = hiNet && p.net !== hiNet ? 0.25 : 1;
            ctx.beginPath(); ctx.arc(px, py, hr, 0, PI2);
            ctx.fillStyle = '#061713'; ctx.fill();
            ctx.strokeStyle = 'rgba(255,236,195,0.32)'; ctx.lineWidth = 1; ctx.stroke();
            ctx.restore();
          }
          if (hiNet && p.net === hiNet) {
            ctx.save();
            ctx.translate(px, py); ctx.rotate(((p.rotation || 0) * Math.PI) / 180);
            ctx.strokeStyle = '#ffe9ad'; ctx.lineWidth = 1.5;
            ctx.shadowColor = this._netColor(hiNet); ctx.shadowBlur = 10;
            ctx.beginPath();
            if (String(p.shape || '').toUpperCase() === 'ELLIPSE') ctx.ellipse(0, 0, pw / 2 + 1.5, ph / 2 + 1.5, 0, 0, PI2);
            else ctx.roundRect(-pw / 2 - 1.5, -ph / 2 - 1.5, pw + 3, ph + 3, Math.min(pw, ph) * 0.22 + 1);
            ctx.stroke();
            ctx.restore();
          }
        }
      }

      // ---------- 5. 过孔 ----------
      for (const v of snap.vias || []) {
        const vLayer = Number(v.layer || 1);
        if (L[String(vLayer)] === false) continue;
        const px = sx(v.x), py = sy(v.y);
        if (px < -10 || px > W + 10 || py < -10 || py > H + 10) continue;
        const r = Math.max((v.diameter || 24) * s / 2, 2.4);
        const hr = Math.max((v.hole || v.holeDiameter || 12) * s / 2, 1.1);
        ctx.save();
        ctx.globalAlpha = hiNet && v.net !== hiNet ? 0.2 : 1;
        ctx.fillStyle = vLayer === 2 ? '#6f9dff' : '#e8b45c';
        ctx.beginPath(); ctx.arc(px, py, r, 0, PI2); ctx.fill();
        ctx.beginPath(); ctx.arc(px, py, hr, 0, PI2);
        ctx.fillStyle = '#061713'; ctx.fill();
        ctx.restore();
        if (hiNet && v.net === hiNet) {
          ctx.save();
          ctx.strokeStyle = '#ffe9ad'; ctx.lineWidth = 1.5;
          ctx.shadowColor = this._netColor(hiNet); ctx.shadowBlur = 10;
          ctx.beginPath(); ctx.arc(px, py, r + 1.6, 0, PI2); ctx.stroke();
          ctx.restore();
        }
      }

      // ---------- 6. 位号丝印 ----------
      if (L.silk !== false) {
        const dense = comps.length > 130;
        ctx.textBaseline = 'middle';
        ctx.font = `600 10px ${FONT_MONO}`;
        for (let i = 0; i < comps.length; i++) {
          const c = comps[i];
          if (!c.designator || c.kind === 'hole') continue;
          const isSel = c === selComp, isHover = c === hoverComp, onHi = !hiNet || compOnHi[i];
          if (dense && !(isSel || isHover || (hiNet && onHi))) continue;
          const bb = this.compBBox(c);
          const x = sx(bb.cx - bb.w / 2), y = sy(bb.cy - bb.h / 2), w = bb.w * s, h = bb.h * s;
          if (x > W + 30 || y > H + 30 || x + w < -30 || y + h < -30) continue;
          const label = c.designator;
          const tw = ctx.measureText(label).width;
          const pw = tw + 9, ph = 15;
          const cx = sx(bb.cx);
          let lx = clamp(cx - pw / 2, 4, W - pw - 4);
          let ly = y - ph - 3;
          const minY = Math.max(4, by - 20), maxY = H - ph - 4;
          if (ly < minY) ly = clamp(y + 2, minY, maxY);
          ctx.save();
          ctx.globalAlpha = hiNet && !onHi ? 0.3 : 1;
          ctx.beginPath(); ctx.roundRect(lx, ly, pw, ph, 4.5);
          ctx.fillStyle = isSel ? 'rgba(48,28,8,0.94)' : 'rgba(6,12,22,0.82)';
          ctx.fill();
          ctx.strokeStyle = isSel || isHover ? 'rgba(255,176,88,0.85)' : 'rgba(226,188,106,0.26)';
          ctx.lineWidth = isSel ? 1.3 : 1;
          ctx.stroke();
          ctx.fillStyle = isSel ? '#ffe2ba' : '#f0e6cf';
          ctx.fillText(label, lx + 4.5, ly + ph / 2 + 0.5);
          ctx.restore();
        }
      }

      // ---------- 6.5 铺铜铜区标签 ----------
      this._drawPourLabels(ctx, W, H);

      // ---------- 7. 悬停 / 选中 ----------
      if (hoverComp && hoverComp !== selComp) {
        const bb = this.compBBox(hoverComp);
        const x = sx(bb.cx - bb.w / 2) - 4, y = sy(bb.cy - bb.h / 2) - 4, w = bb.w * s + 8, h = bb.h * s + 8;
        ctx.save();
        ctx.strokeStyle = 'rgba(255,176,88,0.68)'; ctx.lineWidth = 1.4;
        ctx.beginPath(); ctx.roundRect(x, y, w, h, 6); ctx.stroke();
        ctx.restore();
      }
      if (selComp) {
        const bb = this.compBBox(selComp);
        const x = sx(bb.cx - bb.w / 2) - 5, y = sy(bb.cy - bb.h / 2) - 5, w = bb.w * s + 10, h = bb.h * s + 10;
        ctx.save();
        ctx.strokeStyle = 'rgba(255,176,88,0.95)'; ctx.lineWidth = 1.5;
        ctx.shadowColor = 'rgba(255,159,67,0.55)'; ctx.shadowBlur = 14;
        ctx.beginPath(); ctx.roundRect(x, y, w, h, 6); ctx.stroke();
        ctx.restore();
        // 四角标记
        const cl = Math.min(12, w * 0.3, h * 0.3);
        ctx.save();
        ctx.strokeStyle = '#ffd49a'; ctx.lineWidth = 2.4; ctx.lineCap = 'round';
        ctx.beginPath();
        ctx.moveTo(x, y + cl); ctx.lineTo(x, y); ctx.lineTo(x + cl, y);
        ctx.moveTo(x + w - cl, y); ctx.lineTo(x + w, y); ctx.lineTo(x + w, y + cl);
        ctx.moveTo(x + w, y + h - cl); ctx.lineTo(x + w, y + h); ctx.lineTo(x + w - cl, y + h);
        ctx.moveTo(x + cl, y + h); ctx.lineTo(x, y + h); ctx.lineTo(x, y + h - cl);
        ctx.stroke();
        ctx.restore();
      }

      // ---------- 7.5 待确认变更预览（before → after） ----------
      const pvId = state.preview_change_id;
      const pv = pvId ? (S.ui.changes?.byId || {})[pvId] : null;
      if (pv && pv.status === 'pending' && pv.before && pv.after) {
        const bMil = { x: Number(pv.before.x_mm) / MIL_TO_MM, y: Number(pv.before.y_mm) / MIL_TO_MM };
        const aMil = { x: Number(pv.after.x_mm) / MIL_TO_MM, y: Number(pv.after.y_mm) / MIL_TO_MM };
        const p0x = sx(bMil.x), p0y = sy(bMil.y), p1x = sx(aMil.x), p1y = sy(aMil.y);
        const srcComp = comps.find((c) => c.designator === pv.designator) || selComp;
        const bb = srcComp ? this.compBBox(srcComp) : { w: 46 / s, h: 28 / s, cx: bMil.x, cy: bMil.y };
        const gw = Math.max(bb.w * s, 22), gh = Math.max(bb.h * s, 16);
        const dash = (now / 55) % 18;
        if (pv.action === 'move') {
          ctx.save();
          // 起点 ghost
          ctx.setLineDash([4, 4]);
          ctx.strokeStyle = 'rgba(255,255,255,0.30)'; ctx.lineWidth = 1;
          ctx.beginPath(); ctx.roundRect(p0x - gw / 2, p0y - gh / 2, gw, gh, 5); ctx.stroke();
          // 目标 ghost
          const grd = ctx.createLinearGradient(p1x - gw / 2, p1y - gh / 2, p1x + gw / 2, p1y + gh / 2);
          grd.addColorStop(0, 'rgba(45,212,191,0.22)'); grd.addColorStop(1, 'rgba(45,212,191,0.06)');
          ctx.setLineDash([]);
          ctx.fillStyle = grd;
          ctx.beginPath(); ctx.roundRect(p1x - gw / 2, p1y - gh / 2, gw, gh, 5); ctx.fill();
          ctx.strokeStyle = 'rgba(45,212,191,0.95)'; ctx.lineWidth = 1.6;
          ctx.shadowColor = 'rgba(45,212,191,0.6)'; ctx.shadowBlur = 12;
          ctx.stroke();
          ctx.shadowBlur = 0;
          // 流动虚线箭头
          const dx = p1x - p0x, dy = p1y - p0y, len = Math.hypot(dx, dy);
          const pad = Math.min(gw, gh) * 0.42 + 4;
          if (len > pad * 2 + 8) {
            const ux = dx / len, uy = dy / len;
            const sx0 = p0x + ux * pad, sy0 = p0y + uy * pad;
            const ex = p1x - ux * pad, ey = p1y - uy * pad;
            ctx.strokeStyle = 'rgba(45,212,191,0.95)'; ctx.lineWidth = 2.2; ctx.lineCap = 'round';
            ctx.setLineDash([7, 5]); ctx.lineDashOffset = -dash;
            ctx.beginPath(); ctx.moveTo(sx0, sy0); ctx.lineTo(ex, ey); ctx.stroke();
            ctx.setLineDash([]);
            if (Math.hypot(ex - sx0, ey - sy0) > 10) {
              ctx.beginPath();
              ctx.moveTo(ex + ux * 8, ey + uy * 8);
              ctx.lineTo(ex - uy * 5, ey + ux * 5);
              ctx.lineTo(ex + uy * 5, ey - ux * 5);
              ctx.closePath(); ctx.fillStyle = 'rgba(45,212,191,0.95)'; ctx.fill();
            }
          }
          // 标签
          const label = `待确认：(${Number(pv.after.x_mm).toFixed(2)}, ${Number(pv.after.y_mm).toFixed(2)}) mm`;
          ctx.font = `600 10.5px ${FONT_MONO}`;
          const tw = ctx.measureText(label).width + 14;
          const lx = clamp(p1x - tw / 2, 6, W - tw - 6);
          const ly = clamp(p1y + Math.max(gh, 20) / 2 + 8, 6, H - 24);
          ctx.fillStyle = 'rgba(5,24,26,0.92)';
          ctx.beginPath(); ctx.roundRect(lx, ly, tw, 19, 5); ctx.fill();
          ctx.strokeStyle = 'rgba(45,212,191,0.7)'; ctx.lineWidth = 1; ctx.stroke();
          ctx.fillStyle = '#a7f3e4'; ctx.textBaseline = 'middle';
          ctx.fillText(label, lx + 7, ly + 10);
          ctx.restore();
        } else {
          const label = pv.action === 'set_value'
            ? `待确认：${pv.designator} → ${pv.after.value}`
            : `待确认位号：${pv.designator} → ${pv.after.designator}`;
          ctx.save();
          ctx.font = `600 10.5px ${FONT_MONO}`;
          const tw = ctx.measureText(label).width + 14;
          const lx = clamp(sx(bb.cx) - tw / 2, 6, W - tw - 6);
          const ly = clamp(sy(bb.cy - bb.h / 2) - 30, 6, H - 24);
          ctx.fillStyle = 'rgba(5,24,26,0.94)';
          ctx.beginPath(); ctx.roundRect(lx, ly, tw, 20, 5); ctx.fill();
          ctx.strokeStyle = 'rgba(45,212,191,0.85)'; ctx.lineWidth = 1.1;
          ctx.shadowColor = 'rgba(45,212,191,0.45)'; ctx.shadowBlur = 10; ctx.stroke();
          ctx.shadowBlur = 0;
          ctx.fillStyle = '#a7f3e4'; ctx.textBaseline = 'middle';
          ctx.fillText(label, lx + 7, ly + 10.5);
          ctx.restore();
        }
      }

      if (pv && pv.status === 'pending' && pv.target_type) {
        this._drawPrimitivePreview(ctx, pv, { sx, sy, s, now });
      }

      // ---------- 8. DRC 标记 ----------
      const markers = [];
      if (L.drc !== false) {
        const viols = (snap.drc && snap.drc.violations) || [];
        for (let i = 0; i < viols.length; i++) {
          const v = viols[i];
          if (v.x == null || v.y == null || !isFinite(v.x) || !isFinite(v.y)) continue;
          const px = sx(v.x), py = sy(v.y);
          if (px < -30 || px > W + 30 || py < -30 || py > H + 30) continue;
          const id = v.id || `drc-${i}`;
          const isWarn = v.severity === 'warning';
          const isSel = S.ui.selectedViolationId === id;
          const col = isWarn ? '#f7b955' : '#ff5f6e';
          const cx = px + (isSel ? 29 : 22), cy = py + (isSel ? -22 : -20);
          markers.push({ x: cx, y: cy, v, id, index: i });
          ctx.save();
          if (isSel) {
            ctx.beginPath(); ctx.arc(cx, cy, 17, 0, PI2);
            ctx.strokeStyle = isWarn ? 'rgba(247,185,85,0.9)' : 'rgba(255,95,110,0.95)';
            ctx.lineWidth = 2; ctx.shadowColor = col; ctx.shadowBlur = 14; ctx.stroke();
          }
          ctx.beginPath(); ctx.arc(cx, cy, isSel ? 10.5 : 8.5, 0, PI2);
          ctx.fillStyle = col; ctx.shadowColor = col; ctx.shadowBlur = isSel ? 16 : 8; ctx.fill();
          ctx.shadowBlur = 0;
          ctx.strokeStyle = 'rgba(255,255,255,0.85)'; ctx.lineWidth = 1.3; ctx.stroke();
          // 外圈淡光环
          ctx.beginPath(); ctx.arc(cx, cy, isSel ? 22 : 14, 0, PI2);
          ctx.strokeStyle = isWarn ? 'rgba(247,185,85,0.28)' : 'rgba(255,95,110,0.26)';
          ctx.lineWidth = 1; ctx.stroke();
          ctx.fillStyle = '#160609'; ctx.font = `800 ${isSel ? 12 : 11}px ${FONT_MONO}`;
          ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
          ctx.fillText('!', cx, cy + 0.5);
          ctx.textAlign = 'left';
          ctx.restore();
        }
      }
      this._markers = markers;

      // ---------- 9. 聚焦脉冲 ----------
      if (this.pulse) {
        const p = this.pulse;
        const px = sx(p.x), py = sy(p.y);
        if (now < p.t0) {
          ctx.save();
          ctx.beginPath(); ctx.arc(px, py, Math.max(16, p.r * s), 0, PI2);
          ctx.strokeStyle = 'rgba(255,186,100,0.55)'; ctx.lineWidth = 2; ctx.stroke();
          ctx.restore();
        } else {
          const t = (now - p.t0) / 1050;
          if (t >= 1) { this.pulse = null; }
          else {
            for (let k = 0; k < 2; k++) {
              const tt = t - k * 0.22;
              if (tt < 0 || tt > 1) continue;
              const rr = Math.max(16, p.r * s) * (1 + tt * 1.35);
              ctx.save();
              ctx.beginPath(); ctx.arc(px, py, rr, 0, PI2);
              ctx.strokeStyle = `rgba(255,183,95,${(1 - tt) * 0.85})`;
              ctx.lineWidth = 2.6 * (1 - tt * 0.5);
              ctx.shadowColor = 'rgba(255,159,67,0.8)'; ctx.shadowBlur = 12;
              ctx.stroke();
              ctx.restore();
            }
          }
        }
      }
    }

    _drawBody(ctx, c, x, y, w, h) {
      const kind = c.kind || 'chip';
      const r = Math.min(Math.min(w, h) * 0.22, 7);
      const rr = clamp(r, 1.5, 8);
      const base = (fill, stroke, lw = 1.1) => {
        ctx.beginPath(); ctx.roundRect(x, y, w, h, rr);
        ctx.fillStyle = fill; ctx.fill();
        ctx.strokeStyle = stroke; ctx.lineWidth = lw; ctx.stroke();
      };
      if (kind === 'connector') {
        // 连接器 / 接线端子：外壳只画琥珀色轮廓 + 极淡底色，保持下层铜皮 / 避让间隙可见
        // （例如 P1 端子下方同时压着 GND 铺铜和 +3.3V 铜皮，不能再用不透明底色遮住铜区）
        ctx.save();
        ctx.beginPath(); ctx.roundRect(x, y, w, h, rr);
        ctx.fillStyle = 'rgba(8,20,34,0.12)'; ctx.fill();
        ctx.strokeStyle = 'rgba(255,204,102,0.92)'; ctx.lineWidth = 1.5; ctx.stroke();
        ctx.restore();
        const inset = clamp(Math.min(w, h) * 0.11, 2.5, 10);
        ctx.strokeStyle = 'rgba(255,205,115,0.38)'; ctx.lineWidth = 1;
        ctx.beginPath(); ctx.roundRect(x + inset, y + inset, Math.max(w - inset * 2, 1), Math.max(h - inset * 2, 1), Math.max(rr - 2, 1)); ctx.stroke();
        if (Math.min(w, h) >= 16) {
          const vertical = h >= w;
          const bar = Math.max(3.5, (vertical ? w : h) * 0.1);
          ctx.fillStyle = 'rgba(255,186,92,0.2)';
          if (vertical) ctx.fillRect(x + inset * 0.62, y + inset, bar, Math.max(h - inset * 2, 1));
          else ctx.fillRect(x + inset, y + inset * 0.62, Math.max(w - inset * 2, 1), bar);
          ctx.strokeStyle = 'rgba(255,195,105,0.55)'; ctx.lineWidth = 1;
          ctx.beginPath();
          for (let k = 1; k < 4; k++) {
            if (vertical) {
              const yy = y + inset + (h - inset * 2) * k / 4;
              ctx.moveTo(x + inset * 0.62, yy); ctx.lineTo(x + inset * 0.62 + bar, yy);
            } else {
              const xx = x + inset + (w - inset * 2) * k / 4;
              ctx.moveTo(xx, y + inset * 0.62); ctx.lineTo(xx, y + inset * 0.62 + bar);
            }
          }
          ctx.stroke();
        }
      } else if (kind === 'inductor') {
        base('#0f1b30', 'rgba(160,184,214,0.34)');
        ctx.save();
        ctx.setLineDash([3, 3]);
        ctx.strokeStyle = 'rgba(150,185,230,0.32)'; ctx.lineWidth = 1.2;
        ctx.beginPath(); ctx.arc(x + w / 2, y + h / 2, Math.min(w, h) * 0.27, 0, PI2); ctx.stroke();
        ctx.restore();
      } else if (kind === 'crystal') {
        base('#0f1c31', 'rgba(160,184,214,0.34)');
        ctx.beginPath(); ctx.roundRect(x + w * 0.28, y + h * 0.28, w * 0.44, h * 0.44, 2);
        ctx.strokeStyle = 'rgba(160,195,240,0.3)'; ctx.lineWidth = 1; ctx.stroke();
      } else if (kind === 'switch') {
        base('#15243c', 'rgba(120,150,192,0.55)');
        ctx.beginPath(); ctx.arc(x + w / 2, y + h / 2, Math.min(w, h) * 0.26, 0, PI2);
        ctx.fillStyle = 'rgba(255,159,67,0.22)'; ctx.fill();
        ctx.strokeStyle = 'rgba(255,176,88,0.6)'; ctx.lineWidth = 1.2; ctx.stroke();
      } else if (kind === 'led') {
        base('#151f33', 'rgba(150,172,205,0.38)');
        ctx.beginPath(); ctx.arc(x + w / 2, y + h / 2, Math.min(w, h) * 0.22, 0, PI2);
        ctx.fillStyle = 'rgba(255,110,95,0.55)'; ctx.fill();
      } else if (kind === 'ic' || kind === 'qfp' || kind === 'qfn' || kind === 'ic_so' || kind === 'ic_qfn' || kind === 'ic_qfp') {
        base('#0b1424', 'rgba(168,190,222,0.34)', 1.2);
        ctx.beginPath(); ctx.roundRect(x + 3, y + 3, Math.max(w - 6, 1), Math.max(h - 6, 1), Math.max(rr - 2, 1));
        ctx.fillStyle = 'rgba(255,255,255,0.028)'; ctx.fill();
        ctx.beginPath(); ctx.arc(x + Math.min(w * 0.16, 11), y + h - Math.min(h * 0.16, 11), 2, 0, PI2);
        ctx.fillStyle = 'rgba(255,190,122,0.6)'; ctx.fill();
      } else {
        base('#0c1829', 'rgba(158,180,212,0.3)');
        ctx.beginPath(); ctx.roundRect(x + 2, y + Math.max(h * 0.56, 2), Math.max(w - 4, 1), Math.max(h * 0.34, 1), Math.max(rr - 2, 1));
        ctx.fillStyle = 'rgba(255,255,255,0.022)'; ctx.fill();
      }
    }
  }

  // ========================================================================
  // 提示词常量
  // ========================================================================
  const PROMPTS = {
    review: '请全面审查当前板图：先给出整体结论，再按严重程度列出最值得关注的问题与改进建议。',
    power: '请检查当前板图的电源与地网络，从走线宽度、回流路径和去耦布局角度给出分析与建议。',
    conn: '请检查板图的连接性问题：哪些网络没有完成布线、只连接了单个焊盘或存在 DRC 未连接违规？给出定位和处理建议。',
    dfm: '请从可制造性（DFM）角度审查当前板图：焊盘间距、走线宽度、丝印、装配与生产风险。',
    layout: '请从布局与散热角度审查当前板图：功率器件、热源、分区与关键回路。',
    sig: '请检查关键信号与接口：晶振、复位、时钟、通信总线与差分/高速信号。',
  };
  const CHECK_META = {
    pass: { icon: 'check', label: '通过', cls: 'pass' },
    warn: { icon: 'alert', label: '警告', cls: 'warn' },
    error: { icon: 'alert', label: '错误', cls: 'error' },
    info: { icon: 'info', label: '提示', cls: 'info' },
  };

  // ========================================================================
  // 状态同步
  // ========================================================================
  function applyBoardState(state, opts = {}) {
    if (!state) return;
    const prevFocusTs = S.board.focusAppliedTs || 0;
    S.board.state = { ...S.board.state, ...state };
    S.board.connected = !!state.connected;
    if (state.ai_configured !== undefined && S.settings) S.settings.ai.configured = !!state.ai_configured;
    const snap = getSnap();
    const f = state.focus;
    if (f && f.ts) {
      const isNew = f.ts > prevFocusTs + 0.0005 || prevFocusTs === 0;
      S.board.focusAppliedTs = Math.max(prevFocusTs, f.ts);
      if (!opts.noFly && !opts.local && isNew && S.viewer) {
        const pvNew = state.preview_change_id ? (S.ui.changes?.byId || {})[state.preview_change_id] : null;
        if (f.type === 'component' && pvNew && pvNew.status === 'pending' && pvNew.action === 'move' && S.viewer.flyToPreview) {
          S.viewer.flyToPreview(pvNew);
        } else if (f.type === 'component' && getComp(f.designator)) S.viewer.flyToComp(f.designator);
        else if (f.type === 'primitive' && pvNew && pvNew.status === 'pending' && S.viewer.flyToPrimitivePreview) S.viewer.flyToPrimitivePreview(pvNew);
        else if (f.type === 'net') S.viewer._startPulse((snap?.bounds?.w || 1000) / 2, (snap?.bounds?.h || 800) / 2, 600);
      }
    } else if (!f) {
      S.board.focusAppliedTs = 0;
    }
    if (S.viewer) S.viewer.state = S.board.state;
    updateTopbar();
    if (snap) {
      renderBoardSide();
      renderAiChrome();
      updateCanvasChrome();
    }
    if (S.viewer) S.viewer._scheduleDraw && S.viewer._scheduleDraw();
    onProjectMaybeChanged();
  }

  /** 快照整体替换（同步 / DRC 更新 / 切换演示板）后的统一收尾 */
  function afterSnapshotChange({ fit = false } = {}) {
    const snap = getSnap();
    ensureNetColors(snap);
    S.board.focusAppliedTs = getState().focus?.ts || 0;
    S.ui.selectedViolationId = null;
    S.ui.hiddenPours = {};
    if (S.viewer) {
      S.viewer.state = S.board.state;
      S.viewer.setSnapshot(snap, { fit });
    }
    renderAllViews();
    renderBoardSide();
    renderAiChrome();
    updateCanvasChrome();
    updateTopbar();
    maybeRefreshDocsForBoard();
    onProjectMaybeChanged();
  }

  function applyBoardPayload(payload, { fit = false } = {}) {
    if (!payload || !payload.snapshot) return;
    S.board.snapshot = payload.snapshot;
    ensureNetColors(S.board.snapshot);
    S.board.state = { ...S.board.state, ...(payload.state || {}) };
    S.board.focusAppliedTs = payload.state?.focus?.ts || 0;
    S.ui.selectedViolationId = null;
    if (S.viewer) {
      S.viewer.state = S.board.state;
      S.viewer.setSnapshot(S.board.snapshot, { fit });
    }
    renderAllViews();
    renderBoardSide();
    renderAiChrome();
    updateCanvasChrome();
    updateTopbar();
    maybeRefreshDocsForBoard();
    onProjectMaybeChanged();
  }

  function maybeRefreshDocsForBoard() {
    const snap = getSnap() || {};
    const key = [snap.source || '', snap.project_path || '', snap.project_uuid || '', snap.pcb_uuid || ''].join('|');
    if (S.ui.boardDocKey === key) return;
    S.ui.boardDocKey = key;
    renderDocSelectors();
    refreshProjectDocs().catch(() => {});
  }

  async function refreshBoardFromServer({ fit = false } = {}) {
    try {
      const data = await apiGet('/api/board');
      if (!data || !data.ok) return;
      applyBoardPayload(data, { fit });
    } catch (e) { /* 静默失败：下一轮轮询/刷新会拿到最新数据 */ }
  }

  // ========================================================================
  // 顶栏 / 连接状态
  // ========================================================================
  function updateTopbar() {
    const snap = getSnap();
    if (!snap) return;
    const state = getState();
    const titleEl = $('#topProjectTitle'), subEl = $('#topProjectSub');
    if (titleEl) titleEl.textContent = snap.board || '未命名板图';
    if (subEl) subEl.textContent = [snap.title || '', snap.pcb || '', `${snap.stats?.components ?? 0} 器件`].filter(Boolean).join(' · ');
    const src = sourceInfo(snap, state);
    const sb = $('#topSourceBadge');
    if (sb) { sb.className = `source-badge ${src.cls}`; sb.textContent = src.text; }
    const syncBtn = $('#btnSyncBoard');
    if (syncBtn) {
      const sp = syncBtn.querySelector('span');
      const local = isLocalSnapshot(snap);
      if (sp) sp.textContent = local ? '重新读取' : '同步板图';
      syncBtn.title = local ? '重新读取本地工程文件（离线只读，不连接嘉立创 EDA）' : '从嘉立创 EDA 重新同步板图';
    }

    const jlc = S.jlc || {};
    const sess = jlc.sessions || [];
    const att = jlc.attached_session;
    const jp = $('#jlcPill'), jt = $('#jlcPillText');
    if (jp && jt) {
      jp.classList.remove('ok', 'warn');
      let text = '嘉立创 · 未检测到', cls = '', tip = '未在指定路径检测到嘉立创 EDA 专业版 · 点击打开连接中心';
      if (jlc.installed) {
        if (jlc.connected && att) { text = '嘉立创 · 已连接'; cls = 'ok'; tip = `${att.title || '会话已连接'} · 点击打开连接中心`; }
        else if (sess.length) { text = `嘉立创 · 待连接 ${sess.length}`; cls = 'warn'; tip = '发现运行中的嘉立创会话，点击去连接并同步'; }
        else { text = '嘉立创 · 未连接'; tip = '已安装嘉立创 EDA，当前没有运行中的会话 · 点击打开连接中心'; }
      }
      jt.textContent = text;
      if (cls) jp.classList.add(cls);
      jp.title = tip;
    }

    const ai = S.settings?.ai || {};
    const aip = $('#aiPill'), ait = $('#aiPillText');
    if (aip && ait) {
      aip.classList.remove('ai-ok', 'warn');
      if (ai.configured) {
        aip.classList.add('ai-ok');
        const pl = providerById(ai.provider).label.replace(/（.*）/, '').split(' ')[0];
        ait.textContent = `${pl} · ${ai.model || '模型'}`;
        aip.title = `AI 已就绪：${ai.model} · 点击修改设置`;
      } else {
        aip.classList.add('warn');
        ait.textContent = 'AI 未配置';
        aip.title = '尚未配置可用的 AI API，当前使用离线演示回答 · 点击配置';
      }
    }

    const drc = snap.drc || {};
    const total = Number(drc.total ?? (drc.violations || []).length ?? 0);
    const rb = $('#railDrcBadge');
    if (rb) {
      rb.classList.remove('zero', 'ok');
      if (total > 0) rb.textContent = total > 99 ? '99+' : String(total);
      else { rb.textContent = '✓'; rb.classList.add('ok'); }
    }
    const rd = $('#railConnectDot');
    if (rd) rd.classList.toggle('ok', !!jlc.connected);
    const rv = $('#railVersion');
    if (rv && S.app) rv.textContent = 'v' + S.app.version;
    updateInvBadge();
  }

  // ========================================================================
  // 总览
  // ========================================================================
  function boardArtSvg() {
    return `<svg viewBox="0 0 380 230" aria-hidden="true">
      <defs>
        <linearGradient id="baBoard" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#15453a"/><stop offset="0.55" stop-color="#0d2f28"/><stop offset="1" stop-color="#08211c"/></linearGradient>
        <linearGradient id="baCopper" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="#ffb35c"/><stop offset="1" stop-color="#ff8a4c"/></linearGradient>
        <linearGradient id="baGold" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#f3c877"/><stop offset="1" stop-color="#c9963f"/></linearGradient>
        <radialGradient id="baGlow" cx="0.5" cy="0.5" r="0.5"><stop offset="0" stop-color="#2dd4bf" stop-opacity="0.35"/><stop offset="1" stop-color="#2dd4bf" stop-opacity="0"/></radialGradient>
      </defs>
      <ellipse cx="190" cy="207" rx="150" ry="15" fill="rgba(0,0,0,0.5)"/>
      <circle cx="300" cy="50" r="80" fill="url(#baGlow)" opacity="0.55"/>
      <g transform="rotate(-7 190 115)">
        <rect x="36" y="28" width="308" height="172" rx="16" fill="url(#baBoard)" stroke="rgba(217,180,106,0.65)" stroke-width="1.6"/>
        <rect x="42" y="34" width="296" height="160" rx="12" fill="none" stroke="rgba(255,255,255,0.045)"/>
        <!-- 底层走线（蓝） -->
        <g fill="none" stroke="#5b8def" stroke-opacity="0.55" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">
          <path d="M74 166 H130 L152 144 H220"/><path d="M252 70 V122 L270 140 H318"/><path d="M100 58 H146 L164 76"/>
        </g>
        <!-- 顶层走线（铜橙） -->
        <g fill="none" stroke="url(#baCopper)" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round">
          <path d="M64 82 H96 L116 102 H166"/><path d="M166 76 H206 L224 94 V140"/><path d="M244 102 H280 L296 86 H322"/>
          <path d="M112 154 H160 L176 138"/><path d="M244 145 H286 L304 127"/><path d="M62 122 H92 L112 142"/><path d="M180 58 V44 H248"/>
        </g>
        <!-- 过孔 -->
        <g>
          <circle cx="96" cy="82" r="3.6" fill="url(#baGold)"/><circle cx="96" cy="82" r="1.5" fill="#0a221d"/>
          <circle cx="224" cy="140" r="3.6" fill="url(#baGold)"/><circle cx="224" cy="140" r="1.5" fill="#0a221d"/>
          <circle cx="286" cy="127" r="3.6" fill="url(#baGold)"/><circle cx="286" cy="127" r="1.5" fill="#0a221d"/>
          <circle cx="152" cy="144" r="3.2" fill="#7aa6ff"/><circle cx="152" cy="144" r="1.3" fill="#0a221d"/>
          <circle cx="270" cy="140" r="3.2" fill="#7aa6ff"/><circle cx="270" cy="140" r="1.3" fill="#0a221d"/>
        </g>
        <!-- 主控芯片 -->
        <g>
          <rect x="166" y="76" width="78" height="76" rx="7" fill="#0b1424" stroke="rgba(180,200,230,0.4)" stroke-width="1.3"/>
          <rect x="173" y="83" width="64" height="62" rx="4" fill="rgba(255,255,255,0.03)"/>
          <circle cx="180" cy="140" r="2.6" fill="rgba(255,190,122,0.75)"/>
          <text x="205" y="118" text-anchor="middle" font-family="Consolas,monospace" font-size="11" font-weight="700" fill="#ffd9a8">U1</text>
          <g fill="url(#baGold)">
            ${[0, 1, 2, 3, 4, 5].map((i) => `<rect x="174" y="${79 + i * 12}" width="12" height="4.6" rx="1.4"/><rect x="224" y="${79 + i * 12}" width="12" height="4.6" rx="1.4"/>`).join('')}
            ${[0, 1, 2, 3, 4].map((i) => `<rect x="${172 + i * 13.5}" y="74" width="5" height="11" rx="1.4"/><rect x="${172 + i * 13.5}" y="143" width="5" height="11" rx="1.4"/>`).join('')}
          </g>
        </g>
        <!-- 功率电感 -->
        <g>
          <rect x="60" y="80" width="42" height="40" rx="7" fill="#101c31" stroke="rgba(160,185,220,0.4)" stroke-width="1.2"/>
          <circle cx="81" cy="100" r="11" fill="none" stroke="rgba(150,190,235,0.45)" stroke-width="1.4" stroke-dasharray="3 3"/>
          <text x="81" y="103.5" text-anchor="middle" font-family="Consolas,monospace" font-size="9" font-weight="700" fill="#b9cbe6">L1</text>
          <rect x="52" y="91" width="11" height="6" rx="2" fill="url(#baGold)"/><rect x="99" y="103" width="11" height="6" rx="2" fill="url(#baGold)"/>
        </g>
        <!-- 电容 C1 / C2 -->
        <g>
          <rect x="62" y="134" width="13" height="24" rx="3" fill="#12203a" stroke="rgba(150,175,210,0.35)"/>
          <rect x="65" y="130" width="7" height="8" rx="1.6" fill="url(#baGold)"/><rect x="65" y="154" width="7" height="8" rx="1.6" fill="url(#baGold)"/>
          <rect x="92" y="148" width="11" height="20" rx="3" fill="#12203a" stroke="rgba(150,175,210,0.35)"/>
          <rect x="94.5" y="144" width="6" height="7" rx="1.6" fill="url(#baGold)"/><rect x="94.5" y="165" width="6" height="7" rx="1.6" fill="url(#baGold)"/>
        </g>
        <!-- 连接器 -->
        <g>
          <rect x="286" y="64" width="46" height="66" rx="7" fill="#142440" stroke="rgba(100,132,178,0.55)" stroke-width="1.2"/>
          ${[0, 1, 2, 3].map((i) => `<circle cx="${298 + (i % 2) * 20}" cy="${80 + Math.floor(i / 2) * 22}" r="4.2" fill="url(#baGold)"/><circle cx="${298 + (i % 2) * 20}" cy="${80 + Math.floor(i / 2) * 22}" r="1.8" fill="#0a1424"/>`).join('')}
          <text x="309" y="124" text-anchor="middle" font-family="Consolas,monospace" font-size="8.5" font-weight="700" fill="#9fb4d4">J1</text>
        </g>
        <!-- 小器件 -->
        <g>
          <rect x="246" y="58" width="15" height="9" rx="2.4" fill="#12203a" stroke="rgba(150,175,210,0.4)"/><rect x="244" y="60" width="5" height="5" rx="1.2" fill="url(#baGold)"/><rect x="258" y="60" width="5" height="5" rx="1.2" fill="url(#baGold)"/>
          <rect x="246" y="88" width="15" height="9" rx="2.4" fill="#12203a" stroke="rgba(150,175,210,0.4)"/><rect x="244" y="90" width="5" height="5" rx="1.2" fill="url(#baGold)"/><rect x="258" y="90" width="5" height="5" rx="1.2" fill="url(#baGold)"/>
        </g>
        <!-- 安装孔 -->
        <g fill="none" stroke="rgba(217,180,106,0.55)" stroke-width="2"><circle cx="54" cy="46" r="7"/><circle cx="326" cy="182" r="7"/></g>
        <g fill="#081b17"><circle cx="54" cy="46" r="4.6"/><circle cx="326" cy="182" r="4.6"/></g>
        <!-- 丝印位号 -->
        <g font-family="Consolas,monospace" font-size="8.5" font-weight="700" fill="rgba(244,233,209,0.86)">
          <text x="117" y="152">C1</text><text x="108" y="168">C2</text><text x="250" y="128">R1</text><text x="126" y="68">U2</text>
        </g>
      </g>
      <g transform="rotate(-7 190 115)" opacity="0.9">
        <rect x="200" y="150" width="40" height="15" rx="7.5" fill="rgba(8,14,26,0.86)" stroke="rgba(255,159,67,0.4)"/>
        <circle cx="210" cy="157.5" r="2.6" fill="#ffb35c"/><text x="217" y="160.5" font-family="Consolas,monospace" font-size="7.5" font-weight="700" fill="#ffd9ae">DRC 3</text>
      </g>
    </svg>`;
  }

  function renderOverview() {
    const root = $('#overviewContent');
    if (!root) return;
    const snap = getSnap();
    if (!snap) { root.innerHTML = ''; return; }
    const stats = snap.stats || {};
    const drc = snap.drc || {};
    const checks = snap.checks || [];
    const viols = drc.violations || [];
    const totalDrc = Number(drc.total ?? viols.length ?? 0);
    const errCount = viols.filter((v) => v.severity !== 'warning').length;
    const warnCount = viols.filter((v) => v.severity === 'warning').length;
    const passChecks = checks.filter((c) => c.status === 'pass').length;
    const src = sourceInfo();
    const isDemo = snap.source === 'demo';
    const isLocal = isLocalSnapshot(snap);
    const stale = !!getState().stale;
    const jlc = S.jlc || {};
    const connected = !!jlc.connected;
    const sess = jlc.sessions || [];
    const att = jlc.attached_session;
    const ai = S.settings?.ai || {};
    const aiCfg = !!ai.configured;
    const aiP = providerById(ai.provider);
    const bw = fmtNum(stats.board_w_mm ?? milToMm(snap.bounds?.w), 1);
    const bh = fmtNum(stats.board_h_mm ?? milToMm(snap.bounds?.h), 1);
    const syncText = isDemo ? '内置演示数据' : (isLocal ? `离线解析于 ${fmtTime(snap.synced_at)} · 只读` : (stale ? `缓存于 ${fmtTime(snap.synced_at)}` : `同步于 ${fmtTime(snap.synced_at)}`));

    // 工作流步骤
    let nextAssigned = false;
    const step = (title, desc, done, canNext) => {
      let cls = '';
      if (done) cls = 'done';
      else if (canNext && !nextAssigned) { cls = 'next'; nextAssigned = true; }
      return { title, desc, cls };
    };
    const steps = [
      isLocal
        ? step('本地工程', '离线只读 · 无需连接 EDA', true, false)
        : step('连接嘉立创', '本机 CLI 会话', connected, true),
      isLocal
        ? step('载入板图', '快照 + 铺铜重绘', true, false)
        : step('同步板图', '快照 + 铺铜重绘', !isDemo && !stale, connected && (isDemo || stale)),
      step('理解板图', '器件 · 网络 · BOM', true, false),
      step('审查与问答', 'DRC + AI 副驾', S.ui.chat.length > 0, !nextAssigned),
      step('迭代修改', '回到嘉立创落地', false, false),
    ];

    const checkRows = checks.map((c) => {
      const m = CHECK_META[c.status] || CHECK_META.info;
      return `<div class="check-row"><div class="check-dot ${m.cls}">${icon(m.icon)}</div><div class="check-main"><div class="check-title">${esc(c.title)}</div><div class="check-detail">${esc(c.detail)}</div></div><span class="badge ${c.status === 'error' ? 'red' : c.status === 'warn' ? 'amber' : c.status === 'pass' ? 'green' : 'blue'}">${m.label}</span></div>`;
    }).join('');

    const srcBadgeCls = isDemo ? 'gray' : (isLocal ? 'teal' : (stale ? 'amber' : 'teal'));
    const srcBadgeText = isDemo ? '合成演示数据' : (isLocal ? `本地工程离线只读 · ${String(snap.local_format || '').toUpperCase()}` : (stale ? '上次同步缓存' : '嘉立创实时同步'));
    const descText = isDemo
      ? `内置演示板：${bw} × ${bh} mm、${stats.layer_count || 2} 层，包含 ${stats.components} 个器件、${stats.nets} 个网络与 ${totalDrc} 条示例 DRC 违规。它不来自任何真实工程，用于完整体验点选、高亮、审查与 AI 联动。`
      : (isLocal
        ? `本地工程离线解析的只读板图（${String(snap.local_format || '本地工程').toUpperCase()}）：${bw} × ${bh} mm、${stats.layer_count || 2} 层，包含 ${stats.components} 个器件、${stats.nets} 个网络、${stats.tracks} 段走线与 ${stats.vias || 0} 个过孔，不需要启动或连接嘉立创 EDA。实时 DRC、编辑器联动与受控修改需连接嘉立创后使用。`
        : (stale
          ? `这是上次从嘉立创 EDA 同步并缓存的板图（${syncText}），包含 ${stats.components} 个器件、${stats.nets} 个网络与 ${stats.tracks} 段走线。重新连接嘉立创会话后可再次同步。`
          : `从嘉立创 EDA 同步的真实板图：${stats.components} 个器件、${stats.nets} 个网络、${stats.tracks} 段走线，DRC 当前 ${totalDrc} 项。点选器件、高亮网络都会同步到嘉立创编辑器。`));

    const suggestions = snap.components || [];
    const firstIc = suggestions.find((c) => /^U\d+/i.test(c.designator || '')) || suggestions[0];
    const suggestPrompt = firstIc ? `请解释 ${firstIc.designator} 的作用、焊盘网络连接和布局注意事项。` : PROMPTS.review;

    const aiMiniCls = aiCfg ? 'ai' : 'warn';
    const aiMiniBadge = aiCfg ? '<span class="badge green">已就绪</span>' : '<span class="badge amber">离线演示</span>';

    root.innerHTML = `<div class="page-inner">
      <div class="page-head">
        <div>
          <div class="eyebrow">Workbench Overview</div>
          <h1 class="page-title">设计总览</h1>
          <p class="page-sub">一块板，一位 AI 副驾。从同步嘉立创工程、读懂板图，到审查与迭代，全部在这台电脑上完成。</p>
        </div>
        <div class="page-actions">
          <button class="btn ghost" type="button" data-action="go-review">${icon('review')}查看审查</button>
          <button class="btn ghost" type="button" data-action="sync-board">${icon('refresh')}${S.ui.syncing ? '同步中…' : '同步嘉立创板图'}</button>
          <button class="btn primary" type="button" data-action="ai-review">${icon('sparkles')}让 AI 审查</button>
        </div>
      </div>

      <div class="metrics-grid">
        <div class="metric-card c-op">
          <div class="metric-ico">${icon('cpu')}</div>
          <div class="metric-main"><div class="metric-value">${stats.components ?? 0}<small>个</small></div><div class="metric-label">器件</div><div class="metric-sub">${stats.pads ?? 0} 个焊盘 · ${stats.free_pads ?? 0} 个独立焊盘</div></div>
        </div>
        <div class="metric-card c-teal">
          <div class="metric-ico">${icon('route')}</div>
          <div class="metric-main"><div class="metric-value">${stats.nets ?? 0}<small>个</small></div><div class="metric-label">网络</div><div class="metric-sub">${stats.vias ?? 0} 个过孔 · ${stats.pours ?? 0} 块铜区</div></div>
        </div>
        <div class="metric-card c-blue">
          <div class="metric-ico">${icon('layers')}</div>
          <div class="metric-main"><div class="metric-value">${fmtNum(stats.track_length_mm ?? 0, 0)}<small>mm</small></div><div class="metric-label">走线总长</div><div class="metric-sub">${stats.tracks ?? 0} 段走线 · ${stats.layer_count ?? 2} 层板</div></div>
        </div>
        <div class="metric-card ${totalDrc > 0 ? 'c-red' : 'c-green'}">
          <div class="metric-ico">${icon(totalDrc > 0 ? 'alert' : 'check')}</div>
          <div class="metric-main"><div class="metric-value">${totalDrc}<small>项</small></div><div class="metric-label">DRC 问题</div><div class="metric-sub">错误 ${errCount} · 警告 ${warnCount} · 预检 ${passChecks}/${checks.length} 通过</div></div>
        </div>
      </div>

      <div class="ov-grid">
        <div class="card bh-card">
          <div class="bh-top">
            <div class="bh-info">
              <div class="bh-badges"><span class="badge ${srcBadgeCls}">${srcBadgeText}</span><span class="badge gray">${bw} × ${bh} mm</span><span class="badge gray">${stats.layer_count ?? 2} 层板</span></div>
              <h2 class="bh-name">${esc(snap.board || '未命名板图')}</h2>
              <p class="bh-desc">${esc(descText)}</p>
              <div class="bh-meta">
                <div class="bh-meta-item"><b>${stats.components ?? 0}</b><span>器件</span></div>
                <div class="bh-meta-item"><b>${stats.nets ?? 0}</b><span>网络</span></div>
                <div class="bh-meta-item"><b>${stats.tracks ?? 0}</b><span>段走线</span></div>
                <div class="bh-meta-item"><b>${fmtTime(snap.synced_at && !isDemo ? snap.synced_at : null)}</b><span>${isDemo ? '内置数据' : '最近同步'}</span></div>
              </div>
              <div class="bh-actions">
                <button class="btn primary" type="button" data-action="go-board">${icon('board')}进入板图工作台</button>
                <button class="btn ghost" type="button" data-action="open-projects">${icon('folder')}打开本地工程</button>
              </div>
            </div>
            <div class="bh-art">${boardArtSvg()}</div>
          </div>
          <div class="flow-steps">
            ${steps.map((st, i) => `<div class="flow-step ${st.cls}"><div class="flow-num">${st.cls === 'done' ? icon('check') : (i + 1)}</div><div class="flow-txt"><div class="flow-title">${st.title}</div><div class="flow-desc">${st.desc}</div></div></div>`).join('')}
          </div>
        </div>

        <div class="card">
          <div class="card-head">
            <div class="card-head-l"><div class="card-ico copper">${icon('plug')}</div><div><div class="card-title">连接状态</div><div class="card-sub">本机桥接 · AI 接口</div></div></div>
            <button class="card-link" type="button" data-action="go-connect">连接中心 ${icon('arrow-right')}</button>
          </div>
          <div class="conn-stack">
            <div class="conn-mini">
              <div class="conn-mini-ico ${connected ? 'ok' : (jlc.installed ? 'warn' : '')}">${icon('plug')}</div>
              <div class="conn-mini-main">
                <div class="conn-mini-title">嘉立创 EDA 专业版 ${connected ? '<span class="badge teal">已连接</span>' : (jlc.installed ? '<span class="badge amber">已安装</span>' : '<span class="badge gray">未安装</span>')}</div>
                <div class="conn-mini-desc">${connected ? esc(att?.title || '会话运行中') + (att?.headless ? ' · headless' : '') : (jlc.installed ? `v${esc(jlc.version || '—')} · ${sess.length} 个会话运行中，尚未连接` : '未检测到 lceda-pro.exe，请到设置里检查路径')}</div>
              </div>
              <div class="conn-mini-actions">
                <button class="btn ghost sm" type="button" data-action="${connected ? 'sync-board' : 'go-connect'}">${connected ? '同步' : '去连接'}</button>
              </div>
            </div>
            <div class="conn-mini">
              <div class="conn-mini-ico ${aiMiniCls}">${icon('sparkles')}</div>
              <div class="conn-mini-main">
                <div class="conn-mini-title">AI 模型接口 ${aiMiniBadge}</div>
                <div class="conn-mini-desc">${esc(aiP.label)} · ${esc(ai.model || '未填写模型')}${aiCfg ? ' · 可调用工具操作工作台' : ' · 缺少 API Key，使用离线演示'}</div>
              </div>
              <div class="conn-mini-actions">
                <button class="btn ghost sm" type="button" data-action="open-settings-ai">配置</button>
              </div>
            </div>
          </div>
          <div class="conn-foot">
            <button class="btn ghost sm" type="button" data-action="open-projects">${icon('folder')}打开工程</button>
            <button class="btn ghost sm" type="button" data-action="refresh-jlc">${icon('refresh')}重新检测</button>
            <button class="btn ghost sm" type="button" data-action="go-connect">${icon('connect')}连接中心</button>
          </div>
        </div>
      </div>

      <div class="ov-grid-2">
        <div class="card">
          <div class="card-head">
            <div class="card-head-l"><div class="card-ico copper">${icon('clipboard')}</div><div><div class="card-title">规则预检</div><div class="card-sub">${checks.length} 项离线快速检查 · 非嘉立创 DRC</div></div></div>
            <button class="card-link" type="button" data-action="go-review">全部审查 ${icon('arrow-right')}</button>
          </div>
          <div class="check-list">${checkRows || '<div class="empty-panel"><span>暂无预检结果</span></div>'}</div>
        </div>
        <div class="card">
          <div class="card-head">
            <div class="card-head-l"><div class="card-ico copper">${icon('sparkles')}</div><div><div class="card-title">AI 快捷指令</div><div class="card-sub">点击直接发给板图右侧的 AI 副驾</div></div></div>
            <button class="card-link" type="button" data-action="go-board">打开副驾 ${icon('arrow-right')}</button>
          </div>
          <div class="prompt-list">
            <button class="prompt-card" type="button" data-action="ai-prompt" data-prompt="${esc(PROMPTS.review)}"><div class="prompt-ico">${icon('review')}</div><div class="prompt-main"><div class="prompt-title">全面审查这块板</div><div class="prompt-desc">DRC + 规则预检 + 按严重程度给出优先级建议</div></div>${icon('arrow-up-right')}</button>
            <button class="prompt-card" type="button" data-action="ai-prompt" data-prompt="${esc(PROMPTS.power)}"><div class="prompt-ico">${icon('bolt')}</div><div class="prompt-main"><div class="prompt-title">检查电源与地网络</div><div class="prompt-desc">走线宽度 · 回流路径 · 去耦布局</div></div>${icon('arrow-up-right')}</button>
            <button class="prompt-card" type="button" data-action="ai-prompt" data-prompt="${esc(PROMPTS.conn)}"><div class="prompt-ico">${icon('route')}</div><div class="prompt-main"><div class="prompt-title">找出未连接与单点网络</div><div class="prompt-desc">连接性风险定位与处理建议</div></div>${icon('arrow-up-right')}</button>
            <button class="prompt-card" type="button" data-action="ai-prompt" data-prompt="${esc(suggestPrompt)}"><div class="prompt-ico">${icon('cpu')}</div><div class="prompt-main"><div class="prompt-title">${firstIc ? `解读 ${esc(firstIc.designator)}` : '解读一个器件'}</div><div class="prompt-desc">${firstIc ? `价值与作用 · ${esc(firstIc.value || firstIc.footprint || '')}` : '先在板图中选择一个器件'}</div></div>${icon('arrow-up-right')}</button>
          </div>
          <div class="ai-note">${icon('sparkles')}<span>${aiCfg ? 'AI 会自动选中器件、高亮网络并联动嘉立创 EDA 视图，再给出针对当前板图的分析。' : '尚未配置 AI API：当前由内置“离线演示回答”驱动，仍可完整体验工具联动与界面流程。'}</span></div>
        </div>
      </div>
    </div>`;
  }

  // ========================================================================
  // 板图左侧上下文面板
  // ========================================================================
  function sortedNets(nets) {
    const rank = (n) => {
      const s = String(n.name || '').toUpperCase();
      if (/GND/.test(s)) return 0;
      if (/VCC|VDD|3V3|5V|12V|VIN|VBAT|VBUS|VREF/.test(s)) return 1;
      return 2;
    };
    return nets.map((n, i) => ({ n, i })).sort((a, b) => rank(a.n) - rank(b.n) || a.i - b.i).map((x) => x.n);
  }

  function sideLayerRows(snap) {
    const rows = [];
    const layers = snap.layers || [];
    const tracks = snap.tracks || [];
    const comps = snap.components || [];
    let copper = layers.filter((l) => l.type === 'copper').sort((a, b) => a.id - b.id);
    if (!copper.length) copper = [{ id: 1, label: '顶层', color: '#ff7e5c' }, { id: 2, label: '底层', color: '#6b9cff' }];
    const colors = ['#ff7e5c', '#6b9cff', '#c084fc', '#2dd4bf', '#f472b6', '#a3e635'];
    copper.forEach((l, i) => {
      const key = String(l.id);
      if (S.ui.layers[key] === undefined) S.ui.layers[key] = true;
      rows.push({ key, label: l.label || (Number(l.id) === 1 ? '顶层' : Number(l.id) === 2 ? '底层' : `内层 ${l.id}`), color: l.color || colors[i % colors.length], count: tracks.filter((t) => Number(t.layer) === Number(l.id)).length, unit: '段' });
    });
    rows.push({ sep: true });
    if (S.ui.layers.silk === undefined) S.ui.layers.silk = true;
    const silkLayer = layers.find((l) => l.type === 'silk');
    rows.push({ key: 'silk', label: silkLayer?.label || '顶层丝印', color: '#e8e2d2', count: comps.filter((c) => c.kind !== 'hole').length, unit: '位号' });
    if (S.ui.layers.outline === undefined) S.ui.layers.outline = true;
    rows.push({ key: 'outline', label: '板框', color: '#ffd166', count: (snap.outline || []).length, unit: '段' });
    if (S.ui.layers.drc === undefined) S.ui.layers.drc = true;
    rows.push({ key: 'drc', label: 'DRC 标记', color: '#ff5f6e', count: Number(snap.drc?.total ?? (snap.drc?.violations || []).length ?? 0), unit: '项', round: true });
    return rows;
  }

  function renderNetList() {
    const box = $('#netList');
    if (!box) return;
    const snap = getSnap();
    if (!snap) { box.innerHTML = ''; return; }
    const q = (S.ui.netQuery || '').trim().toLowerCase();
    const hi = getState().highlighted_net;
    const nets = sortedNets(snap.nets || []).filter((n) => !q || String(n.name || '').toLowerCase().includes(q));
    if (!nets.length) { box.innerHTML = `<div class="net-empty">${q ? '没有匹配的网络' : '当前板图没有网络信息'}</div>`; return; }
    box.innerHTML = nets.map((n) => {
      const c = netColor(n.name, n);
      const active = hi === n.name;
      return `<button type="button" class="net-item ${active ? 'active' : ''}" data-net="${esc(n.name)}" title="${esc(n.name)} · ${n.pin_count ?? 0} 个焊盘"><span class="net-bullet" style="background:${c}"></span><span class="net-name">${esc(n.name)}</span><span class="net-meta">${n.pin_count ?? 0} 脚</span></button>`;
    }).join('');
  }

  const BALANCE_WARN_THRESHOLD = 5;
  const BALANCE_DANGER_THRESHOLD = 2;

  function balanceCurrencySymbol(cur) {
    const c = String(cur || '').toUpperCase();
    if (c === 'CNY' || c === 'RMB') return '¥';
    if (c === 'USD') return '$';
    if (c === 'EUR') return '€';
    return '';
  }

  function fmtBalanceAmount(value, cur) {
    const n = Number(value);
    const val = Number.isFinite(n) ? n.toFixed(2) : '—';
    const sym = balanceCurrencySymbol(cur);
    return sym ? `${sym}${val}` : `${cur || ''} ${val}`.trim();
  }

  function balanceLevelOf(b) {
    if (!b) return 'ok';
    const total = Number(b.total);
    if (b.is_available === false || !Number.isFinite(total) || total <= 0) return 'danger';
    if (total <= BALANCE_DANGER_THRESHOLD) return 'danger';
    if (total < BALANCE_WARN_THRESHOLD) return 'warn';
    return 'ok';
  }

  function balanceCardHtml() {
    const ai = S.settings?.ai || {};
    const b = S.ui.balance || {};
    const configured = !!ai.configured;
    const loading = !!b.loading;
    if (!configured) {
      return `<div class="balance-card compact muted"><div class="balance-empty">${icon('key')}<span>尚未配置 AI 接口，配置后显示余额。</span></div><button class="btn ghost sm balance-config-btn" type="button" data-action="open-settings-ai">${icon('settings')}去配置</button></div>`;
    }
    if (b.state === 'idle' || (loading && !b.data)) {
      return `<div class="balance-card compact muted"><div class="balance-compact-row"><span class="balance-amount sm balance-loading">查询中…</span></div><div class="balance-sub">正在向 ${esc(providerById(ai.provider).label)} 查询余额</div></div>`;
    }
    if (b.state === 'unsupported') {
      return `<div class="balance-card compact muted" title="${esc((b.error && b.error.message) || '当前服务商暂不支持余额自动查询')}"><div class="balance-compact-row"><span class="balance-amount sm">—</span><span class="balance-badge muted">不支持查询</span></div><div class="balance-sub">当前服务商暂不支持余额自动查询，请前往控制台查看</div></div>`;
    }
    if (b.state === 'error' || !b.data) {
      const msg = (b.error && b.error.message) || '余额查询失败';
      const hint = (b.error && b.error.hint) || '';
      return `<div class="balance-card compact danger"><div class="balance-compact-row"><span class="balance-amount sm">—</span><span class="balance-badge danger">查询失败</span></div><div class="balance-warn">${icon('alert')}<span>${esc(msg)}${hint ? ` ${esc(hint)}` : ''}</span></div></div>`;
    }
    const data = b.data;
    const level = balanceLevelOf(data);
    const sym = balanceCurrencySymbol(data.currency) || '';
    const totalText = fmtBalanceAmount(data.total, data.currency);
    const badgeText = level === 'danger' ? (Number(data.total) <= 0 || data.is_available === false ? '余额不可用' : '余额不足') : level === 'warn' ? '余额偏低' : '余额充足';
    const detail = `充值 ${esc(fmtBalanceAmount(data.topped_up, data.currency))} · 赠金 ${esc(fmtBalanceAmount(data.granted, data.currency))}`;
    const timeText = b.ts ? new Date(b.ts).toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' }) : '';
    let warnHtml = '';
    if (level === 'danger') {
      warnHtml = `<div class="balance-warn">${icon('alert')}<span>${data.is_available === false || Number(data.total) <= 0 ? '账户余额已不可用，请立即前往服务商控制台充值，否则 AI 对话会失败。' : `余额已不足 ${esc(sym)}${BALANCE_DANGER_THRESHOLD}，请尽快充值，避免分析中途中断。`}</span></div>`;
    } else if (level === 'warn') {
      warnHtml = `<div class="balance-warn">${icon('alert')}<span>余额低于 ${esc(sym)}${BALANCE_WARN_THRESHOLD}，建议及时充值，避免分析中途中断。</span></div>`;
    }
    const tip = `${providerById(ai.provider).label} · ${ai.model || '模型未设置'} · ${detail}${timeText ? ` · 更新 ${timeText}` : ''}`;
    return `<div class="balance-card compact ${level}" title="${esc(tip)}">
      <div class="balance-compact-row">
        <span class="balance-amount sm" title="API 账户总余额">${esc(totalText)}</span>
        <span class="balance-badge ${level}">${esc(badgeText)}</span>
        <span class="balance-provider">${esc(providerById(ai.provider).label)}</span>
      </div>
      <div class="balance-sub">${detail}${timeText ? ` · ${esc(timeText)}` : ''}${loading ? ' · 刷新中' : ''}</div>
      ${warnHtml}
    </div>`;
  }

  function balanceSideBlockHtml() {
    const ai = S.settings?.ai || {};
    const loading = !!S.ui.balance?.loading;
    return `<div class="side-block balance-side-block">
      <div class="side-head">
        <span class="side-title">API 余额</span>
        ${ai.configured
          ? `<button class="side-action" type="button" data-action="refresh-balance" ${loading ? 'disabled' : ''}>${loading ? '<span class="mini-spin"></span>查询中' : `${icon('refresh')}刷新`}</button>`
          : `<button class="side-action" type="button" data-action="open-settings-ai">${icon('settings')}去配置</button>`}
      </div>
      <div id="balanceCard">${balanceCardHtml()}</div>
    </div>`;
  }

  function renderBalance() {
    if (!$('#balanceCard') && $('#boardSide')) {
      renderBoardSide();
      return;
    }
    const box = $('#balanceCard');
    if (box) box.innerHTML = balanceCardHtml();
    const btn = document.querySelector('[data-action="refresh-balance"]');
    if (btn) {
      btn.disabled = !!S.ui.balance?.loading;
      btn.innerHTML = S.ui.balance?.loading ? '<span class="mini-spin"></span>查询中' : `${icon('refresh')}刷新`;
    }
  }

  async function refreshBalance(manual = false) {
    if (S.ui.balance?.loading) return;
    const ai = S.settings?.ai || {};
    if (!ai.configured) {
      S.ui.balance = { state: 'unconfigured', loading: false, data: null, error: null, ts: 0 };
      renderBalance();
      return;
    }
    const prev = S.ui.balance || {};
    S.ui.balance = { ...prev, loading: true };
    renderBalance();
    try {
      const res = await apiGet('/api/ai/balance');
      if (res && res.ok && res.balance) {
        const b = res.balance;
        const level = balanceLevelOf(b);
        S.ui.balance = { state: 'ok', loading: false, data: b, error: null, ts: Date.now(), level };
        if (level === 'ok') {
          S.ui.balanceWarned = false;
        } else if (!S.ui.balanceWarned) {
          S.ui.balanceWarned = true;
          toast(`API 余额${level === 'danger' ? '不足' : '偏低'}：${fmtBalanceAmount(b.total, b.currency)}，请及时充值`, 'warn', 6000);
        }
      } else if (res && res.error && res.error.code === 'BALANCE_UNSUPPORTED') {
        S.ui.balance = { state: 'unsupported', loading: false, data: null, error: res.error, ts: 0 };
      } else {
        const error = (res && res.error) || { message: '余额查询失败' };
        S.ui.balance = { state: 'error', loading: false, data: null, error, ts: 0 };
        if (manual) toast('余额查询失败：' + (error.message || '未知错误'), 'error', 4500);
      }
    } catch (err) {
      S.ui.balance = { state: 'error', loading: false, data: null, error: { message: err.message || '请求失败' }, ts: 0 };
      if (manual) toast('余额查询失败：' + (err.message || String(err)), 'error', 4500);
    }
    renderBalance();
  }

  function skillConstraintHtml() {
    const jlc = S.jlc || {};
    const skill = jlc.easyeda_skill || {};
    const installed = !!skill.installed;
    const enabled = installed && skill.enabled !== false;
    const busy = !!S.ui.skillBusy;
    const warnHtml = !installed
      ? `<div class="skill-doc-warn">未找到 <span class="mono">skills/easyeda-api/SKILL.md</span>，请确认技能目录完整。</div>`
      : '';
    return `<div class="skill-constraint-row">
      <span class="side-title">画板约束</span>
      <button class="skill-toggle inline" type="button" role="switch" aria-checked="${enabled ? 'true' : 'false'}" data-action="skill-toggle" ${(busy || !installed) ? 'disabled' : ''} title="${enabled ? '点击停用该技能' : '点击启用该技能'}">
        <span class="skill-switch ${enabled ? 'on' : ''}"><span class="skill-knob"></span></span>
        <span class="skill-toggle-text"><b>是否启用这个技能：${busy ? '切换中…' : (enabled ? '已启用' : '未启用')}</b></span>
      </button>
    </div>${warnHtml}`;
  }

  function renderAiTools() {
    const box = $('#aiSideTools');
    if (!box) return;
    box.innerHTML = skillConstraintHtml();
  }

  // ========================================================================
  // 原理图只读查看器（左侧对照）
  // ========================================================================
  class SchematicViewer {
    constructor(canvas, wrap) {
      this.canvas = canvas;
      this.wrap = wrap;
      this.ctx = canvas ? canvas.getContext('2d') : null;
      this.data = null;
      this.cssW = 0; this.cssH = 0; this.dpr = 1;
      this.view = { s: 1, ox: 0, oy: 0, fit: 1 };
      this._fitted = false;
      this.drag = null;
      if (canvas) {
        this._bind();
        try {
          this.ro = new ResizeObserver(() => this.resize());
          this.ro.observe(wrap);
        } catch (e) { /* ignore */ }
      }
    }

    setPage(payload, { fit = true } = {}) {
      this.data = payload && payload.page ? payload : null;
      if (fit) this._fitted = false;
      if (this.cssW > 0) {
        if (!this._fitted) this.fit(); else this.draw();
      }
      this._updateChrome();
    }

    resize() {
      if (!this.canvas || !this.wrap) return;
      const cw = this.wrap.clientWidth, ch = this.wrap.clientHeight;
      if (cw < 10 || ch < 10) return;
      if (cw === this.cssW && ch === this.cssH) return;
      const oldW = this.cssW, oldH = this.cssH;
      this.cssW = cw; this.cssH = ch;
      this.dpr = Math.min(window.devicePixelRatio || 1, 2);
      this.canvas.width = Math.round(cw * this.dpr);
      this.canvas.height = Math.round(ch * this.dpr);
      if (!this._fitted) { if (this.data) this.fit(); }
      else {
        this.view.ox += (cw - oldW) / 2;
        this.view.oy += (ch - oldH) / 2;
        this.draw(); this._updateChrome();
      }
    }

    onShow(refit = false) {
      this.resize();
      if ((refit || !this._fitted) && this.data) this.fit();
      else { this.draw(); this._updateChrome(); }
    }

    _bounds() {
      const p = this.data?.page;
      const b = p?.bounds;
      if (Array.isArray(b) && b.length === 4) {
        return { minX: Number(b[0]) || 0, minY: Number(b[1]) || 0, maxX: Number(b[2]) || 100, maxY: Number(b[3]) || 100 };
      }
      return { minX: 0, minY: 0, maxX: 100, maxY: 100 };
    }

    fit() {
      if (!this.data || !this.canvas || this.cssW < 10 || this.cssH < 10) return;
      const b = this._bounds();
      const bw = Math.max(b.maxX - b.minX, 1), bh = Math.max(b.maxY - b.minY, 1);
      const pad = Math.min(40, Math.max(14, Math.min(this.cssW, this.cssH) * 0.07));
      const s = Math.max(0.0005, Math.min((this.cssW - pad * 2) / bw, (this.cssH - pad * 2) / bh));
      const ox = (this.cssW - bw * s) / 2 - b.minX * s;
      const oy = (this.cssH - bh * s) / 2 - b.minY * s;
      this.view.fit = s; this.view.s = s; this.view.ox = ox; this.view.oy = oy;
      this._fitted = true;
      this.draw(); this._updateChrome();
    }

    zoomBy(factor, cx = null, cy = null) {
      if (!this.data || this.cssW < 10) return;
      const mx = cx == null ? this.cssW / 2 : cx;
      const my = cy == null ? this.cssH / 2 : cy;
      const old = this.view.s;
      const ns = clamp(old * factor, Math.max(0.02, this.view.fit * 0.15), this.view.fit * 40);
      if (Math.abs(ns - old) < 1e-9) return;
      const wx = (mx - this.view.ox) / old, wy = (my - this.view.oy) / old;
      this.view.s = ns;
      this.view.ox = mx - wx * ns;
      this.view.oy = my - wy * ns;
      this.draw(); this._updateChrome();
    }

    _screen(x, y) {
      return [Number(x || 0) * this.view.s + this.view.ox, Number(y || 0) * this.view.s + this.view.oy];
    }

    draw() {
      const ctx = this.ctx;
      if (!ctx || !this.canvas) return;
      const W = this.cssW, H = this.cssH;
      if (W < 4 || H < 4) return;
      ctx.setTransform(this.dpr, 0, 0, this.dpr, 0, 0);
      ctx.clearRect(0, 0, W, H);
      if (!this.data || !this.data.available) return;
      const p = this.data.page || {};
      const s = this.view.s;
      const P = (x, y) => this._screen(x, y);

      // 图页边框
      const fr = p.frame;
      if (fr && fr.x1 != null && !fr.rendered) {
        const a = P(fr.x1, fr.y1), b = P(fr.x2, fr.y2);
        ctx.save();
        ctx.strokeStyle = 'rgba(120, 145, 180, 0.22)';
        ctx.lineWidth = 1;
        ctx.setLineDash([5, 5]);
        ctx.strokeRect(a[0], a[1], b[0] - a[0], b[1] - a[1]);
        ctx.restore();
      }

      // 图元形状（元件符号）
      for (const sh of (p.shapes || [])) {
        ctx.save();
        ctx.strokeStyle = sh.stroke || '#9fb0c7';
        ctx.fillStyle = sh.fill || 'transparent';
        ctx.lineWidth = Math.max(1, Math.min(2.4, Number(sh.width || 1.3) * Math.max(0.8, Math.min(1.6, s * 0.55))));
        ctx.lineJoin = 'round'; ctx.lineCap = 'round';
        if (sh.type === 'rect') {
          const a = P(sh.x1, sh.y1), b = P(sh.x2, sh.y2);
          const rx = Math.min(2, Math.abs(b[0] - a[0]) / 2), ry = Math.min(2, Math.abs(b[1] - a[1]) / 2);
          if (sh.fill && sh.fill !== 'transparent') {
            ctx.fillStyle = sh.fill; ctx.beginPath(); ctx.roundRect(a[0], a[1], b[0] - a[0], b[1] - a[1], Math.min(rx, ry)); ctx.fill();
          }
          ctx.strokeRect(a[0], a[1], b[0] - a[0], b[1] - a[1]);
        } else if (sh.type === 'poly') {
          const pts = (sh.points || []).map((q) => P(q[0], q[1]));
          if (pts.length < 2) { ctx.restore(); continue; }
          ctx.beginPath(); ctx.moveTo(pts[0][0], pts[0][1]);
          for (let i = 1; i < pts.length; i++) ctx.lineTo(pts[i][0], pts[i][1]);
          if (sh.closed) ctx.closePath();
          if (sh.fill && sh.fill !== 'transparent') { ctx.fillStyle = sh.fill; ctx.fill(); }
          ctx.stroke();
        } else if (sh.type === 'circle') {
          const c = P(sh.cx, sh.cy); const r = Math.max(1, Number(sh.r || 1) * s);
          ctx.beginPath(); ctx.arc(c[0], c[1], r, 0, PI2);
          if (sh.fill && sh.fill !== 'transparent') { ctx.fillStyle = sh.fill; ctx.fill(); }
          ctx.stroke();
        }
        ctx.restore();
      }

      // 导线
      ctx.save();
      ctx.strokeStyle = '#73c6f0';
      ctx.lineWidth = Math.max(1.1, Math.min(2.2, s * 0.55 + 0.7));
      ctx.lineCap = 'round'; ctx.lineJoin = 'round';
      ctx.beginPath();
      for (const w of (p.wires || [])) {
        if (!Array.isArray(w) || w.length < 4) continue;
        const a = P(w[0], w[1]), b = P(w[2], w[3]);
        ctx.moveTo(a[0], a[1]); ctx.lineTo(b[0], b[1]);
      }
      ctx.stroke();
      ctx.restore();

      // 引脚
      ctx.save();
      for (const pin of (p.pins || [])) {
        const a = P(pin.x, pin.y), b = P(pin.x2, pin.y2);
        ctx.strokeStyle = '#d8a56d';
        ctx.lineWidth = Math.max(1.1, Math.min(2.2, s * 0.5 + 0.7));
        ctx.beginPath(); ctx.moveTo(a[0], a[1]); ctx.lineTo(b[0], b[1]); ctx.stroke();
        ctx.fillStyle = '#f0b77d';
        ctx.beginPath(); ctx.arc(a[0], a[1], 2.0, 0, PI2); ctx.fill();
      }
      ctx.restore();

      // 文字（按优先级绘制；缩得很小时隐藏次要属性，放大后自动出现，避免小分屏里互相重叠）
      const kindRank = { ref: 0, net: 1, text: 2, pin: 3, value: 4, attr: 5, frame: 6 };
      const items = (p.texts || []).slice().sort((a, b) => (kindRank[a.kind] ?? 4) - (kindRank[b.kind] ?? 4));
      const placedBoxes = [];
      const drawText = (t) => {
        const rawTxt = String(t.text || '').trim();
        if (!rawTxt) return;
        const kind = String(t.kind || 'text');
        if (kind === 'frame' && s < 0.34) return;
        if (kind === 'attr' && s < 0.43) return;
        if (kind === 'pin' && s < 0.4) return;
        if (kind === 'value' && s < 0.3) return;
        if ((kind === 'ref' || kind === 'net') && s < 0.18) return;
        const at = P(t.x, t.y);
        if (at[0] < -240 || at[0] > W + 240 || at[1] < -80 || at[1] > H + 80) return;
        const size = Math.max(5.4, Math.min(24, Number(t.size || 8) * s * 1.05));
        const align = String(t.align || 'CENTER_MIDDLE');
        const hAlign = align.startsWith('LEFT') ? 'left' : (align.startsWith('RIGHT') ? 'right' : 'center');
        const vAlign = align.endsWith('TOP') ? 'top' : (align.endsWith('BOTTOM') ? 'alphabetic' : 'middle');
        const lines = rawTxt.split(/\r?\n/);
        const lineH = size * 1.18;
        ctx.save();
        ctx.font = `${kind === 'ref' ? '600 ' : ''}${size.toFixed(1)}px ${FONT_SANS}`;
        ctx.fillStyle = t.color || (kind === 'net' ? '#7dd3fc' : '#dbe6f7');
        ctx.textAlign = hAlign;
        ctx.textBaseline = vAlign;
        const rot = Number(t.rotation || 0) * Math.PI / 180;
        // 屏幕包围盒：低优先级文字与已绘文字重叠时跳过，用户放大后自然显示完整属性
        const maxLen = Math.max(...lines.map((ln) => ln.length), 1);
        const boxW = maxLen * size * 0.62;
        const boxH = Math.max(size, (lines.length - 1) * lineH + size);
        let left = at[0];
        if (hAlign === 'right') left = at[0] - boxW;
        else if (hAlign === 'center') left = at[0] - boxW / 2;
        let top = at[1] - boxH / 2;
        if (vAlign === 'top') top = at[1];
        else if (vAlign === 'alphabetic') top = at[1] - size * 0.95;
        if (kind !== 'ref' && kind !== 'net' && kind !== 'text') {
          const pad = 1.2;
          let overlap = false;
          for (const b of placedBoxes) {
            const ix = Math.min(left + boxW, b.x + b.w) - Math.max(left, b.x);
            const iy = Math.min(top + boxH, b.y + b.h) - Math.max(top, b.y);
            if (ix > pad && iy > pad) { overlap = true; break; }
          }
          if (overlap) { ctx.restore(); return; }
        }
        placedBoxes.push({ x: left, y: top, w: boxW, h: boxH });
        if (Math.abs(rot) > 0.001) {
          ctx.translate(at[0], at[1]); ctx.rotate(rot);
          for (let i = 0; i < lines.length; i++) ctx.fillText(lines[i], 0, i * lineH);
        } else {
          for (let i = 0; i < lines.length; i++) ctx.fillText(lines[i], at[0], at[1] + i * lineH);
        }
        ctx.restore();
      };
      for (const t of items) drawText(t);
    }

    _updateChrome() {
      const hud = $('#schHud'), chip = $('#schChip'), empty = $('#schEmpty'), emptyText = $('#schEmptyText'), loading = $('#schLoading');
      const available = !!(this.data && this.data.available);
      if (empty) empty.classList.toggle('hidden', available);
      if (emptyText && !available) emptyText.textContent = (this.data && this.data.note) || '连接嘉立创工程或打开本地工程后，可在这里对照查看原理图。';
      if (loading && !S.ui.docsLoading && !S.ui.schLoading) loading.classList.add('hidden');
      const sh = this.data?.sheet || {};
      const pg = this.data?.page || {};
      const st = pg.stats || {};
      if (chip) {
        const label = sh.label || [sh.schematic_name, sh.title].filter(Boolean).join(' · ') || sh.title || '原理图';
        const src = this.data?.source === 'jlc' ? '嘉立创实时' : (this.data?.source === 'local' ? '本地只读' : '');
        chip.innerHTML = `<b>${esc(label)}</b>${src ? `<span class="sep">·</span><span>${esc(src)}</span>` : ''}`;
      }
      if (hud) {
        const zoom = this.view.fit > 0 ? Math.round(this.view.s / this.view.fit * 100) : 0;
        hud.textContent = available ? `${st.components ?? 0} 元件 · ${st.wires ?? 0} 导线 · ${zoom}%` : '—';
      }
    }

    _bind() {
      const c = this.canvas;
      c.addEventListener('wheel', (e) => {
        if (!this.data) return;
        e.preventDefault();
        const rect = c.getBoundingClientRect();
        const factor = Math.exp(-e.deltaY * 0.0014);
        this.zoomBy(factor, e.clientX - rect.left, e.clientY - rect.top);
      }, { passive: false });
      c.addEventListener('pointerdown', (e) => {
        if (!this.data || e.button !== 0) return;
        c.setPointerCapture?.(e.pointerId);
        this.drag = { x: e.clientX, y: e.clientY, ox: this.view.ox, oy: this.view.oy };
        c.classList.add('dragging');
      });
      c.addEventListener('pointermove', (e) => {
        if (!this.drag) return;
        this.view.ox = this.drag.ox + (e.clientX - this.drag.x);
        this.view.oy = this.drag.oy + (e.clientY - this.drag.y);
        this.draw();
      });
      const endDrag = (e) => {
        if (!this.drag) return;
        this.drag = null;
        c.classList.remove('dragging');
        try { c.releasePointerCapture?.(e.pointerId); } catch (_) { /* ignore */ }
      };
      c.addEventListener('pointerup', endDrag);
      c.addEventListener('pointercancel', endDrag);
      c.addEventListener('dblclick', () => this.fit());
    }
  }

  function docsSignature(docs) {
    if (!docs) return '';
    return [
      docs.source || docs.format || '',
      docs.project_uuid || '',
      docs.file_path || '',
      ...(docs.pcbs || []).map((p) => p.uuid),
      ...(docs.sheets || []).map((s) => s.uuid),
    ].join('|');
  }

  function renderDocSelectors() {
    const docs = S.ui.docs || {};
    const snap = getSnap() || {};
    const pcbs = docs.pcbs || [];
    const pcbSel = $('#pcbDocSelect');
    const meta = $('#pcbDocMeta');
    if (pcbSel) {
      if (!pcbs.length) {
        pcbSel.innerHTML = '<option value="">当前快照（未列出多 PCB）</option>';
        pcbSel.disabled = true;
      } else {
        pcbSel.innerHTML = pcbs.map((p) => {
          const board = p.board ? `${p.board} / ` : '';
          return `<option value="${esc(p.uuid)}">${esc(board + (p.title || p.name || 'PCB'))}</option>`;
        }).join('');
        const active = String(docs.current_pcb_uuid || snap.pcb_uuid || '');
        const found = pcbs.find((p) => String(p.uuid) === active);
        if (found) pcbSel.value = active;
        else if (pcbs[0]) pcbSel.value = pcbs[0].uuid;
        pcbSel.disabled = pcbs.length <= 1 || docs.source === 'cached' || (!docs.source && !docs.format);
      }
    }
    if (meta) {
      if (docs.source === 'local') meta.textContent = `${pcbs.length} 块 PCB · 离线只读`;
      else if (docs.source === 'jlc') meta.textContent = `${pcbs.length} 块 PCB · 实时`;
      else meta.textContent = '缓存快照';
    }

    const sheets = docs.sheets || [];
    const schSel = $('#schDocSelect');
    if (schSel) {
      if (!sheets.length) {
        schSel.innerHTML = '<option value="">暂无原理图</option>';
        schSel.disabled = true;
      } else {
        const groups = docs.schematics || [];
        const known = new Set();
        let html = '';
        for (const g of groups) {
          const gs = (g.sheets || []).filter((s) => s.uuid);
          if (!gs.length) continue;
          known.add(g.uuid);
          html += `<optgroup label="${esc(g.name || '原理图')}">` + gs.map((s) =>
            `<option value="${esc(s.uuid)}">${esc(s.title || s.name || '图页')}</option>`
          ).join('') + '</optgroup>';
        }
        const rest = sheets.filter((s) => s.uuid && !known.has(s.schematic_uuid));
        if (rest.length) {
          html += '<optgroup label="其他图页">' + rest.map((s) =>
            `<option value="${esc(s.uuid)}">${esc((s.schematic_name ? s.schematic_name + ' · ' : '') + (s.title || s.name || '图页'))}</option>`
          ).join('') + '</optgroup>';
        }
        schSel.innerHTML = html || '<option value="">暂无原理图</option>';
        const cur = sheets.find((s) => String(s.uuid) === String(S.ui.schSheet || ''));
        if (cur) schSel.value = cur.uuid;
        else if (sheets[0]) schSel.value = sheets[0].uuid;
        schSel.disabled = sheets.length <= 1;
      }
    }
  }

  async function loadSchematic(sheetId) {
    const target = String(sheetId || '').trim();
    if (!target) {
      S.ui.schSheet = '';
      S.ui.schLoading = false;
      $('#schLoading')?.classList.add('hidden');
      if (S.schViewer) {
        S.schViewer.data = null;
        S.schViewer._updateChrome();
      }
      return;
    }
    S.ui.schSheet = target;
    S.ui.schLoading = true;
    const seq = ++S.ui.schSeq;
    const loadEl = $('#schLoading');
    if (loadEl) loadEl.classList.remove('hidden');
    try {
      const data = await apiGet('/api/schematic?sheet=' + encodeURIComponent(target));
      if (seq !== S.ui.schSeq) return;
      if (S.schViewer) S.schViewer.setPage(data || {}, { fit: true });
      const sel = $('#schDocSelect');
      if (sel && target) sel.value = target;
    } catch (err) {
      if (seq !== S.ui.schSeq) return;
      if (S.schViewer) S.schViewer.setPage({ available: false, source: '', sheet: {}, note: '加载原理图失败：' + (err.message || String(err)) }, { fit: true });
    } finally {
      if (seq === S.ui.schSeq) {
        S.ui.schLoading = false;
        if (loadEl) loadEl.classList.add('hidden');
      }
    }
  }

  async function refreshProjectDocs({ forceSchematic = false } = {}) {
    const seq = ++S.ui.docsSeq;
    S.ui.docsLoading = true;
    const spin = $('#schLoading');
    spin?.classList.remove('hidden');
    try {
      const docs = await apiGet('/api/project/docs');
      if (seq !== S.ui.docsSeq) return;
      if (!docs || docs.ok === false) throw new Error(docs?.error?.message || '读取工程文档清单失败');
      S.ui.docsLoading = false;
      S.ui.docs = docs;
      renderDocSelectors();
      const sig = docsSignature(docs);
      const docChanged = sig !== S.ui.docsSig;
      S.ui.docsSig = sig;
      const sheets = docs.sheets || [];
      const still = sheets.find((s) => String(s.uuid) === String(S.ui.schSheet || ''));
      const next = still || sheets[0] || null;
      if (!next) {
        await loadSchematic('');
        return;
      }
      if (forceSchematic || docChanged || !still) {
        await loadSchematic(next.uuid);
      } else if (S.schViewer && !S.schViewer.data) {
        await loadSchematic(next.uuid);
      }
    } catch (err) {
      if (seq !== S.ui.docsSeq) return;
      S.ui.docsLoading = false;
      S.ui.docs = { ok: true, source: 'cached', pcbs: [], schematics: [], sheets: [], note: '读取工程文档清单失败：' + (err.message || String(err)) };
      renderDocSelectors();
      if (S.schViewer) S.schViewer.setPage({ available: false, source: '', sheet: {}, note: '读取工程文档清单失败：' + (err.message || String(err)) }, { fit: true });
    }
  }

  function applyBoardMode() {
    const ws = $('#docWorkspace');
    if (!ws) return;
    const mode = S.ui.schMode === 'schematic' ? 'schematic' : 'pcb';
    ws.classList.toggle('mode-schematic', mode === 'schematic');
    ws.classList.toggle('mode-pcb', mode === 'pcb');
    ws.classList.toggle('sch-collapsed', mode === 'pcb' && !!S.ui.schCollapsed);
    $$('#viewModeSeg button').forEach((b) => b.classList.toggle('active', b.dataset.mode === mode));
    const tg = $('#btnToggleSchematic');
    if (tg) {
      tg.classList.toggle('hidden', mode === 'schematic');
      const sp = tg.querySelector('span');
      if (sp) sp.textContent = S.ui.schCollapsed ? '展开原理图' : '收起原理图';
      tg.title = S.ui.schCollapsed ? '在左侧展开原理图对照' : '收起左侧原理图，放大 PCB 视图';
    }
    const note = $('#stageModeNote');
    if (note) {
      note.textContent = mode === 'schematic'
        ? '原理图只读对照 · 右侧可切回 PCB 分屏'
        : (S.ui.schCollapsed ? 'PCB 全宽分析 · 与嘉立创 EDA 并行' : '与嘉立创 EDA 并行 · 左侧原理图对照 / 右侧 PCB 分析');
    }
    requestAnimationFrame(() => {
      if (S.schViewer) S.schViewer.onShow(true);
      if (S.viewer) { S.viewer.resize(); S.viewer.fit(false); }
    });
  }

  function setBoardMode(mode) {
    S.ui.schMode = mode === 'schematic' ? 'schematic' : 'pcb';
    applyBoardMode();
  }

  async function selectPcbDoc(pcbUuid) {
    const target = String(pcbUuid || '').trim();
    const cur = String(getSnap()?.pcb_uuid || '');
    if (!target || target === cur) return;
    showStageLoading(true, '正在切换 PCB…', '在嘉立创 EDA 中打开并同步所选 PCB 文档');
    try {
      const res = await apiPost('/api/board/select', { pcb_uuid: target });
      if (!res || !res.ok) throw new Error(res?.error?.message || '切换 PCB 失败');
      if (res.jlc) S.jlc = { ...S.jlc, ...res.jlc };
      if (res.docs) {
        S.ui.docs = res.docs;
        S.ui.docsSig = docsSignature(res.docs);
        renderDocSelectors();
        const s = res.board?.snapshot || {};
        S.ui.boardDocKey = [s.source || '', s.project_path || '', s.project_uuid || '', s.pcb_uuid || ''].join('|');
      }
      applyBoardPayload(res.board, { fit: true });
      const name = res.board?.snapshot?.board || res.board?.snapshot?.pcb_name || 'PCB';
      toast(`已切换到「${name}」`, 'success', 3200);
    } catch (err) {
      toast('切换 PCB 失败：' + (err.message || String(err)), 'error', 5200);
      renderDocSelectors();
    } finally {
      showStageLoading(false);
    }
  }

  function renderBoardSide() {
    const el = $('#boardSide');
    if (!el) return;
    const snap = getSnap();
    if (!snap) { el.innerHTML = ''; renderAiTools(); return; }
    const stats = snap.stats || {};
    const src = sourceInfo();
    const isDemo = snap.source === 'demo';
    const isLocal = isLocalSnapshot(snap);
    const stale = !!getState().stale;
    const w = fmtNum(stats.board_w_mm ?? milToMm(snap.bounds?.w));
    const h = fmtNum(stats.board_h_mm ?? milToMm(snap.bounds?.h));
    const rows = sideLayerRows(snap);
    const syncText = isDemo ? '内置演示数据 · 不来自真实工程' : (isLocal ? `离线解析于 ${fmtTime(snap.synced_at)} · 只读` : (stale ? `缓存于 ${fmtTime(snap.synced_at)} · 等待重新连接` : `同步于 ${fmtTime(snap.synced_at)}`));
    const layersHtml = rows.map((r) => {
      if (r.sep) return '<div class="layer-sep"></div>';
      const on = S.ui.layers[r.key] !== false;
      return `<button type="button" class="layer-row ${on ? '' : 'off'}" data-layer-toggle="${r.key}" title="${on ? '点击隐藏' : '点击显示'}${esc(r.label)}"><span class="layer-dot ${r.round ? 'round' : ''}" style="background:${r.color}"></span><span class="layer-name">${esc(r.label)}</span><span class="layer-count">${r.count} ${r.unit}</span><span class="layer-eye">${icon(on ? 'eye' : 'eye-off')}</span></button>`;
    }).join('');
    el.innerHTML = `
      <div class="side-block newproj-side-block">
        <button class="newproj-btn" type="button" data-action="new-project" title="同时在本地和嘉立创 EDA 新建同名工程">
          <span class="newproj-ico">${icon('plus')}</span>
          <span class="newproj-text"><b>新建工程</b><small>本地目录 + 嘉立创 EDA 同步创建</small></span>
        </button>
      </div>
      <div class="side-block">
        <div class="side-head"><span class="side-title">当前板图</span><button class="side-action" type="button" data-action="open-projects">${icon('folder')}切换</button></div>
        <div class="info-card">
          <div class="info-board">${esc(snap.board || '未命名板图')}</div>
          <div class="info-proj">${esc(snap.title || '—')} <span class="badge ${isDemo ? 'gray' : (isLocal ? 'teal' : (stale ? 'amber' : 'teal'))}">${src.text}</span></div>
          <div class="info-grid">
            <div class="info-cell"><span>板框尺寸</span><b>${w} × ${h} mm</b></div>
            <div class="info-cell"><span>层数</span><b>${stats.layer_count ?? 2} 层板</b></div>
          </div>
          <div class="info-sync">${icon('clock')}<span>${esc(syncText)}</span></div>
        </div>
      </div>
      ${balanceSideBlockHtml()}
      <div class="side-block">
        <div class="side-head"><span class="side-title">图层与标记</span><button class="side-action" type="button" data-action="layers-all-on">${icon('eye')}全部显示</button></div>
        <div class="layer-list">${layersHtml}</div>
      </div>
      <div class="side-block">
        <div class="side-head"><span class="side-title">网络 · ${(snap.nets || []).length}</span>${getState().highlighted_net ? `<button class="side-action" type="button" data-action="clear-focus">${icon('x')}清除高亮</button>` : '<span class="side-action" style="pointer-events:none">点击高亮</span>'}</div>
        <div class="net-search">${icon('search')}<input type="text" id="netSearch" value="${esc(S.ui.netQuery)}" placeholder="搜索网络名…" autocomplete="off" spellcheck="false"></div>
        <div class="net-list" id="netList"></div>
      </div>
      <div class="side-tip">${icon('info')}<span>${isDemo ? '这是合成演示板，点选器件、高亮网络都在本地完成，不会操作任何嘉立创工程。' : (isLocal ? '这是本地工程离线只读板图：点选器件、高亮网络、查看铺铜都在本地完成，不会联动或修改嘉立创 EDA 工程；实时 DRC 与 AI 改板需先连接嘉立创。' : '点击网络可高亮；点选器件或 DRC 标记时，会同步在嘉立创 EDA 中定位视图。')}</span></div>`;
    renderNetList();
    renderAiTools();
    renderPourLegend();
  }

  // ==========================================================================
  // 画布周边 UI
  // ==========================================================================
  // ========================================================================
  function updateHudText() {
    const v = S.viewer, snap = getSnap();
    if (!v || !snap) return;
    const zoomPct = Math.round((v.view.s / Math.max(v.view.fit, 1e-6)) * 100);
    const z = $('#hudZoom');
    if (z) z.textContent = `缩放 ${zoomPct}%`;
    const layersEl = $('#hudLayers');
    if (layersEl) {
      const L = S.ui.layers;
      const vis = [];
      (snap.layers || []).filter((l) => l.type === 'copper').sort((a, b) => a.id - b.id).forEach((l) => {
        if (L[String(l.id)] !== false) vis.push(l.id === 1 ? '顶层' : l.id === 2 ? '底层' : (l.label || `层${l.id}`));
      });
      if (!vis.length) vis.push('铜层隐藏');
      if (L.silk !== false) vis.push('丝印');
      if (L.drc !== false) vis.push('DRC');
      layersEl.textContent = vis.join(' · ');
    }
  }

  function renderPourLegend() {
    const box = $('#pourLegend');
    if (!box) return;
    const snap = getSnap();
    const poursAll = (snap && Array.isArray(snap.pours)) ? snap.pours : [];
    const blocks = pourBlocksOf(snap);
    if (!poursAll.length) {
      box.className = 'pour-legend hidden';
      box.innerHTML = '';
      return;
    }
    const L = S.ui.layers || {};
    const hiddenPours = S.ui.hiddenPours || {};
    const itemHtml = blocks.map((b) => {
      const layerOff = L[String(b.layer)] === false;
      const regionOff = !!hiddenPours[b.key];
      const off = layerOff || regionOff;
      const areaTxt = b.area > 0 ? `${fmtNum(b.area, b.area >= 100 ? 0 : 1)} mm²` : '';
      const stateTxt = layerOff ? '该层已隐藏' : (regionOff ? '已排除，点击显示' : '点击排除该铜区');
      const tip = `${b.source === 'fill' ? '实心填充铜皮' : (b.pourName || b.pourId || '铺铜')}${b.fillId ? ` · ${b.fillId}` : ''}${b.net ? ` · ${b.net}` : ''} · ${stateTxt}`;
      return `<button type="button" class="pour-legend-item ${off ? 'off' : ''}" data-pour-toggle="${esc(b.key)}" aria-pressed="${off ? 'false' : 'true'}" title="${esc(tip)}">
        <span class="pour-dot" style="background:${b.color}"></span>
        <b>${esc(pourLayerLabel(b.layer))}铜区 ${b.idx + 1}</b>
        ${b.net ? `<span class="pour-net">${esc(b.net)}</span>` : ''}
        <span class="pour-area">${off ? (layerOff ? '层隐藏' : '已排除') : esc(areaTxt)}</span>
        <span class="pour-eye">${icon(off ? 'eye-off' : 'eye')}</span>
      </button>`;
    }).join('');
    const emptyZones = poursAll.filter((p) => !(Array.isArray(p.fills) && p.fills.length)).length;
    const topCount = blocks.filter((b) => b.layer === 1).length;
    const botCount = blocks.filter((b) => b.layer === 2).length;
    const layerSplit = [
      topCount ? `顶层 ${topCount} 块` : '',
      botCount ? `底层 ${botCount} 块` : '',
    ].filter(Boolean).join(' · ');
    box.className = 'pour-legend';
    box.innerHTML = `<div class="pour-legend-head">
        <span>铺铜 / 铜皮分布 · ${blocks.length ? `${blocks.length} 块` : '未填充'}</span>
        <span class="pour-legend-tip">${layerSplit || '实心=铺铜 · 留空=避让'}</span>
      </div>
      ${itemHtml || `<div class="pour-legend-empty">已读取到 ${poursAll.length} 个铺铜边框，但未读取到实际铺铜填充。</div>`}
      ${blocks.length ? '<div class="pour-legend-foot">暖色为顶层铜区、蓝色为底层铜区；点击铜区行或小眼睛可单独排除 / 显示该铜区，隐藏顶层可单独查看底层。</div>' : ''}
      ${emptyZones && blocks.length ? `<div class="pour-legend-foot">另有 ${emptyZones} 个铺铜边框尚未填充。</div>` : ''}`;
  }

  function updateCanvasChrome() {
    const snap = getSnap();
    if (!snap) return;
    const src = sourceInfo();
    const chip = $('#canvasSourceChip');
    if (chip) {
      chip.className = `canvas-source-chip ${src.cls}`;
      chip.innerHTML = `<span class="dot"></span><b>${esc(snap.board || '未命名')}</b><span class="sep">·</span><span>${esc(src.text)} · PCB 分析</span>`;
    }
    renderPourLegend();
    updateHudText();
  }

  function hideCanvasTooltip() {
    const tt = $('#canvasTooltip');
    if (tt) tt.classList.add('hidden');
    const hc = $('#hudCoords');
    if (hc) hc.textContent = 'X — · Y —';
  }

  function handleCanvasHover(hover, pt) {
    const snap = getSnap(), v = S.viewer;
    if (!snap || !v) return;
    if (pt) {
      const w = v.screenToWorld(pt.x, pt.y);
      const b = snap.bounds || { minX: 0, minY: 0 };
      const hc = $('#hudCoords');
      if (hc) hc.textContent = `X ${milToMm(w[0] - (b.minX || 0))} mm · Y ${milToMm(w[1] - (b.minY || 0))} mm`;
    }
    const tt = $('#canvasTooltip');
    if (!tt) return;
    if (!hover || !pt) { tt.classList.add('hidden'); return; }
    let html = '';
    if (hover.kind === 'comp') {
      const c = hover.comp;
      const nets = unique((c.pads || []).map((p) => p.net));
      html = `<div class="tt-title">${esc(c.designator)} <span style="font-weight:500;color:#cfdcef">${esc(c.value || c.name || '')}</span></div><div class="tt-sub">${esc(c.footprint || '—')}${compKindLabel(c) ? ' · ' + esc(compKindLabel(c)) : ''} · ${(c.pads || []).length} 焊盘${nets.length ? ' · ' + esc(nets.slice(0, 3).join(' / ')) : ''}</div>`;
    } else if (hover.kind === 'marker') {
      const vio = hover.marker.v;
      html = `<div class="tt-title" style="color:#ffb3ba">${esc(vio.type_label || vio.type || 'DRC 违规')}${vio.designator ? ' · ' + esc(vio.designator) : ''}</div><div class="tt-sub">${esc((vio.explanation || '点击定位到板图').slice(0, 70))}</div>`;
    }
    if (!html) { tt.classList.add('hidden'); return; }
    tt.innerHTML = html;
    tt.classList.remove('hidden');
    const wrap = $('#canvasWrap');
    const ww = wrap ? wrap.clientWidth : 600, wh = wrap ? wrap.clientHeight : 400;
    const left = clamp(pt.x + 14, 8, Math.max(8, ww - 246));
    const top = clamp(pt.y, 34, Math.max(34, wh - 34));
    tt.style.left = left + 'px';
    tt.style.top = top + 'px';
  }

  // ========================================================================
  // 设计审查
  // ========================================================================
  function renderReview() {
    const root = $('#reviewContent');
    if (!root) return;
    const snap = getSnap();
    if (!snap) { root.innerHTML = ''; return; }
    const drc = snap.drc || {};
    const viols = drc.violations || [];
    const total = Number(drc.total ?? viols.length ?? 0);
    const passed = String(drc.state || '').toLowerCase() === 'passed' || total === 0;
    const errCount = viols.filter((v) => v.severity !== 'warning').length;
    const warnCount = viols.filter((v) => v.severity === 'warning').length;
    let groups = (drc.groups || []).filter((g) => Number(g.count) > 0);
    if (!groups.length && viols.length) {
      const map = new Map();
      viols.forEach((v) => { const k = v.type_label || v.type || '其他'; map.set(k, (map.get(k) || 0) + 1); });
      groups = Array.from(map.entries()).map(([name, count]) => ({ name, label: name, count }));
    }
    const checks = snap.checks || [];
    const passChecks = checks.filter((c) => c.status === 'pass').length;
    const warnChecks = checks.filter((c) => c.status === 'warn').length;
    const infoChecks = checks.filter((c) => c.status === 'info').length;
    const stats = snap.stats || {};
    const isDemo = snap.source === 'demo';
    const stale = !!getState().stale;

    const groupHtml = groups.map((g) => {
      const isWarn = /silk|丝印|assembly/i.test(String(g.name) + String(g.label));
      return `<span class="drc-group ${isWarn ? 'warn' : ''}">${esc(g.label || g.name)} <b>×${g.count}</b></span>`;
    }).join('');

    const vioHtml = viols.length ? viols.slice(0, 60).map((v, i) => {
      const isWarn = v.severity === 'warning';
      const id = v.id || `drc-${i}`;
      const loc = v.x != null && v.y != null && isFinite(v.x) && isFinite(v.y) ? `${milToMm(v.x)} , ${milToMm(v.y)} mm` : '无坐标';
      const desc = v.explanation && v.explanation !== 'Common' ? v.explanation : `对象：${v.obj1_type || '—'}${v.obj2_type ? ' ↔ ' + v.obj2_type : ''}`;
      return `<button type="button" class="vio-item" data-vio-id="${esc(id)}" title="点击在板图中定位">
        <span class="vio-ico ${isWarn ? 'warn' : ''}">${icon('alert')}</span>
        <span class="vio-main">
          <span class="vio-title">${esc(v.type_label || v.type || 'DRC 违规')}${v.designator ? ` <span class="badge gray" style="height:18px;padding:0 5px">${esc(v.designator)}</span>` : ''} <span class="vio-type-pill">${esc(v.type || 'DRC')}</span></span>
          <span class="vio-desc">${esc(desc)}</span>
        </span>
        <span class="vio-right"><span class="vio-loc">${esc(loc)}</span><span class="vio-go">${icon('arrow-right')}</span></span>
      </button>`;
    }).join('') : `<div class="empty-panel">${icon(passed ? 'check' : 'info')}<strong>${passed ? 'DRC 全部通过' : '还没有 DRC 结果'}</strong><span>${passed ? '当前快照中没有 DRC 违规，可以再运行一次实时 DRC 或让 AI 做更深入的设计审查。' : '连接嘉立创 EDA 后点击“运行实时 DRC”，或在已打开的会话中执行检查。'}</span></div>`;

    const checksHtml = checks.map((c) => {
      const m = CHECK_META[c.status] || CHECK_META.info;
      return `<div class="check-row"><div class="check-dot ${m.cls}">${icon(m.icon)}</div><div class="check-main"><div class="check-title">${esc(c.title)}</div><div class="check-detail">${esc(c.detail)}</div></div><span class="badge ${c.status === 'error' ? 'red' : c.status === 'warn' ? 'amber' : c.status === 'pass' ? 'green' : 'blue'}">${m.label}</span></div>`;
    }).join('');

    const dims = [
      { icon: 'bolt', title: '电源完整性', desc: '电源 / 地网络宽度、回流与去耦', prompt: PROMPTS.power },
      { icon: 'route', title: '信号与接口', desc: '晶振、复位、时钟与通信总线', prompt: PROMPTS.sig },
      { icon: 'grid', title: '可制造性 DFM', desc: '间距、丝印、焊盘与装配风险', prompt: PROMPTS.dfm },
      { icon: 'cpu', title: '布局与散热', desc: '功率器件、热源与关键回路', prompt: PROMPTS.layout },
    ];

    root.innerHTML = `<div class="page-inner">
      <div class="page-head">
        <div>
          <div class="eyebrow">Design Review</div>
          <h1 class="page-title">设计审查</h1>
          <p class="page-sub">把嘉立创 DRC、本地规则预检与 AI 深度分析放在同一张审查台上，逐条定位、逐项闭环。</p>
        </div>
        <div class="page-actions">
          <button class="btn ghost" type="button" data-action="export-report">${icon('download')}导出审查报告</button>
          <button class="btn ghost ${S.ui.runningDrc ? 'loading' : ''}" type="button" data-action="run-drc">${icon('refresh')}${isDemo ? '运行 DRC 检查' : '运行实时 DRC'}</button>
          <button class="btn primary" type="button" data-action="ai-review">${icon('sparkles')}让 AI 深入审查</button>
        </div>
      </div>

      <div class="summary-row">
        <div class="stat-card">
          <div class="stat-ico ${passed ? 'green' : 'red'}">${icon(passed ? 'check' : 'alert')}</div>
          <div class="stat-main"><div class="stat-value">${passed ? '通过' : total}<small>${passed ? '' : '项违规'}</small></div><div class="stat-label">嘉立创 DRC 状态</div><div class="stat-sub">${drc.state ? `state: ${esc(drc.state)}` : '尚无结果'}${drc.checked_at ? ' · ' + fmtTime(drc.checked_at) : ''}</div></div>
        </div>
        <div class="stat-card">
          <div class="stat-ico amber">${icon('alert')}</div>
          <div class="stat-main"><div class="stat-value">${errCount}<small>错误</small> ${warnCount}<small>警告</small></div><div class="stat-label">违规构成</div><div class="stat-sub">${groups.length ? esc(groups.slice(0, 2).map((g) => `${g.label || g.name}×${g.count}`).join(' · ')) : '暂无违规分组'}</div></div>
        </div>
        <div class="stat-card">
          <div class="stat-ico copper">${icon('clipboard')}</div>
          <div class="stat-main"><div class="stat-value">${passChecks}<small>/ ${checks.length} 项通过</small></div><div class="stat-label">本地规则预检</div><div class="stat-sub">${warnChecks} 项警告 · ${infoChecks} 项提示 · 离线可用</div></div>
        </div>
        <div class="stat-card">
          <div class="stat-ico blue">${icon('cpu')}</div>
          <div class="stat-main"><div class="stat-value">${stats.components ?? 0}<small>器件</small></div><div class="stat-label">当前审查对象</div><div class="stat-sub">${stats.nets ?? 0} 网络 · ${stats.tracks ?? 0} 段走线 · ${stats.vias ?? 0} 过孔</div></div>
        </div>
      </div>

      <div class="review-grid">
        <div class="card drc-card">
          <div class="card-head">
            <div class="card-head-l"><div class="card-ico red">${icon('alert')}</div><div><div class="card-title">DRC 违规明细</div><div class="card-sub">${total} 项 · ${drc.checked_at ? `检查于 ${fmtTime(drc.checked_at)}` : (isDemo ? '演示板内置示例数据' : '来自当前板图快照')}</div></div></div>
            <button class="card-link" type="button" data-action="go-board">${icon('board')}在板图中查看</button>
          </div>
          <div class="drc-groups">${groupHtml || `<span class="drc-group ${passed ? 'warn' : ''}" style="${passed ? 'background:rgba(57,217,138,.08);border-color:rgba(57,217,138,.25);color:#8fe9bd' : ''}">${passed ? '无违规分组' : '暂无分组'}</span>`}</div>
          <div class="vio-list">${vioHtml}</div>
          ${viols.length > 60 ? `<div class="faint" style="font-size:11.5px;margin-top:8px">仅显示前 60 项，共 ${viols.length} 项；完整清单可在 AI 审查中按分组查看。</div>` : ''}
        </div>

        <div class="review-side">
          <div class="card">
            <div class="card-head">
              <div class="card-head-l"><div class="card-ico copper">${icon('sparkles')}</div><div><div class="card-title">AI 深度审查</div><div class="card-sub">选择一个维度，把分析交给副驾</div></div></div>
            </div>
            <div class="ai-dim-grid">
              ${dims.map((d) => `<button type="button" class="ai-dim-card" data-action="ai-prompt" data-prompt="${esc(d.prompt)}"><span class="ai-dim-ico">${icon(d.icon)}</span><span class="ai-dim-title">${d.title}${icon('arrow-up-right')}</span><span class="ai-dim-desc">${d.desc}</span></button>`).join('')}
            </div>
            <div class="ai-note">${icon('info')}<span>${S.settings?.ai?.configured ? `当前模型：${esc(S.settings.ai.model)}。AI 会读取整板快照，并自动调用选中、高亮、DRC 工具。` : '当前未配置 AI API，点击后会由内置离线演示回答响应；配置后可获得真实模型的深度分析。'}</span></div>
          </div>
          <div class="card">
            <div class="card-head">
              <div class="card-head-l"><div class="card-ico teal">${icon('clipboard')}</div><div><div class="card-title">本地规则预检</div><div class="card-sub">${checks.length} 项轻量规则 · 离线即时计算</div></div></div>
            </div>
            <div class="check-list card-list">${checksHtml || '<div class="empty-panel"><span>暂无预检结果</span></div>'}</div>
          </div>
          ${isDemo ? `<div class="notice info">${icon('info')}<span>演示板内置了 3 条合成 DRC 违规与 6 项规则预检，用于完整体验“定位 → 分析 → 导出”的审查闭环。</span></div>` : (stale ? `<div class="notice warn">${icon('alert')}<span>当前显示的是上次同步缓存，DRC 结果可能已过期。连接嘉立创 EDA 会话后运行“实时 DRC”获取最新结果。</span></div>` : '')}
        </div>
      </div>
    </div>`;
  }

  // ========================================================================
  // 物料清单
  // ========================================================================
  function clientBom(snap) {
    const groups = new Map();
    const natural = (s) => String(s || '').split(/(\d+)/).map((t) => (/^\d+$/.test(t) ? t.padStart(8, '0') : t.toLowerCase())).join('');
    const comps = (snap.components || []).filter((c) => c.add_into_bom !== false && c.kind !== 'hole');
    comps.sort((a, b) => natural(a.designator).localeCompare(natural(b.designator)));
    for (const c of comps) {
      const value = String(c.value || '—').trim() || '—';
      const fp = String(c.footprint || '—').trim() || '—';
      const sid = String(c.supplier_id || '').trim();
      const key = [value.toLowerCase(), fp.toLowerCase(), sid.toLowerCase()].join('|');
      let g = groups.get(key);
      if (!g) {
        g = { value, name: c.name || value, footprint: fp, manufacturer: c.manufacturer || '', supplier: c.supplier || '', supplier_id: sid, qty: 0, designators: [], layers: new Set() };
        groups.set(key, g);
      }
      g.qty += 1;
      g.designators.push(c.designator || '');
      g.layers.add(Number(c.layer) === 1 ? '顶层' : '底层');
      if (!g.manufacturer && c.manufacturer) g.manufacturer = c.manufacturer;
    }
    return Array.from(groups.values()).map((g) => ({
      ...g,
      designators: g.designators.sort((a, b) => natural(a).localeCompare(natural(b))),
      layer_text: Array.from(g.layers).sort().join(' / ') || '—',
    }));
  }

  function bomFilteredRows(rows) {
    const q = (S.ui.bomQuery || '').trim().toLowerCase();
    const f = S.ui.bomFilter || 'all';
    return rows.filter((r) => {
      if (q) {
        const hay = [r.designators.join(' '), r.value, r.name, r.footprint, r.manufacturer, r.supplier_id, r.supplier].join(' ').toLowerCase();
        if (!hay.includes(q)) return false;
      }
      if (f === 'top' && !r.layer_text.includes('顶层')) return false;
      if (f === 'bottom' && !r.layer_text.includes('底层')) return false;
      if (f === 'lcsc' && !r.supplier_id) return false;
      if (f === 'nolcsc' && r.supplier_id) return false;
      return true;
    });
  }

  function renderBomTable() {
    const wrap = $('#bomTableWrap');
    if (!wrap) return;
    const snap = getSnap();
    if (!snap) { wrap.innerHTML = ''; return; }
    const rows = bomFilteredRows(clientBom(snap));
    const countEl = $('#bomCountText');
    if (countEl) countEl.textContent = `显示 ${rows.length} / ${clientBom(snap).length} 行`;
    if (!rows.length) { wrap.innerHTML = `<div class="bom-empty">没有匹配的物料。试试清空搜索关键词或切换筛选条件。</div>`; return; }
    wrap.innerHTML = `<table class="data-table">
      <thead><tr><th style="width:27%">位号</th><th style="width:8%">数量</th><th style="width:17%">值 / 规格</th><th style="width:18%">封装</th><th style="width:14%">厂商</th><th style="width:11%">供应商编号</th><th style="width:8%">层</th></tr></thead>
      <tbody>${rows.map((r) => {
        const refs = r.designators.slice(0, 9).map((d) => `<button type="button" class="ref-chip" data-select-des="${esc(d)}" title="在板图中选中 ${esc(d)}">${esc(d)}</button>`).join('') + (r.designators.length > 9 ? `<span class="faint" style="font-size:11px;align-self:center">+${r.designators.length - 9}</span>` : '');
        return `<tr>
          <td><div class="ref-chips">${refs}</div></td>
          <td class="num-cell">${r.qty}</td>
          <td><span class="val-cell">${esc(r.value)}</span>${r.name && r.name !== r.value ? `<div class="faint" style="font-size:10.5px;margin-top:1px">${esc(r.name)}</div>` : ''}</td>
          <td class="fp-cell">${esc(r.footprint)}</td>
          <td>${r.manufacturer ? esc(r.manufacturer) : '<span class="faint">—</span>'}</td>
          <td class="lcsc-cell ${r.supplier_id ? '' : 'none'}">${r.supplier_id ? esc(r.supplier_id) : '—'}</td>
          <td>${esc(r.layer_text)}</td>
        </tr>`;
      }).join('')}</tbody>
    </table>`;
  }

  function renderBom() {
    const root = $('#bomContent');
    if (!root) return;
    const snap = getSnap();
    if (!snap) { root.innerHTML = ''; return; }
    const rows = clientBom(snap);
    const totalQty = rows.reduce((a, r) => a + r.qty, 0);
    const topCount = (snap.components || []).filter((c) => c.add_into_bom !== false && c.kind !== 'hole' && Number(c.layer) === 1).length;
    const bottomCount = (snap.components || []).filter((c) => c.add_into_bom !== false && c.kind !== 'hole' && Number(c.layer) === 2).length;
    const lcscCount = rows.filter((r) => r.supplier_id).length;
    const isDemo = snap.source === 'demo';
    const filters = [['all', '全部'], ['top', '顶层器件'], ['bottom', '底层器件'], ['lcsc', '有供应商编号'], ['nolcsc', '缺供应商编号']];
    root.innerHTML = `<div class="page-inner">
      <div class="page-head">
        <div>
          <div class="eyebrow">Bill of Materials</div>
          <h1 class="page-title">物料清单</h1>
          <p class="page-sub">从当前板图快照自动汇总：按 值 + 封装 + 供应商编号 归并，位号可点击回到板图定位。</p>
        </div>
        <div class="page-actions">
          <button class="btn ghost" type="button" data-action="ai-prompt" data-prompt="${esc('请分析当前板图的 BOM：器件选型、去耦覆盖、缺失的供应商编号或潜在风险。')}">${icon('sparkles')}让 AI 看 BOM</button>
          <button class="btn primary" type="button" data-action="export-bom">${icon('download')}导出 CSV</button>
        </div>
      </div>
      <div class="bom-summary">
        <span class="bom-pill">${icon('cpu')}器件总数 <b>${totalQty}</b></span>
        <span class="bom-pill">${icon('bom')}合并后 <b>${rows.length}</b> 行</span>
        <span class="bom-pill">${icon('layers')}顶层 <b>${topCount}</b> · 底层 <b>${bottomCount}</b></span>
        <span class="bom-pill">${icon('check')}带供应商编号 <b>${lcscCount}</b> / ${rows.length} 行</span>
        ${isDemo ? '<span class="badge gray" style="height:34px;padding:0 12px;border-radius:10px">合成演示数据</span>' : ''}
        <span class="spacer"></span>
        <span class="faint mono" id="bomCountText" style="font-size:11px;align-self:center"></span>
      </div>
      <div class="bom-toolbar">
        <div class="search-box">${icon('search')}<input type="text" id="bomSearch" value="${esc(S.ui.bomQuery)}" placeholder="搜索位号、值、封装、厂商或编号…" autocomplete="off" spellcheck="false"></div>
        <div class="filter-chips">${filters.map(([k, label]) => `<button type="button" class="chip-btn ${S.ui.bomFilter === k ? 'active' : ''}" data-bom-filter="${k}">${label}</button>`).join('')}</div>
      </div>
      <div class="table-wrap" id="bomTableWrap"></div>
      <div class="bom-note">${icon('info')}<span>位号可点击跳转到板图并选中对应器件；“—”表示当前板图快照中没有该字段。导出 CSV 为 UTF-8 带 BOM 格式，可直接用 Excel / WPS 打开。${isDemo ? ' 演示板 BOM 为合成数据，接入嘉立创真实工程后会显示实际物料信息。' : ''}</span></div>
    </div>`;
    renderBomTable();
  }

  // ========================================================================
  // 连接中心
  // ========================================================================
  function testResultHtml(t) {
    if (!t) return '';
    if (t.type === 'loading') return `<div class="test-result loading"><span class="mini-spin"></span><span>${esc(t.message || '正在请求模型…')}</span></div>`;
    if (t.type === 'ok') {
      const r = t.result || {};
      return `<div class="test-result ok">${icon('check')}<div><b>连接成功</b> · ${esc(r.model || '')} 响应 ${esc(r.latency_ms ?? '—')} ms${r.reply ? ` · 回复「${esc(String(r.reply).slice(0, 40))}」` : ''}</div></div>`;
    }
    if (t.type === 'err') {
      const e = t.error || {};
      const code = e.code ? ` <span class="mono" style="opacity:.75">[${esc(e.code)}]</span>` : '';
      return `<div class="test-result err">${icon('alert')}<div><b>${esc(e.message || '连接失败')}</b>${code}${e.hint ? `<div>${esc(e.hint)}</div>` : ''}${e.detail ? `<div style="margin-top:4px"><code>${esc(String(e.detail).slice(0, 220))}</code></div>` : ''}</div></div>`;
    }
    if (t.type === 'warn') return `<div class="test-result">${icon('info')}<div>${esc(t.message || '')}</div></div>`;
    return '';
  }

  function renderConnect() {
    const root = $('#connectContent');
    if (!root) return;
    const snap = getSnap() || {};
    const jlc = S.jlc || {};
    const att = jlc.attached_session;
    const connected = !!jlc.connected;
    const installed = !!jlc.installed;
    const projects = jlc.recent_projects || [];
    const ai = S.settings?.ai || {};
    const aiCfg = !!ai.configured;
    const aiP = providerById(ai.provider);
    const stats = snap.stats || {};
    const mcp = jlc.mcp || {};
    const mcpRunning = !!mcp.running;
    const writesOn = jlc.allow_ai_writes !== false;
    const mcpToolsHtml = (mcp.tools || []).map((t) => `<span class="mcp-tool-chip mono" title="${esc(t.description || '')}">${esc(t.name || '')}</span>`).join('');
    const recentChanges = (S.ui.changes.order || []).map((id) => S.ui.changes.byId[id]).filter(Boolean).slice(0, 12);
    const changesHtml = recentChanges.length
      ? recentChanges.map((c) => changeCardHtml(c.id, { compact: true })).join('')
      : `<div class="notice">${icon('info')}<span>还没有变更记录。在板图工作区对 AI 说“把 R2 向上移动 5mm”或“把 C1 的值改成 1uF”，AI 会先生成待确认卡片，由你点击「确认执行」后才会写入嘉立创。</span></div>`;

    const projectRows = projects.length ? projects.slice(0, 4).map((p, i) => `<div class="project-item">
        <div class="project-item-ico">${icon('file')}</div>
        <div class="project-item-main"><div class="project-item-name">${esc(p.name || '未命名工程')}${p.is_bundled ? '<span class="badge teal">内置示例</span>' : ''}</div><div class="project-item-path">${esc(p.path || '')}</div></div>
        <div style="display:flex;gap:6px;flex-shrink:0">
          ${supportsLocalOffline(p.path) ? `<button class="btn primary sm" type="button" data-action="open-local-project" data-index="${i}">${icon('eye')}离线查看</button>` : ''}
          <button class="btn ghost sm" type="button" data-action="open-project" data-index="${i}">${supportsLocalOffline(p.path) ? '嘉立创' : '打开'}</button>
        </div>
      </div>`).join('') : `<div class="notice">${icon('info')}<span>没有扫描到本地工程。可点顶部「打开本地工程…」直接选择 .eprj3 / .eprj2 工程文件离线查看，或在“设置 → 嘉立创 EDA”里添加工程目录。</span></div>`;

    
    const jlcBadge = connected ? '<span class="badge teal">已连接</span>' : (installed ? `<span class="badge amber">v${esc(jlc.version || '—')} · 已安装</span>` : '<span class="badge gray">未检测到</span>');
    const cliBadge = connected ? '<span class="badge teal">已连接</span>' : (installed ? '<span class="badge green">已就绪</span>' : '<span class="badge gray">未检测到</span>');
    const mcpBadge = mcpRunning ? '<span class="badge teal">运行中</span>' : (mcp.installed ? '<span class="badge gray">未启动</span>' : '<span class="badge amber">未检测到嘉立创</span>');
    const aiBadge = aiCfg ? '<span class="badge green">已就绪</span>' : '<span class="badge amber">离线演示</span>';
    const providersHtml = (S.providers || []).map((p) => `<span class="p-chip ${p.id === ai.provider ? 'active' : ''}"><span class="p-dot" style="background:${p.accent || '#94a3b8'}"></span>${esc(p.label.replace(/（.*）/, ''))}</span>`).join('');

    root.innerHTML = `<div class="page-inner">
      <div class="page-head">
        <div>
          <div class="eyebrow">Connections</div>
          <h1 class="page-title">连接中心</h1>
          <p class="page-sub">左侧是嘉立创 EDA 专业版的统一连接（CLI 与 MCP 是同一套连接），右侧是 AI 模型接口。画板约束技能的启用开关在板图工作区 AI 副驾面板，内置技能提示词与补充约束在左侧「设置」里查看 / 编辑。</p>
        </div>
        <div class="page-actions">
          <button class="btn ghost" type="button" data-action="refresh-jlc">${icon('refresh')}刷新状态</button>
          <button class="btn ghost" type="button" data-action="open-projects">${icon('folder')}打开本地工程…</button>
        </div>
      </div>

<div class="connect-grid connect-grid-main">
      <!-- 左列：嘉立创 EDA 统一连接卡片：CLI + MCP 是同一套连接 -->
      <div class="card connect-card jlc-unified-card">
        <div class="cc-head">
          <div class="cc-ico jlc">${icon('plug')}</div>
          <div class="cc-head-main">
            <div class="cc-kicker">CONNECTOR 01 · JLCEDA</div>
            <div class="cc-title">嘉立创 EDA 专业版 ${jlcBadge}</div>
            <div class="cc-desc">同一条嘉立创连接：CLI 负责读取工程快照、挂接会话、选中器件与高亮网络；MCP 是同一个 <span class="mono">lceda-pro</span> 程序的 <span class="mono">--mcp http</span> 模式，供 AI 查询 API 文档、调用只读命令与受控写入，不再拆成两条通道。EasyEDA 画板约束技能在板图工作区 AI 副驾面板开关、在左侧「设置」里查看内置提示词并编辑补充约束，只约束 AI 画板与审查，不参与嘉立创连接。</div>
          </div>
        </div>

        <div class="jlc-unified-grid">
          <!-- 左栏：连接状态、操作与 MCP 工具 -->
          <div class="jlc-col">
            <div class="cc-section-label">嘉立创连接 <span>CLI + MCP 同一套连接</span></div>
            <div class="kv-table">
              <div class="kv-row"><span class="kv-label">安装状态</span><span class="kv-val">${installed ? `已检测到 · <span class="mono">v${esc(jlc.version || '—')}</span>` : '未找到 lceda-pro.exe'}</span></div>
              <div class="kv-row"><span class="kv-label">可执行文件</span><span class="kv-val mono">${esc(jlc.exe_path || '—')}</span></div>
              <div class="kv-row"><span class="kv-label">当前会话</span><span class="kv-val">${connected && att ? esc(att.title || '已连接') : '未连接（由上方「连接嘉立创」统一挂接）'}</span></div>
              <div class="kv-row"><span class="kv-label">工作台板图</span><span class="kv-val">${snap.source === 'demo' ? '合成演示板（内置）' : (snap.source === 'local' || snap.offline ? `本地离线只读 · ${esc(snap.board || '—')} · ${stats.components ?? 0} 器件（${esc(String(snap.local_format || '本地').toUpperCase())}）` : `${esc(snap.board || '—')} · ${stats.components ?? 0} 器件${getState().stale ? ' · 缓存' : ' · 已同步'}`)}</span></div>
              <div class="kv-row"><span class="kv-label">MCP 模式</span><span class="kv-val">${mcpRunning ? `<span class="badge teal">运行中</span> <span class="mono">PID ${esc(mcp.pid ?? '—')} · 端口 ${esc(mcp.port ?? '—')}</span> · ${esc(mcp.tool_count ?? (mcp.tools || []).length)} 个工具` : (mcp.installed ? '<span class="badge gray">未启动</span> 首次调用时自动启动' : '<span class="badge amber">未检测到嘉立创</span>')}</span></div>
              <div class="kv-row"><span class="kv-label">受控写入</span><span class="kv-val">${writesOn ? '<span class="badge green">已开启</span> AI 可生成待确认变更（move / set_value / set_designator）' : '<span class="badge gray">已关闭</span> AI 只能分析，不能提议修改板图'}</span></div>
            </div>

            <div class="cc-actions">
              <button class="btn primary" type="button" data-action="jlc-launch" ${S.ui.launching ? 'disabled' : ''}>${icon('play')}${S.ui.launching ? '启动中…' : '启动嘉立创 EDA'}</button>
              ${connected
                ? `<button class="btn connected" type="button" data-action="mcp-stop" title="嘉立创已连接，点击断开连接" ${S.ui.mcpBusy ? 'disabled' : ''}>${icon('check')}${S.ui.mcpBusy ? '断开中…' : '已连接'}</button>`
                : `<button class="btn primary" type="button" data-action="mcp-start" title="连接嘉立创 EDA 并挂接运行中的会话" ${(S.ui.mcpBusy || !installed) ? 'disabled' : ''}>${icon('plug')}${S.ui.mcpBusy ? '连接中…' : '连接嘉立创'}</button>`}
              <button class="btn ghost" type="button" data-action="open-settings-jlc">${icon('settings')}写入开关</button>
            </div>
            ${jlc.error ? `<div class="notice warn" style="margin-top:10px">${icon('alert')}<span>嘉立创 CLI 返回：${esc(jlc.error)}</span></div>` : ''}
            ${!installed ? `<div class="notice warn" style="margin-top:10px">${icon('alert')}<span>没有在配置的路径找到嘉立创 EDA 专业版。请确认已安装，并在右上角“设置 → 嘉立创 EDA”中填写正确的 lceda-pro.exe 路径。</span></div>` : ''}
            ${mcp.last_error ? `<div class="notice warn" style="margin-top:10px">${icon('alert')}<span>${esc(mcp.last_error)}</span></div>` : ''}

            <div class="cc-section-label">MCP 工具 <span>${mcpRunning ? `${esc(mcp.protocol || 'JSON-RPC 2.0')} · ${esc((mcp.server && mcp.server.name) || 'lceda-pro')} ${esc((mcp.server && mcp.server.version) || '')}` : 'JSON-RPC 2.0 · Streamable HTTP'}</span></div>
            <div class="channel-tools">${mcpToolsHtml || `<span class="hint">${mcpRunning ? 'MCP 已启动，等待返回工具清单。' : 'MCP 尚未启动；首次调用 AI 工具时会自动启动，也可以点上方「连接嘉立创」。'}</span>`}</div>
          </div>

          <!-- 本地工程 -->
          <div class="jlc-col">
            <div class="cc-section-label">本地工程 <button class="card-link" type="button" data-action="open-projects" style="padding:0">查看全部 ${icon('arrow-right')}</button></div>
            <div class="project-list">${projectRows}</div>
          </div>
        </div>
      </div>

      <!-- 右列：AI 接口 -->
      <div class="card connect-card connect-card-ai">
          <div class="cc-head">
            <div class="cc-ico ai">${icon('sparkles')}</div>
            <div class="cc-head-main">
              <div class="cc-kicker">CONNECTOR 02 · INTELLIGENCE</div>
              <div class="cc-title">AI 模型接口 ${aiBadge}</div>
              <div class="cc-desc">兼容 OpenAI Chat Completions 协议：DeepSeek、通义千问、豆包方舟、智谱、Kimi、OpenAI、Ollama 或任意自建网关。AI 会调用工具选中器件、高亮网络与运行 DRC，并可通过立创商城 MCP 查询元器件价格、库存状态、参数、替代料与规格书。</div>
            </div>
          </div>
          <div class="kv-table">
            <div class="kv-row"><span class="kv-label">当前服务商</span><span class="kv-val"><span class="p-dot" style="display:inline-block;margin-right:6px;background:${aiP.accent || '#94a3b8'}"></span>${esc(aiP.label)}</span></div>
            <div class="kv-row"><span class="kv-label">Base URL</span><span class="kv-val mono">${esc(ai.base_url || '—')}</span></div>
            <div class="kv-row"><span class="kv-label">模型</span><span class="kv-val mono">${esc(ai.model || '—')}</span></div>
            <div class="kv-row"><span class="kv-label">API Key</span><span class="kv-val">${ai.api_key_set ? `已保存在本机 · <span class="mono">${esc(ai.api_key_masked || '••••••••')}</span>` : (ai.provider === 'ollama' || (ai.provider === 'custom' && /127\.0\.0\.1|localhost/.test(ai.base_url || '')) ? '本地服务，可留空' : '未设置')}</span></div>
            <div class="kv-row"><span class="kv-label">生成参数</span><span class="kv-val mono">temperature ${esc(ai.temperature ?? '—')} · max_tokens ${esc(ai.max_tokens ?? '—')}</span></div>
            <div class="kv-row"><span class="kv-label">当前模式</span><span class="kv-val">${aiCfg ? '<span class="badge green">在线 AI 可调用</span>' : '<span class="badge amber">离线演示回答</span>'}</span></div>
          </div>

          <div class="cc-section-label">支持的服务商 <span>全部走 /chat/completions</span></div>
          <div class="provider-chips">${providersHtml}</div>

          <div class="cc-actions">
            <button class="btn primary" type="button" data-action="open-settings-ai">${icon('settings')}配置 AI 接口</button>
            <button class="btn ghost" type="button" data-action="test-ai-current" ${S.ui.connectAiTest?.type === 'loading' ? 'disabled' : ''}>${icon('bolt')}${S.ui.connectAiTest?.type === 'loading' ? '测试中…' : '测试当前连接'}</button>
          </div>
          <div id="savedAiTest" style="margin-top:4px">${testResultHtml(S.ui.connectAiTest)}</div>

          ${aiCfg
            ? `<div class="notice ok" style="margin-top:12px">${icon('check')}<span>AI 接口已就绪：${esc(aiP.label)} · ${esc(ai.model)}。在板图工作台右侧直接提问，AI 会自动结合整板快照与工具联动。</span></div>`
            : `<div class="notice warn" style="margin-top:12px">${icon('key')}<span><b>还没有可用的 AI Key。</b> 当前对话由内置“离线演示回答”响应，不会调用任何外部模型；点“配置 AI 接口”填入 Key 并测试通过后即可切换为真实模型。</span></div>`}
          <div class="notice" style="margin-top:10px">${icon('info')}<span>API Key 仅保存在本机 <span class="mono">data/settings.json</span>，页面与接口只返回掩码；请求从本机直接发往你配置的服务商，不经过任何中转服务器。</span></div>
          <div class="cc-section-label">推荐流程 <span>三步开始</span></div>
          <div class="prompt-list">
            <div class="prompt-card" style="cursor:default;transform:none"><div class="prompt-ico">${icon('key')}</div><div class="prompt-main"><div class="prompt-title">1 · 接入 AI</div><div class="prompt-desc">选择常用服务商，填入 API Key，测试连接通过后保存</div></div></div>
            <div class="prompt-card" style="cursor:default;transform:none"><div class="prompt-ico">${icon('plug')}</div><div class="prompt-main"><div class="prompt-title">2 · 打开工程与连接嘉立创（可选）</div><div class="prompt-desc">打开本地工程可直接选 .eprj3 / .eprj2 离线只读查看；需要实时 DRC 或 AI 改板时再连接嘉立创 EDA</div></div></div>
            <div class="prompt-card" style="cursor:default;transform:none"><div class="prompt-ico">${icon('sparkles')}</div><div class="prompt-main"><div class="prompt-title">3 · 在板图里问 AI</div><div class="prompt-desc">AI 会选中器件、高亮网络并同步到嘉立创编辑器；也可以直接问它元器件价格、库存状态、参数、替代料和规格书</div></div></div>
          </div>
        </div>
      </div>

      <!-- 最近变更（整行） -->
      <div class="card connect-card connect-changes-card">
        <div class="cc-head">
          <div class="cc-ico chg">${icon('edit')}</div>
          <div class="cc-head-main">
            <div class="cc-kicker">CONTROLLED WRITE · REVIEW QUEUE</div>
            <div class="cc-title">最近变更 <span class="badge gray">${S.ui.changes.order.length} 条</span></div>
            <div class="cc-desc">AI 只能生成“待确认”变更；点击「确认执行」后工作台会先备份工程，再通过受控写入通道写入嘉立创、调用保存并校验，最后重新同步板图。已执行的变更可撤销一次。</div>
          </div>
        </div>
        <div class="change-history">${changesHtml}</div>
      </div>

      <div class="connect-steps">
        <div class="cstep"><div class="cstep-num">01</div><div><div class="cstep-title">打开工程（可离线查看）</div><div class="cstep-desc">点「打开本地工程…」选择 <span class="mono">.eprj3</span> 或 <span class="mono">.eprj2</span> 即可直接离线查看板图、器件、网络、走线、过孔与铺铜（只读，无需启动嘉立创）；需要实时 DRC 或 AI 改板时，再用嘉立创 EDA 打开并连接。</div></div></div>
        <div class="cstep"><div class="cstep-num">02</div><div><div class="cstep-title">连接嘉立创并同步板图（可选）</div><div class="cstep-desc">只离线查看可以跳过这一步。需要实时联动时，在连接中心点「连接嘉立创」挂接运行中的会话；工作台通过官方 CLI 读取最新器件、焊盘、网络、走线、铺铜与 DRC，并在 PCB 视图里实时重绘。</div></div></div>
        <div class="cstep"><div class="cstep-num">03</div><div><div class="cstep-title">与 AI 副驾协作</div><div class="cstep-desc">在板图右侧提问，AI 会自动选中器件、高亮网络、运行 DRC，并给出可执行的审查与改进建议。</div></div></div>
      </div>
    </div>`;
  }

  // ========================================================================
  // 设置 · 画板约束技能内容
  // ========================================================================
function constraintState() {
    if (!S.ui.constraint) {
      S.ui.constraint = { loaded: false, loading: false, text: '', saved_text: '', is_custom: false, sections: [], builtin_chars: 0, total_chars: 0, busy: false, aiBusy: false, aiInstruction: '', aiNotice: '', aiError: '', error: '' };
    }
    return S.ui.constraint;
  }

  function updateConstraintMeta() {
    const st = constraintState();
    const cnt = $('#constraintCount');
    if (cnt) {
      const dirty = st.loaded && (st.text || '').trim() !== (st.saved_text || '').trim();
      const stateText = st.text.trim() ? '已填写补充约束' : '未填写补充约束';
      cnt.innerHTML = `<span>${st.text.length} 字符 · ${stateText}</span>${dirty ? '<b class="constraint-dirty">有未保存修改</b>' : ''}`;
    }
  }

  async function loadConstraint(force = false) {
    const st = constraintState();
    if (st.loading) return;
    if (st.loaded && !force) { renderSettings(); return; }
    st.loading = true;
    st.error = '';
    if (S.view === 'settings') renderSettings();
    try {
      const res = await apiGet('/api/skills/easyeda/constraint');
      if (!res || !res.ok || !res.constraint) throw new Error((res && res.error && res.error.message) || '读取画板约束失败');
      const c = res.constraint;
      st.sections = Array.isArray(c.sections) ? c.sections : [];
      st.text = c.custom_text || '';
      st.saved_text = st.text;
      st.is_custom = !!c.is_custom;
      st.builtin_chars = c.builtin_chars || 0;
      st.total_chars = c.chars || 0;
      st.loaded = true;
    } catch (err) {
      st.error = err.message || String(err);
    } finally {
      st.loading = false;
      if (S.view === 'settings') renderSettings();
    }
  }

  function builtinSectionHtml(sec) {
    const height = sec.chars > 12000 ? 238 : (sec.chars > 2000 ? 204 : 132);
    const missing = !!sec.missing;
    const text = missing ? '（未找到该内置技能的提示词文件）' : (sec.text || '');
    return `<div class="settings-builtin ${missing ? 'missing' : ''}">
      <div class="settings-builtin-head">
        <div class="settings-builtin-title"><span class="builtin-lock">${icon('lock')}内置 · 只读</span><b>${esc(sec.name || '')}</b></div>
        <span class="settings-builtin-meta">${esc(sec.role || '')} · ${sec.chars || 0} 字符 · <span class="mono">${esc(sec.source || '')}</span></span>
      </div>
      <textarea class="settings-textarea readonly" readonly tabindex="-1" aria-readonly="true" spellcheck="false" data-builtin="${esc(sec.id || '')}" style="height:${height}px">${esc(text)}</textarea>
    </div>`;
  }

  function renderSettings() {
    const root = $('#settingsContent');
    if (!root) return;
    const st = constraintState();
    const sk = S.jlc?.easyeda_skill || {};
    const installed = sk.installed !== false;
    const enabled = installed && sk.enabled !== false;
    const aiConfigured = !!S.settings?.ai?.configured;
    const skillBadge = !installed
      ? '<span class="badge red">未找到技能文档</span>'
      : (enabled ? '<span class="badge green">已启用</span>' : '<span class="badge gray">已停用</span>');
    const modeBadge = st.is_custom ? '<span class="badge copper">已添加补充约束</span>' : '<span class="badge gray">仅使用内置内容</span>';
    const head = `<div class="page-head">
        <div>
          <div class="eyebrow">Settings</div>
          <h1 class="page-title">设置</h1>
          <p class="page-sub">画板约束技能：内置规则与两个内置 Skill 的提示词只读展示，下面「我的补充约束」可以自己编辑保存，也可以让 AI 辅助修改。</p>
        </div>
      </div>`;

    let content = '';
    if (!st.loaded && st.loading) {
      content = `<div class="card settings-card"><div class="notice info">${icon('refresh')}<span>正在读取画板约束内容…</span></div></div>`;
    } else if (!st.loaded && st.error) {
      content = `<div class="card settings-card">
        <div class="notice danger">${icon('alert')}<span>读取画板约束失败：${esc(st.error)}</span></div>
        <div class="cc-actions"><button class="btn primary" type="button" data-action="constraint-reload">${icon('refresh')}重新读取</button></div>
      </div>`;
    } else if (st.loaded) {
      const busy = !!(st.busy || st.aiBusy);
      const aiNoticeHtml = st.aiNotice ? `<div class="notice ok" style="margin-top:10px">${icon('check')}<span>${esc(st.aiNotice)}</span></div>` : '';
      const aiErrorHtml = st.aiError ? `<div class="notice danger" style="margin-top:10px">${icon('alert')}<span>${esc(st.aiError)}</span></div>` : '';
      const sectionsHtml = (st.sections || []).map(builtinSectionHtml).join('');
      const missingSections = (st.sections || []).filter((s) => s.missing);
      content = `<div class="card settings-card">
        <div class="cc-head">
          <div class="cc-ico ai">${icon('sparkles')}</div>
          <div class="cc-head-main">
            <div class="cc-kicker">SETTINGS 01 · SKILL CONSTRAINT</div>
            <div class="cc-title">画板约束 ${skillBadge} ${modeBadge}</div>
            <div class="cc-desc">内置内容 = 画板约束规则 + 两个内置 Skill 的提示词原文（<span class="mono">EasyEDA API Skill</span>、<span class="mono">lceda-pro-review</span> 工程审查），全部只读、不可修改，会随每次 AI 对话发送给 AI 副驾（只约束 AI 画板与审查，不负责连接嘉立创 EDA、不启动 Bridge）。下方的「我的补充约束」是你自己额外添加的内容，可编辑保存，也可以让 AI 只改这一段。</div>
          </div>
        </div>
        ${!installed ? `<div class="notice warn" style="margin-bottom:10px">${icon('alert')}<span>未找到 <span class="mono">skills/easyeda-api/SKILL.md</span>，技能目前不会生效；请先确认技能目录完整。</span></div>` : ''}
        ${missingSections.length ? `<div class="notice warn" style="margin-bottom:10px">${icon('alert')}<span>有内置技能提示词文件缺失：${missingSections.map((s) => esc(s.source || s.name || '')).join('、')}；缺失部分不会注入 AI。</span></div>` : ''}

        <div class="cc-section-label">内置内容 <span>只读 · 无法修改 · 共 ${st.builtin_chars || 0} 字符</span></div>
        <div class="settings-builtin-list">${sectionsHtml}</div>

        <div class="cc-section-label">我的补充约束 <span>可编辑 · 保存后追加在内置内容之后</span></div>
        <div class="settings-editor-head"><span>你自己额外添加的画板 / 审查约束（留空表示只使用上方内置内容）</span><span id="constraintCount"></span></div>
        <textarea id="constraintEditor" class="settings-textarea" spellcheck="false" placeholder="例如：审查时优先检查 DC-DC 电源走线宽度；每个风险都要给出依据、修改方法和验证方式。" ${busy ? 'disabled' : ''}>${esc(st.text)}</textarea>
        <div class="cc-actions settings-actions">
          <button class="btn primary ${st.busy ? 'loading' : ''}" type="button" data-action="constraint-save" ${busy ? 'disabled' : ''}>${icon('check')}${st.busy ? '保存中…' : '保存补充约束'}</button>
          <button class="btn ghost" type="button" data-action="constraint-reset" ${busy ? 'disabled' : ''}>${icon('rotate')}清空补充</button>
          <button class="btn ghost" type="button" data-action="constraint-reload" ${busy ? 'disabled' : ''}>${icon('refresh')}重新载入</button>
        </div>

        <div class="cc-section-label">AI 辅助修改 <span>只修改「我的补充约束」，不动上方内置技能提示词</span></div>
        <textarea id="constraintAiInput" class="settings-textarea sm" spellcheck="false" placeholder="描述你想在补充约束里增加 / 调整什么，例如：增加一条——审查时优先检查电源走线与去耦电容布局，并按高 / 中 / 低给出风险等级…" ${st.aiBusy ? 'disabled' : ''}>${esc(st.aiInstruction)}</textarea>
        <div class="cc-actions settings-actions">
          <button class="btn primary ${st.aiBusy ? 'loading' : ''}" type="button" data-action="constraint-ai" ${(st.aiBusy || st.busy) ? 'disabled' : ''}>${icon('sparkles')}${st.aiBusy ? 'AI 正在修改…' : 'AI 辅助修改'}</button>
          <span class="settings-ai-note">${aiConfigured ? 'AI 只生成「我的补充约束」修改稿，不会改动内置技能提示词，也不会自动保存；生成后请核对编辑框内容，再点「保存补充约束」生效。' : '尚未配置 AI 接口：可以先手动编辑保存，或到「连接」配置 AI 后再用 AI 辅助修改。'}</span>
        </div>
        ${aiErrorHtml}${aiNoticeHtml}
      </div>`;
    }
    root.innerHTML = `<div class="page-inner">${head}${content}</div>`;
    updateConstraintMeta();
  }

  async function saveConstraint() {
    const st = constraintState();
    if (st.busy || st.aiBusy) return;
    st.busy = true;
    st.aiError = '';
    renderSettings();
    try {
      const res = await apiPost('/api/skills/easyeda/constraint', { text: st.text });
      if (!res || !res.ok) throw new Error((res && res.error && res.error.message) || '保存失败');
      const c = res.constraint || {};
      st.sections = Array.isArray(c.sections) ? c.sections : st.sections;
      st.text = c.custom_text || '';
      st.saved_text = st.text;
      st.is_custom = !!c.is_custom;
      st.builtin_chars = c.builtin_chars || st.builtin_chars;
      st.total_chars = c.chars || st.total_chars;
      if (res.skill) S.jlc = { ...S.jlc, easyeda_skill: res.skill };
      if (res.settings) S.settings = res.settings;
      st.aiNotice = '';
      toast(st.text.trim() ? '补充约束已保存并生效' : '已清空补充约束，仅使用内置内容', 'success', 3200);
    } catch (err) {
      toast('保存补充约束失败：' + (err.message || String(err)), 'error', 4800);
    } finally {
      st.busy = false;
      if (S.view === 'settings') renderSettings();
    }
  }

  function resetConstraint() {
    const st = constraintState();
    st.text = '';
    st.aiError = '';
    st.aiNotice = '已清空「我的补充约束」，点击「保存补充约束」后生效；上方内置内容不受影响。';
    renderSettings();
  }

  async function reviseConstraintWithAi() {
    const st = constraintState();
    if (st.aiBusy || st.busy) return;
    const instruction = (st.aiInstruction || '').trim();
    if (!instruction) { toast('请先在「AI 辅助修改」里描述你想怎么修改补充约束。', 'warn', 3800); return; }
    st.aiBusy = true;
    st.aiError = '';
    st.aiNotice = '';
    renderSettings();
    try {
      const res = await apiPost('/api/skills/easyeda/constraint/revise', { text: st.text, instruction });
      if (!res || !res.ok) throw new Error((res && res.error && res.error.message) || 'AI 辅助修改失败');
      st.text = res.text || '';
      st.aiNotice = 'AI 已生成「我的补充约束」修改稿并填入上方编辑框；请核对内容，再点击「保存补充约束」生效。内置技能提示词未改动。';
      toast('AI 已生成补充约束修改稿，请核对后保存', 'success', 4200);
    } catch (err) {
      const e = err.payload && err.payload.error;
      const msg = (e && e.message) || err.message || String(err);
      const hint = (e && e.hint) ? ` ${e.hint}` : '';
      st.aiError = 'AI 辅助修改失败：' + msg + hint;
      toast('AI 辅助修改失败：' + msg, 'error', 5600);
    } finally {
      st.aiBusy = false;
      if (S.view === 'settings') renderSettings();
    }
  }

  // ========================================================================
  // AI 工程级对话记忆（每个嘉立创工程独立持久化，刷新/切换工程不丢）
  // ========================================================================
  function chatProjectKeyNow() {
    return getState().project_key || 'default';
  }

  function chatMessagesForStorage(sourceMessages = S.ui.chat) {
    const out = [];
    (sourceMessages || []).forEach((m) => {
      if (!m || (m.role !== 'user' && m.role !== 'assistant')) return;
      if (m.role === 'user') {
        if (!String(m.content || '').trim()) return;
        out.push({ id: m.id, role: 'user', content: String(m.content || ''), ts: m.ts });
        return;
      }
      const hasTools = Array.isArray(m.tools) && m.tools.length > 0;
      const hasError = !!(m.error && (m.error.message || m.error.hint));
      const hasThink = !!String(m.thinking || '').trim();
      if (m.streaming) return;
      if (!String(m.content || '').trim() && !hasTools && !hasError && !hasThink) return;
      out.push({
        id: m.id,
        role: 'assistant',
        content: String(m.content || ''),
        thinking: String(m.thinking || ''),
        tools: (m.tools || []).map((t) => ({
          id: t.id || '', name: t.name || '', label: t.label || '',
          status: t.status || 'done', summary: t.summary || '',
          changeId: t.changeId || '',
        })),
        changeIds: Array.isArray(m.changeIds) ? m.changeIds : [],
        error: m.error && typeof m.error === 'object' ? m.error : null,
        stopped: !!m.stopped,
        offline: !!m.offline,
        ts: m.ts,
      });
    });
    return out;
  }

  function saveChatNow(projectKey) {
    const key = projectKey || S.ui.chatProjectKey || chatProjectKeyNow();
    const messages = chatMessagesForStorage();
    if (!messages.length) return;
    apiPost('/api/ai/history', { project_key: key, messages }).catch(() => { /* 上下文持久化失败不打断对话 */ });
  }

  function scheduleChatPersist() {
    if (S.ui.chatPersistTimer) clearTimeout(S.ui.chatPersistTimer);
    S.ui.chatPersistTimer = setTimeout(() => {
      S.ui.chatPersistTimer = null;
      saveChatNow();
    }, 450);
  }

  function normalizeRestoredMessage(raw, projectKey) {
    if (!raw || (raw.role !== 'user' && raw.role !== 'assistant')) return null;
    const m = { ...raw };
    if (!m.id) m.id = `m${++S.ui.msgSeq}`;
    m.content = String(m.content || '');
    m.ts = Number(m.ts) || (Date.now() / 1000);
    m.streaming = false;
    m.stopped = !!m.stopped;
    m.offline = !!m.offline;
    m._done = true;
    m._projectKey = projectKey;
    m.error = m.error && typeof m.error === 'object' ? m.error : null;
    if (m.role === 'assistant') {
      m.thinking = String(m.thinking || '');
      m.notes = Array.isArray(m.notes) ? m.notes : [];
      m.tools = (Array.isArray(m.tools) ? m.tools : []).map((t) => ({
        ...(t && typeof t === 'object' ? t : {}),
        status: (t && t.status === 'running') ? 'cancelled' : ((t && t.status) || 'done'),
        summary: (t && t.summary) || '',
        label: (t && t.label) || (t && t.name) || '工具',
      }));
      m.changeIds = Array.isArray(m.changeIds) ? m.changeIds : [];
    }
    const seqHit = /^m(\d+)$/.exec(m.id || '');
    if (seqHit) S.ui.msgSeq = Math.max(S.ui.msgSeq, Number(seqHit[1]));
    return m;
  }

  function renderChatHistory(messages, projectKey) {
    S.ui.chat = [];
    const list = $('#chatList');
    if (list) list.innerHTML = '';
    (messages || []).forEach((raw) => {
      const msg = normalizeRestoredMessage(raw, projectKey);
      if (!msg) return;
      S.ui.chat.push(msg);
      refreshMessage(msg);
    });
    if (S.ui.chat.length) scrollChatBottom(true);
  }

  async function loadChatProject(projectKey) {
    const key = projectKey || chatProjectKeyNow();
    const seq = ++S.ui.chatLoadSeq;
    try {
      const data = await apiGet(`/api/ai/history?project_key=${encodeURIComponent(key)}`);
      if (seq !== S.ui.chatLoadSeq || S.ui.chatProjectKey !== key) return;
      renderChatHistory((data.history && data.history.messages) || [], key);
      renderAiChrome();
    } catch (e) {
      if (seq !== S.ui.chatLoadSeq) return;
      S.ui.chat = [];
      const list = $('#chatList');
      if (list) list.innerHTML = '';
    }
  }

  function onProjectMaybeChanged() {
    const key = chatProjectKeyNow();
    if (!S.ui.chatProjectKey) {
      S.ui.chatProjectKey = key;
      return;
    }
    if (key === S.ui.chatProjectKey) return;
    // 切换工程前先把旧工程的对话落盘，再加载新工程自己的上下文
    if (S.ui.streaming) stopChat();
    const oldKey = S.ui.chatProjectKey;
    if (S.ui.chatPersistTimer) {
      clearTimeout(S.ui.chatPersistTimer);
      S.ui.chatPersistTimer = null;
    }
    if ((S.ui.chat || []).length) saveChatNow(oldKey);
    S.ui.chatProjectKey = key;
    S.ui.chatLoadSeq += 1;
    S.ui.chat = [];
    const list = $('#chatList');
    if (list) list.innerHTML = '';
    loadChatProject(key);
    renderAiChrome();
  }

  // ========================================================================
  // AI 副驾：消息渲染 / SSE 对话
  // ========================================================================
  function isChatNearBottom() {
    const box = $('#aiMessages');
    if (!box) return true;
    return box.scrollHeight - box.scrollTop - box.clientHeight < 130;
  }
  function scrollChatBottom(force = false) {
    const box = $('#aiMessages');
    if (!box) return;
    if (force || isChatNearBottom()) box.scrollTop = box.scrollHeight;
  }

  const CHANGE_ACTION_LABELS = {
    move: '移动器件', set_value: '修改器件值', set_designator: '修改位号',
    add_track: '新增走线', update_track: '修改走线', delete_track: '删除走线',
    add_pour: '新增铺铜', update_pour: '修改铺铜', delete_pour: '删除铺铜',
    add_via: '新增过孔', update_via: '修改过孔', delete_via: '删除过孔',
  };
  const CHANGE_STATUS_CLS = {
    pending: 'amber', executing: 'blue', undoing: 'blue', executed: 'green', undone: 'teal',
    failed: 'red', undo_failed: 'red', cancelled: 'gray', stale: 'gray',
  };
  const CHANGE_STATUS_TEXT = {
    pending: '待确认', executing: '执行中', undoing: '撤销中', executed: '已执行', undone: '已撤销',
    failed: '执行失败', undo_failed: '撤销失败', cancelled: '已取消', stale: '已失效',
  };

  function setChanges(list) {
    const byId = {}, order = [];
    (list || []).forEach((c) => {
      if (!c || !c.id) return;
      byId[c.id] = c;
      order.push(c.id);
    });
    order.sort((a, b) => Number(byId[b].created_ts || 0) - Number(byId[a].created_ts || 0));
    S.ui.changes = { byId, order };
  }

  function upsertChange(c) {
    if (!c || !c.id) return;
    const st = S.ui.changes;
    st.byId[c.id] = { ...(st.byId[c.id] || {}), ...c };
    if (!st.order.includes(c.id)) st.order.unshift(c.id);
    st.order.sort((a, b) => Number(st.byId[b]?.created_ts || 0) - Number(st.byId[a]?.created_ts || 0));
    if (S.viewer && S.viewer._scheduleDraw) S.viewer._scheduleDraw();
  }

  function rerenderChangeCards(cid) {
    (S.ui.chat || []).forEach((msg) => {
      if (msg.role !== 'assistant') return;
      const hit = (msg.tools || []).some((t) => t.changeId === cid || (t.changeIds || []).includes(cid)) || (msg.changeIds || []).includes(cid);
      if (hit) refreshMessage(msg);
    });
    if (S.view === 'connect') renderConnect();
    if (S.view === 'overview') renderOverview();
  }

  function changeCardHtml(cid, opts = {}) {
    const c = S.ui.changes.byId[cid];
    if (!c) return '';
    const busy = S.ui.changeBusy[cid] || '';
    const status = c.status || 'pending';
    const cls = CHANGE_STATUS_CLS[status] || 'gray';
    const statusText = c.status_label || CHANGE_STATUS_TEXT[status] || status;
    const actionText = CHANGE_ACTION_LABELS[c.action] || c.action || '';
    const diffRows = (c.diff || []).map((d) => `<div class="change-diff-row"><span class="change-diff-label">${esc(d.label || '')}</span><span class="change-diff-from">${esc(d.from || '')}</span><span class="change-diff-arrow">→</span><span class="change-diff-to">${esc(d.to || '')}</span></div>`).join('');
    const b = c.board || {};
    const proj = [b.title, b.board, b.pcb].filter(Boolean).map(esc).join(' / ') || '当前工程';
    let notes = '';
    const cErr = c.error && status !== 'executed' && status !== 'undone';
    if (cErr) notes += `<div class="change-note err">${icon('alert')}<span>${esc(c.error)}</span></div>`;
    const hasLocalProject = !!String((c.board && c.board.project_path) || '').trim();
    if (status === 'executed' && c.result && c.result.disk_verified === false && hasLocalProject) notes += `<div class="change-note warn">${icon('alert')}<span>修改已写入编辑器并调用保存，但未检测到工程文件落盘变化，请确认工程已真正保存。</span></div>`;
    if (status === 'executed' && c.result && c.result.sync_error) notes += `<div class="change-note warn">${icon('alert')}<span>自动刷新板图失败：${esc(c.result.sync_error)}。请手动点一次「同步嘉立创板图」。</span></div>`;
    if (status === 'undone' && c.result_undo && c.result_undo.disk_verified === false && hasLocalProject) notes += `<div class="change-note warn">${icon('alert')}<span>撤销已写入编辑器，但未检测到工程文件落盘变化，请确认已保存。</span></div>`;
    if (status === 'undone' && c.result_undo && c.result_undo.sync_error) notes += `<div class="change-note warn">${icon('alert')}<span>撤销后自动刷新板图失败：${esc(c.result_undo.sync_error)}。</span></div>`;
    if (c.backup && c.backup.name && (status === 'executed' || status === 'undone' || status === 'undo_failed')) {
      notes += `<div class="change-backup">${icon('folder')}<span>修改前已备份：<span class="mono">data/backups/${esc(c.backup.name)}</span>（${esc(c.backup.files ?? '—')} 个文件）</span></div>`;
    }
    const btns = [];
    const dis = busy ? 'disabled' : '';
    if (status === 'pending') {
      btns.push(`<button class="btn primary sm ${busy === 'confirm' ? 'loading' : ''}" type="button" data-change-confirm="${esc(c.id)}" ${dis}>${icon('check')}${busy === 'confirm' ? '执行中…' : '确认执行'}</button>`);
      btns.push(`<button class="btn ghost sm" type="button" data-change-cancel="${esc(c.id)}" ${dis}>${busy === 'cancel' ? '取消中…' : '取消'}</button>`);
    } else if (status === 'executed' || status === 'undo_failed') {
      btns.push(`<button class="btn ghost sm ${busy === 'undo' ? 'loading' : ''}" type="button" data-change-undo="${esc(c.id)}" ${dis}>${icon('rotate')}${busy === 'undo' ? '撤销中…' : '撤销修改'}</button>`);
    } else if (status === 'executing' || status === 'undoing') {
      btns.push(`<span class="change-working"><span class="mini-spin"></span>${status === 'undoing' ? '正在撤销并校验，请不要关闭嘉立创…' : '正在写入嘉立创并校验，请不要关闭嘉立创…'}</span>`);
    }
    if (!['executing', 'undoing'].includes(status)) {
      btns.push(`<button class="btn ghost sm" type="button" data-change-locate="${esc(c.id)}" ${dis}>${icon('board')}在板图定位</button>`);
    }
    const ico = status === 'pending' ? 'edit' : (status === 'executed' || status === 'undone' ? 'check' : (status === 'cancelled' ? 'x' : 'alert'));
    const targetText = c.target_type ? `对象 ${c.target_label || c.primitive_id || '—'}` : `器件 ${c.designator || '—'}`;
    return `<div class="change-card st-${esc(status)} ${opts.compact ? 'compact' : ''}" data-change-card="${esc(c.id)}">
      <div class="change-head">
        <span class="change-ico ${cls}">${icon(ico)}</span>
        <div class="change-head-main">
          <div class="change-title">${esc(c.title || actionText || '板图变更')} <span class="change-id mono">${esc(c.id)}</span></div>
          <div class="change-meta"><span class="badge ${cls}">${esc(statusText)}</span><span>${esc(actionText)}</span><span>${esc(fmtTime(c.updated_ts || c.created_ts || c.created_at))}</span></div>
        </div>
      </div>
      ${c.reason ? `<div class="change-reason"><b>AI 的修改理由</b>${esc(c.reason)}</div>` : ''}
      <div class="change-diff">${diffRows}</div>
      <div class="change-target">${icon('board')}<span>目标工程：${proj} · ${esc(targetText)}</span></div>
      ${notes}
      <div class="change-actions">${btns.join('')}</div>
    </div>`;
  }

  async function doChangeAction(kind, cid) {
    if (!cid || S.ui.changeBusy[cid]) return;
    if (kind === 'confirm' && !S.ui.changes.byId[cid]) return;
    S.ui.changeBusy[cid] = kind;
    rerenderChangeCards(cid);
    try {
      const res = await apiPost(`/api/changes/${encodeURIComponent(cid)}/${kind}`, {});
      if (res.change) upsertChange(res.change);
      if (res.board && res.board.snapshot) {
        S.board.snapshot = res.board.snapshot;
        ensureNetColors(S.board.snapshot);
        S.board.state = { ...S.board.state, ...(res.board.state || {}) };
        afterSnapshotChange({ fit: false });
      } else if (res.state) {
        applyBoardState(res.state, { noFly: true });
      }
      if (res.ok) {
        const base = res.summary || ({ confirm: '变更已执行', cancel: '变更已取消', undo: '变更已撤销' }[kind] || '操作完成');
        toast(res.warning ? `${base}（${res.warning}）` : base, res.warning ? 'warn' : 'success', res.warning ? 6000 : 3200);
      } else {
        toast((res.error && res.error.message) || '操作失败', 'error', 6000);
      }
    } catch (err) {
      toast('操作失败：' + ((err.payload && err.payload.error && err.payload.error.message) || err.message || String(err)), 'error', 6000);
    } finally {
      delete S.ui.changeBusy[cid];
      rerenderChangeCards(cid);
      refreshJlc().catch(() => {});
      if (S.viewer && S.viewer._scheduleDraw) S.viewer._scheduleDraw();
    }
  }

  function locateChange(cid) {
    const c = S.ui.changes.byId[cid];
    if (!c) return;
    if (c.target_type) {
      const pv = c.status === 'pending' ? c : { target_type: c.target_type, action: c.action, before: c.before, after: c.after };
      const go = () => {
        if (c.status === 'pending') applyBoardState({ preview_change_id: cid }, { noFly: true, local: true });
        if (S.viewer && S.viewer.flyToPrimitivePreview) S.viewer.flyToPrimitivePreview(pv);
      };
      if (S.view !== 'board') {
        setView('board');
        setTimeout(go, 280);
      } else {
        go();
      }
      return;
    }
    const des = ['executed', 'undo_failed', 'undoing'].includes(c.status)
      ? ((c.after && c.after.designator) || c.designator)
      : ((c.before && c.before.designator) || c.designator);
    if (!getComp(des)) { toast(`当前板图中找不到位号为 ${des} 的器件（可能需要先同步板图）。`, 'warn'); return; }
    const keepPreview = c.status === 'pending' ? cid : null;
    if (keepPreview) applyBoardState({ preview_change_id: keepPreview }, { noFly: true, local: true });
    const reframe = () => {
      if (!keepPreview || !S.viewer) return;
      applyBoardState({ preview_change_id: keepPreview }, { noFly: true, local: true });
      if (c.action === 'move' && S.viewer.flyToPreview) S.viewer.flyToPreview(c);
    };
    if (S.view !== 'board') {
      setView('board');
      setTimeout(() => { selectComponentByDes(des, { fly: true }); setTimeout(reframe, 360); }, 180);
    } else {
      selectComponentByDes(des, { fly: true });
      setTimeout(reframe, 360);
    }
  }

  function toolChipHtml(t) {
    const status = t.status || 'running';
    let ico = icon(status === 'error' ? 'x' : 'check');
    if (status === 'running') ico = '<span class="mini-spin"></span>';
    else if (status === 'cancelled') ico = icon('stop');
    let arg = '';
    if (t.args) {
      if (t.name === 'propose_primitive_change' || t.name === 'list_board_primitives') {
        const targetTxt = t.args.target === 'track' ? '走线' : (t.args.target === 'pour' ? '铺铜' : (t.args.target === 'via' ? '过孔' : '走线/铺铜/过孔'));
        arg = [targetTxt, CHANGE_ACTION_LABELS[t.args.action] || t.args.action || '', t.args.id ? String(t.args.id).slice(0, 8) : ''].filter(Boolean).join(' · ');
      } else if (t.args.designator) arg = t.args.designator + (t.name === 'propose_component_change' ? ` · ${CHANGE_ACTION_LABELS[t.args.action] || t.args.action || ''}` : '');
      else if (t.args.net) arg = t.args.net;
      else if (t.name === 'run_drc') arg = '实时检查';
      else if (t.name === 'jlc_api_doc') arg = t.args.class_name || t.args.method_name || t.args.search || 'API 文档';
      else if (t.name === 'jlc_mcp') arg = [t.args.action, t.args.path || t.args.query].filter(Boolean).join(' · ') || 'MCP';
      else if (t.name === 'lcsc_search_components') arg = t.args.keyword || '搜索元器件';
      else if (t.name === 'lcsc_get_component_detail' || t.name === 'lcsc_find_alternatives' || t.name === 'lcsc_get_datasheet_info') arg = t.args.product_code || '';
    }
    const argHtml = arg ? `<span class="tool-arg">${esc(arg)}</span>` : '';
    const sumHtml = status !== 'running' && t.summary ? `<span class="tool-summary" title="${esc(t.summary)}">${esc(t.summary)}</span>` : '';
    return `<div class="tool-chip ${esc(status)}"><span class="tool-ico">${ico}</span><span class="tool-name">${esc(t.label || t.name || '工具')}</span>${argHtml}${sumHtml}</div>`;
  }

  function thinkStateInfo(msg) {
    if (msg.error) return { cls: 'paused', sig: 'interrupted', html: '思考已中断' };
    if (msg.stopped) return { cls: 'paused', sig: 'stopped', html: '已暂停思考' };
    if (msg.streaming && !msg.content) return { cls: 'live', sig: 'live', html: '<span class="mini-spin"></span>思考中' };
    return { cls: 'done', sig: 'done', html: '已完成思考' };
  }

  function thinkStateHtml(msg) {
    const info = thinkStateInfo(msg);
    return `<span class="think-state ${info.cls}" data-sig="${info.sig}">${info.html}</span>`;
  }

  function toolListHtml(msg) {
    const tools = msg.tools || [];
    const notes = msg.notes || [];
    if (!tools.length && !notes.length) return '';
    const chips = tools.map(toolChipHtml).join('');
    const noteHtml = notes.map((n) => `<div class="tool-note${n.running ? ' running' : ''}${n.stopped ? ' stopped' : ''}">${n.running ? '<span class="mini-spin"></span>' : icon(n.stopped ? 'stop' : 'info')}<span>${esc(n.text)}</span>${n.stopped ? '<span class="tool-note-stop">已停止</span>' : ''}</div>`).join('');
    return `<div class="tool-list">${chips}${noteHtml}</div>`;
  }

  function thinkBoxHtml(msg) {
    if (!msg.thinking) return '';
    const open = !!S.ui.thinkOpen[msg.id];
    return `<div class="think-box ${open ? 'open' : ''}"><button type="button" class="think-toggle" data-think="${msg.id}">${icon('think')}<span>思考过程</span><span class="faint">· <span class="think-count">${msg.thinking.length}</span> 字</span>${thinkStateHtml(msg)}${icon('chevron-down', 'ic chev')}</button><div class="think-body">${esc(msg.thinking)}</div></div>`;
  }

  function errorBoxHtml(e) {
    return `<div class="msg-error"><strong>${icon('alert')}${esc(e.message || '请求失败')}${e.code ? ` <span class="mono" style="font-weight:500;font-size:10.5px;opacity:.75">[${esc(e.code)}]</span>` : ''}</strong>${e.hint ? `<div class="err-hint">${esc(e.hint)}</div>` : ''}${e.detail ? `<div class="err-detail">${esc(String(e.detail).slice(0, 320))}</div>` : ''}<button type="button" class="btn ghost sm" data-action="open-settings-ai">${icon('settings')}检查 AI 配置</button></div>`;
  }

  function changeIdsOf(msg) {
    return unique([...(msg.changeIds || []), ...(msg.tools || []).map((t) => t.changeId)].filter((id) => id && S.ui.changes.byId[id]));
  }

  function assistantShellHtml(msg) {
    return `<div class="msg assistant" data-mid="${msg.id}">
      <div class="msg-avatar">${icon('sparkles')}</div>
      <div class="msg-body">
        <div class="msg-role"><b>PCB 副驾</b><span>${fmtTime(msg.ts)}</span>${msg.offline ? '<span class="offline-tag">离线演示回答</span>' : ''}</div>
        <div class="msg-parts">
          <div class="msg-slot" data-slot="tools"></div>
          <div class="msg-slot" data-slot="think"></div>
          <div class="msg-slot" data-slot="content"></div>
          <div class="msg-slot" data-slot="typing"></div>
          <div class="msg-slot" data-slot="changes"></div>
          <div class="msg-slot" data-slot="error"></div>
          <div class="msg-slot" data-slot="stopped"></div>
        </div>
      </div>
    </div>`;
  }

  function setSlotHtml(slot, html) {
    if (!slot) return;
    const next = html || '';
    if ((slot._html || '') === next) return;
    slot._html = next;
    slot.innerHTML = next;
  }

  /** 原位更新消息内容：保留 .msg 根节点与各 slot 节点，避免流式刷新时反复重播入场动画 / 重置打字点动画。 */
  function patchAssistantMessage(el, msg) {
    const slot = (name) => el.querySelector(`.msg-slot[data-slot="${name}"]`);
    setSlotHtml(slot('tools'), toolListHtml(msg));

    const thinkSlot = slot('think');
    if (thinkSlot) {
      if (!msg.thinking) {
        if ((thinkSlot._html || '') !== '') { thinkSlot._html = ''; thinkSlot.innerHTML = ''; }
      } else if (!thinkSlot.querySelector('.think-box')) {
        const html = thinkBoxHtml(msg);
        thinkSlot._html = html;
        thinkSlot.innerHTML = html;
      } else {
        const box = thinkSlot.querySelector('.think-box');
        const body = box.querySelector('.think-body');
        if (body) {
          const stick = body.scrollHeight - body.scrollTop - body.clientHeight < 28;
          if (body.textContent !== msg.thinking) {
            body.textContent = msg.thinking;
            if (stick) body.scrollTop = body.scrollHeight;
          }
        }
        const cnt = box.querySelector('.think-count');
        if (cnt) cnt.textContent = String(msg.thinking.length);
        const st = box.querySelector('.think-state');
        const info = thinkStateInfo(msg);
        if (st && st.dataset.sig !== info.sig) {
          st.className = `think-state ${info.cls}`;
          st.innerHTML = info.html;
          st.dataset.sig = info.sig;
        }
      }
    }

    const contentSlot = slot('content');
    if (contentSlot) {
      if (!msg.content) {
        if ((contentSlot._html || '') !== '') { contentSlot._html = ''; contentSlot.innerHTML = ''; }
      } else {
        setSlotHtml(contentSlot, `<div class="msg-bubble md">${md(msg.content)}</div>`);
      }
    }

    const typingSlot = slot('typing');
    if (typingSlot) {
      const hasRunning = (msg.tools || []).some((t) => t.status === 'running') || (msg.notes || []).some((n) => n.running);
      const waiting = !!(msg.streaming && !msg.content && !msg.error && !msg.stopped && !hasRunning);
      const html = waiting ? '<div class="msg-typing"><span class="typing-dot"></span><span class="typing-dot"></span><span class="typing-dot"></span></div>' : '';
      setSlotHtml(typingSlot, html);
    }

    const changeSlot = slot('changes');
    if (changeSlot) {
      const ids = changeIdsOf(msg);
      const sig = ids.map((id) => {
        const c = S.ui.changes.byId[id] || {};
        return `${id}:${c.status || ''}:${c.status_label || ''}:${S.ui.changeBusy[id] || ''}`;
      }).join('|');
      if (!ids.length) {
        if (changeSlot._sig) { changeSlot._sig = ''; changeSlot.innerHTML = ''; }
      } else if (changeSlot._sig !== sig) {
        changeSlot._sig = sig;
        changeSlot.innerHTML = `<div class="change-list">${ids.map((id) => changeCardHtml(id)).join('')}</div>`;
      }
    }

    const errSlot = slot('error');
    if (errSlot) setSlotHtml(errSlot, msg.error ? errorBoxHtml(msg.error) : '');
    const stopSlot = slot('stopped');
    if (stopSlot) setSlotHtml(stopSlot, msg.stopped ? '<div class="msg-stopped">已停止生成，以上为已返回的内容。</div>' : '');
  }

  function renderMessageHtml(msg) {
    if (msg.role === 'user') {
      return `<div class="msg user" data-mid="${msg.id}">
        <div class="msg-avatar">你</div>
        <div class="msg-body">
          <div class="msg-role"><span>${fmtTime(msg.ts)}</span><b>你</b></div>
          <div class="msg-bubble">${esc(msg.content)}</div>
        </div>
      </div>`;
    }
    return assistantShellHtml(msg);
  }

  function refreshMessage(msg) {
    if (msg && msg._projectKey && S.ui.chatProjectKey && msg._projectKey !== S.ui.chatProjectKey) return;
    const list = $('#chatList');
    if (!list) return;
    let el = list.querySelector(`.msg[data-mid="${msg.id}"]`);
    if (!el) {
      const tmp = document.createElement('div');
      tmp.innerHTML = renderMessageHtml(msg);
      el = tmp.firstElementChild;
      if (!el) return;
      list.appendChild(el);
    }
    if (msg.role === 'assistant') patchAssistantMessage(el, msg);
    if (msg._pin) scrollChatBottom(true);
  }

  function queueMessageRefresh(msg) {
    if (msg._timer) return;
    msg._timer = setTimeout(() => { msg._timer = null; refreshMessage(msg); }, 45);
  }

  function markAssistantStopped(msg) {
    if (!msg || msg.role !== 'assistant') return;
    msg.stopped = true;
    msg.streaming = false;
    if (msg._timer) { clearTimeout(msg._timer); msg._timer = null; }
    (msg.tools || []).forEach((t) => {
      if (t.status === 'running') { t.status = 'cancelled'; t.summary = '已停止'; }
    });
    (msg.notes || []).forEach((n) => {
      if (n.running) { n.running = false; n.stopped = true; }
    });
  }

  function finishAssistant(msg) {
    msg.streaming = false;
    msg._pin = false;
    if (msg._timer) { clearTimeout(msg._timer); msg._timer = null; }
    if (!msg.error && !msg.content && !msg.stopped) msg.content = '（模型没有返回文本内容，可以重新发送，或换一个模型试试。）';
    refreshMessage(msg);
    if (isChatNearBottom()) scrollChatBottom(true);
    scheduleChatPersist();
  }

  function handleChatEvent(msg, ev) {
    if (!ev || !ev.type || msg.stopped) return;
    switch (ev.type) {
      case 'meta':
        msg.offline = !!ev.offline;
        if (ev.state) applyBoardState(ev.state, { noFly: true });
        break;
      case 'delta':
        msg.content += ev.text || '';
        queueMessageRefresh(msg);
        break;
      case 'thinking':
        msg.thinking += ev.text || '';
        queueMessageRefresh(msg);
        break;
      case 'status':
        (msg.notes || []).forEach((n) => { n.running = false; });
        msg.notes.push({ id: ++S.ui.toolSeq, text: ev.text || '', running: true });
        refreshMessage(msg);
        break;
      case 'tool_start':
        (msg.notes || []).forEach((n) => { n.running = false; });
        msg.tools.push({ id: ev.id || `t${++S.ui.toolSeq}`, name: ev.name, label: ev.label, args: ev.args || {}, status: 'running', summary: '' });
        refreshMessage(msg);
        break;
      case 'tool_result': {
        let t = msg.tools.find((x) => x.id === ev.id);
        if (!t) { t = { id: ev.id, name: ev.name, label: ev.label, args: {}, status: 'running', summary: '' }; msg.tools.push(t); }
        t.status = ev.ok ? 'done' : 'error';
        t.summary = ev.summary || (ev.ok ? '完成' : '失败');
        t.label = ev.label || t.label;
        if (ev.info && ev.info.change) {
          upsertChange(ev.info.change);
          t.changeId = ev.info.change.id;
          if (!(msg.changeIds || []).includes(ev.info.change.id)) msg.changeIds = [...(msg.changeIds || []), ev.info.change.id];
        }
        if (ev.state) applyBoardState(ev.state, { noFly: false });
        if (ev.info && ev.info.drc_total !== undefined) scheduleBoardRefresh();
        if (ev.info && ev.info.change && S.view === 'connect') renderConnect();
        refreshMessage(msg);
        break;
      }
      case 'error':
        msg.error = { message: ev.message || '请求失败', code: ev.code || '', detail: ev.detail || '', hint: ev.hint || '' };
        msg.streaming = false;
        refreshMessage(msg);
        break;
      case 'done':
        msg._done = true;
        msg.offline = !!ev.offline;
        if (ev.state) applyBoardState(ev.state, { noFly: false });
        if (!msg.content && ev.content) msg.content = ev.content;
        msg.streaming = false;
        refreshMessage(msg);
        break;
      default:
        break;
    }
  }

  function scheduleBoardRefresh() {
    clearTimeout(S.ui.toolRefreshTimer);
    S.ui.toolRefreshTimer = setTimeout(() => { refreshBoardFromServer({ fit: false }); }, 280);
  }

  async function sendChat(raw) {
    const text = String(raw || '').trim();
    if (!text) return;
    if (S.ui.streaming) { toast('上一条回答还在生成中，请稍候或先点击停止按钮。', 'info'); return; }
    const input = $('#chatInput');
    if (!S.ui.chatProjectKey) S.ui.chatProjectKey = chatProjectKeyNow();
    const chatKey = S.ui.chatProjectKey;
    const userMsg = { id: `m${++S.ui.msgSeq}`, role: 'user', content: text, ts: Date.now() / 1000, _projectKey: chatKey };
    S.ui.chat.push(userMsg);
    refreshMessage(userMsg);
    const asst = { id: `m${++S.ui.msgSeq}`, role: 'assistant', content: '', thinking: '', tools: [], notes: [], error: null, offline: false, streaming: true, stopped: false, ts: Date.now() / 1000, _pin: true, _projectKey: chatKey };
    S.ui.chat.push(asst);
    refreshMessage(asst);
    saveChatNow(chatKey);
    if (input) { input.value = ''; autoGrowInput(input); }
    S.ui.streaming = true;
    const ctrl = new AbortController();
    S.ui.abort = ctrl;
    renderAiChrome();
    scrollChatBottom(true);
    const history = S.ui.chat
      .filter((m) => m.role === 'user' || (m.role === 'assistant' && m.content && m.id !== asst.id))
      .map((m) => ({ role: m.role, content: m.content }))
      .slice(-30);
    try {
      const resp = await fetch('/api/ai/chat', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ messages: history }),
        signal: ctrl.signal,
      });
      if (!resp.ok || !resp.body) {
        let message = `AI 请求失败（HTTP ${resp.status}）`;
        try { const j = await resp.json(); message = j?.error?.message || message; } catch (e) { /* ignore */ }
        throw new Error(message);
      }
      const reader = resp.body.getReader();
      const dec = new TextDecoder('utf-8');
      let buf = '';
      const handleChunk = (chunk) => {
        for (const line of chunk.split('\n')) {
          const l = line.trim();
          if (!l.startsWith('data:')) continue;
          const payload = l.slice(5).trim();
          if (!payload) continue;
          let ev;
          try { ev = JSON.parse(payload); } catch (e) { continue; }
          handleChatEvent(asst, ev);
        }
      };
      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buf += dec.decode(value, { stream: true });
        let idx;
        while ((idx = buf.indexOf('\n\n')) >= 0) {
          const chunk = buf.slice(0, idx);
          buf = buf.slice(idx + 2);
          handleChunk(chunk);
        }
      }
      buf += dec.decode();
      if (buf.trim()) handleChunk(buf);
      if (!asst._done && !asst.error) finishAssistant(asst);
    } catch (err) {
      if ((err && err.name === 'AbortError') || asst.stopped) {
        markAssistantStopped(asst);
      } else {
        asst.error = {
          message: (err && err.message) ? err.message : '请求失败',
          hint: '请确认本地工作台服务仍在运行；如果是模型服务异常，请检查 AI 配置后重试。',
        };
      }
    } finally {
      if (S.ui.abort === ctrl) {
        S.ui.streaming = false;
        S.ui.abort = null;
      }
      if (asst.stopped) markAssistantStopped(asst);
      finishAssistant(asst);
      renderAiChrome();
    }
  }

  function stopChat() {
    let asst = null;
    for (let i = S.ui.chat.length - 1; i >= 0; i--) {
      const m = S.ui.chat[i];
      if (m.role === 'assistant' && m.streaming) { asst = m; break; }
    }
    if (asst) {
      markAssistantStopped(asst);
      asst._pin = false;
      refreshMessage(asst);
    }
    const ctrl = S.ui.abort;
    S.ui.streaming = false;
    S.ui.abort = null;
    if (ctrl) { try { ctrl.abort(); } catch (e) { /* ignore */ } }
    renderAiChrome();
  }

  function autoGrowInput(el) {
    if (!el) return;
    el.style.height = 'auto';
    el.style.height = Math.min(el.scrollHeight, 120) + 'px';
  }

  function syncComposer() {
    const streaming = S.ui.streaming;
    const input = $('#chatInput'), btn = $('#btnSend');
    if (btn) {
      if (streaming) {
        btn.classList.add('streaming');
        btn.innerHTML = icon('stop');
        btn.title = '停止生成';
        btn.disabled = false;
      } else {
        btn.classList.remove('streaming');
        btn.innerHTML = icon('send');
        btn.title = '发送（Enter）';
        btn.disabled = !(input && input.value.trim());
      }
    }
    }

  function renderAiChrome() {
    const snap = getSnap();
    if (!snap) return;
    const ai = S.settings?.ai || {};
    const cfg = !!ai.configured;
    const sel = getComp(getState().selected_component);
    const stats = snap.stats || {};
    const sub = $('#aiSub');
    if (sub) sub.textContent = `上下文：${stats.components ?? 0} 器件 · ${stats.nets ?? 0} 网络${sel ? ` · 已选 ${sel.designator}` : ''}`;
    const pill = $('#aiModelPill');
    if (pill) {
      pill.textContent = cfg ? (ai.model || '未命名模型') : '离线演示';
      pill.title = cfg ? `${providerById(ai.provider).label} · ${ai.model}` : '未配置可用的 AI API，当前使用离线演示回答';
    }
    const banner = $('#aiOfflineBanner');
    if (banner) banner.classList.toggle('hidden', cfg);
    const ctx = $('#ctxChip');
    if (ctx) ctx.textContent = `上下文：${sel ? '整板 + ' + sel.designator : '整板'}`;
    syncComposer();
  }

  // ========================================================================
  // 板图交互动作
  // ========================================================================
  async function connectJlc() {
    if (S.ui.mcpBusy) return;
    S.ui.mcpBusy = true;
    if (S.view === 'connect') renderConnect();
    try {
      const res = await apiPost('/api/mcp/start', {});
      if (res.mcp) S.jlc = { ...S.jlc, mcp: res.mcp };
      if (!res.ok) throw new Error((res.error && res.error.message) || '连接嘉立创失败');
      // 统一连接：启动 MCP 后自动挂接一个运行中的嘉立创会话（优先窗口会话）
      // CLI 偶尔会被嘉立创 Electron 壳拖慢，状态查询失败时自动重试一次，避免误报“没有运行中的会话”
      let st = null;
      for (let attempt = 0; attempt < 2; attempt++) {
        try {
          st = await apiGet('/api/jlc/status');
          if (st && st.ok !== false && ((st.sessions || []).length || !st.error)) break;
        } catch (e) { st = null; }
        if (attempt === 0) await new Promise((r) => setTimeout(r, 450));
      }
      let cliError = '';
      if (st && st.ok !== false) {
        const { ok, ...rest } = st;
        cliError = rest.error || '';
        // 状态查询临时失败时保留上一次已知会话列表，避免把已打开的嘉立创误判为未打开
        if (cliError && !(rest.sessions || []).length && (S.jlc.sessions || []).length) {
          rest.sessions = S.jlc.sessions;
        }
        S.jlc = { ...S.jlc, ...rest };
      }
      if (!S.jlc.attached_session && (S.jlc.sessions || []).length) {
        const list = S.jlc.sessions || [];
        const target = list.find((s) => !s.headless) || list[0];
        try {
          const att = await apiPost('/api/jlc/attach', { session_id: target.session_id });
          if (att && att.ok && att.jlc) S.jlc = { ...S.jlc, ...att.jlc };
          if (att && att.board) applyBoardPayload(att.board, { fit: false });
        } catch (e) {
          if (!cliError) cliError = (e.payload && e.payload.error && e.payload.error.message) || e.message || '';
        }
      }
      updateTopbar();
      if (S.jlc.connected && S.jlc.sync_error) {
        toast('已连接嘉立创，但自动同步板图失败：' + S.jlc.sync_error + '。请到板图工作区点「同步板图」重试。', 'warn', 6400);
      } else if (S.jlc.connected) {
        toast('已连接嘉立创，并已同步最新板图。', 'success', 4200);
      } else if (cliError) {
        toast('连接嘉立创失败：' + cliError + '，请稍后重试。', 'error', 6200);
      } else {
        toast('没有检测到运行中的嘉立创 EDA 会话；请确认嘉立创 EDA 已打开工程，稍等 2 秒后再点「连接嘉立创」。', 'warn', 5600);
      }
    } catch (err) {
      toast('连接嘉立创失败：' + ((err.payload && err.payload.error && err.payload.error.message) || err.message || String(err)), 'error', 6000);
    } finally {
      S.ui.mcpBusy = false;
      if (S.view === 'connect') renderConnect();
      renderOverview();
      refreshJlc().catch(() => {});
    }
  }

  async function disconnectJlc() {
    if (S.ui.mcpBusy) return;
    S.ui.mcpBusy = true;
    if (S.view === 'connect') renderConnect();
    const errors = [];
    try {
      const res = await apiPost('/api/mcp/stop', {});
      if (res.mcp) S.jlc = { ...S.jlc, mcp: res.mcp };
      if (!res.ok) errors.push((res.error && res.error.message) || '停止 MCP 连接失败');
    } catch (err) {
      errors.push((err.payload && err.payload.error && err.payload.error.message) || err.message || String(err));
    }
    try {
      const res = await apiPost('/api/jlc/disconnect', {});
      if (res && res.jlc) S.jlc = { ...S.jlc, ...res.jlc };
      else S.jlc = { ...S.jlc, connected: false, attached_session: null };
    } catch (err) {
      errors.push((err.payload && err.payload.error && err.payload.error.message) || err.message || String(err));
    }
    try {
      if (errors.length) toast('断开嘉立创连接失败：' + errors.join('；'), 'error', 5600);
      else toast('已断开嘉立创连接', 'success', 2800);
    } finally {
      S.ui.mcpBusy = false;
      updateTopbar();
      if (S.view === 'connect') renderConnect();
      renderOverview();
      refreshJlc().catch(() => {});
    }
  }

  async function toggleSkill(enabled) {
    if (S.ui.skillBusy) return;
    S.ui.skillBusy = true;
    if (S.view === 'board') renderBoardSide();
    try {
      const res = await apiPost('/api/skills/easyeda/toggle', { enabled: !!enabled });
      if (res.skill) S.jlc = { ...S.jlc, easyeda_skill: res.skill };
      if (res.settings) S.settings = res.settings;
      if (res.ok) {
        toast(enabled ? '已启用 EasyEDA 画板约束技能：AI 画板与审查将遵守文档约束' : '已停用 EasyEDA 画板约束技能', 'success', 3000);
      } else {
        toast((res.error && res.error.message) || '切换画板约束技能失败', 'error', 5000);
      }
    } catch (err) {
      toast('切换画板约束技能失败：' + ((err.payload && err.payload.error && err.payload.error.message) || err.message || String(err)), 'error', 5500);
    } finally {
      // 切开关的响应里已经带回最新 skill 状态，无需再请求 /api/jlc/status（该接口会扫描嘉立创会话，较慢，连续点击会被卡在“切换中…”）
      S.ui.skillBusy = false;
      if (S.view === 'board') renderBoardSide();
    }
  }

  function handleCanvasSelect(des) {
    des = String(des || '').trim();
    if (!des || !getComp(des)) return;
    const now = Date.now() / 1000;
    S.board.focusAppliedTs = now;
    applyBoardState({ selected_component: des, focus: { type: 'component', designator: des, ts: now } }, { noFly: true, local: true });
    apiPost('/api/jlc/action', { action: 'select_component', payload: { designator: des } }).then((res) => {
      if (res && res.ok) applyBoardState(res.state, { noFly: true });
      else if (res && res.error) toast('选中联动失败：' + (res.error.message || '未知错误'), 'warn');
    }).catch((err) => { toast('无法连接本地服务：' + err.message, 'error'); });
  }

  function selectComponentByDes(des, { fly = false } = {}) {
    const c = getComp(des);
    if (!c) { toast(`当前板图中没有位号为 ${des} 的器件。`, 'warn'); return; }
    if (fly && S.viewer) S.viewer.flyToComp(c.designator, { pulse: true });
    handleCanvasSelect(c.designator);
  }

  function toggleNet(name) {
    if (!name) return;
    if (getState().highlighted_net === name) { clearFocus(); return; }
    const now = Date.now() / 1000;
    S.board.focusAppliedTs = now;
    applyBoardState({ highlighted_net: name, focus: { type: 'net', net: name, ts: now } }, { noFly: true, local: true });
    apiPost('/api/jlc/action', { action: 'highlight_net', payload: { net: name } }).then((res) => {
      if (res && res.ok) applyBoardState(res.state, { noFly: true });
      else if (res && res.error) toast('高亮网络失败：' + (res.error.message || '未知错误'), 'warn');
    }).catch((err) => { toast('高亮网络失败：' + err.message, 'error'); });
  }

  function clearFocus() {
    S.board.focusAppliedTs = 0;
    applyBoardState({ selected_component: null, highlighted_net: null, focus: null }, { noFly: true, local: true });
    apiPost('/api/board/reset_focus', {}).then((res) => {
      if (res && res.state) applyBoardState(res.state, { noFly: true });
    }).catch(() => { /* 本地已清除，静默即可 */ });
  }

  function handleCanvasViolation(v, idx) {
    if (!v) return;
    const id = v.id || `drc-${idx}`;
    S.ui.selectedViolationId = id;
    if (v.x != null && v.y != null && S.viewer) S.viewer.flyToPoint(v.x, v.y, { scale: 1.9, pulseR: 200 });
    if (v.designator && getComp(v.designator)) handleCanvasSelect(v.designator);
    else renderBoardSide();
    if (S.viewer) S.viewer._scheduleDraw();
  }

  function focusViolationById(id) {
    const viols = getSnap()?.drc?.violations || [];
    const idx = viols.findIndex((v, i) => (v.id || `drc-${i}`) === id);
    if (idx < 0) return;
    const v = viols[idx];
    S.ui.selectedViolationId = id;
    const wasBoard = S.view === 'board';
    if (!wasBoard) setView('board');
    setTimeout(() => {
      if (v.x != null && v.y != null && S.viewer) S.viewer.flyToPoint(v.x, v.y, { scale: 1.9, pulseR: 200 });
      if (v.designator && getComp(v.designator)) handleCanvasSelect(v.designator);
      else renderBoardSide();
      if (S.viewer) S.viewer._scheduleDraw();
    }, wasBoard ? 30 : 140);
  }

  function goBoardThenChat(prompt) {
    if (!prompt) return;
    if (S.view !== 'board') {
      setView('board');
      setTimeout(() => sendChat(prompt), 220);
    } else {
      sendChat(prompt);
    }
  }

  // ========================================================================
  // 嘉立创同步 / 工程
  // ========================================================================
  function showStageLoading(show, title, sub) {
    const el = $('#stageLoading');
    if (!el) return;
    el.classList.toggle('hidden', !show);
    if (title) $('#stageLoadingTitle').textContent = title;
    if (sub) $('#stageLoadingSub').textContent = sub;
  }

  function syncBoardLoadingUI() {
    const btn = $('#btnSyncBoard');
    if (btn) {
      btn.classList.toggle('loading', S.ui.syncing);
      btn.disabled = !!S.ui.syncing;
    }
  }

  async function refreshJlc({ toastOnDone = false } = {}) {
    try {
      const data = await apiGet('/api/jlc/status');
      if (data && data.ok !== false) {
        const { ok, ...rest } = data;
        S.jlc = { ...S.jlc, ...rest };
        if (!rest.recent_projects) S.jlc.recent_projects = S.jlc.recent_projects || [];
        updateTopbar();
        if (S.view === 'connect') renderConnect();
        if (S.view === 'board') renderBoardSide();
        renderOverview();
        if (toastOnDone) toast('已重新检测嘉立创连接状态', 'info', 2400);
        return true;
      }
    } catch (e) {
      if (toastOnDone) toast('检测嘉立创状态失败：' + e.message, 'error');
    }
    return false;
  }

  async function syncBoard({ from = 'button', goBoard = true } = {}) {
    if (S.ui.syncing) return false;
    // 本地离线工程：同步板图 = 重新读取磁盘上的工程文件（只读），不要求连接嘉立创 EDA
    const curSnap = getSnap();
    if (isLocalSnapshot(curSnap) && curSnap.project_path) {
      return openLocalFromPath(curSnap.project_path, { from: 'sync', goBoard, pcbUuid: curSnap.pcb_uuid || '' });
    }
    // 没有挂接会话但存在运行中的会话：自动挂接第一个，减少一次点击
    if (!S.jlc.attached_session) {
      const alive = S.jlc.sessions || [];
      if (alive.length) {
        const target = alive.find((s) => !s.headless) || alive[0];
        try {
          const att = await apiPost('/api/jlc/attach', { session_id: target.session_id, sync: false });
          if (att && att.ok) S.jlc = { ...S.jlc, ...att.jlc };
        } catch (e) { /* ignore */ }
      }
    }
    if (!S.jlc.attached_session) {
      toast('还没有连接嘉立创 EDA 会话：请先在连接中心点「连接嘉立创」，或打开工程。', 'warn', 4600);
      if (from !== 'connect') setView('connect');
      return false;
    }
    S.ui.syncing = true;
    if (goBoard && S.view !== 'board') setView('board');
    showStageLoading(true, '正在从嘉立创同步板图…', '读取器件、焊盘、网络、走线、铺铜与 DRC 数据');
    syncBoardLoadingUI();
    if (S.view === 'board') { renderBoardSide(); }
    try {
      const res = await apiPost('/api/jlc/sync', {});
      if (!res.ok) throw new Error(res.error?.message || '同步失败');
      S.ui.syncing = false;
      showStageLoading(false);
      syncBoardLoadingUI();
      S.board.snapshot = res.board.snapshot;
      S.board.state = { ...S.board.state, ...res.board.state };
      // 同步完成后直接进入 PCB 分析视图（左侧保留原理图对照，可收起）
      if (res.jlc) S.jlc = { ...S.jlc, ...res.jlc };
      S.ui.netQuery = '';
      afterSnapshotChange({ fit: true });
      refreshProjectDocs({ forceSchematic: true }).catch(() => {});
      const st = res.board.snapshot.stats || {};
      toast(`已同步「${res.board.snapshot.board}」：${st.components ?? 0} 个器件 / ${st.nets ?? 0} 个网络${Number(st.drc_issues || 0) > 0 ? ` · DRC ${st.drc_issues} 项` : ''}`, 'success', 4200);
      if (res.board.warning) toast(res.board.warning, 'warn', 5200);
      return true;
    } catch (err) {
      S.ui.syncing = false;
      showStageLoading(false);
      syncBoardLoadingUI();
      toast('同步失败：' + (err.message || String(err)), 'error', 5600);
      renderAllViews();
      updateTopbar();
      return false;
    }
  }

  
  async function launchJlc(el) {
    if (S.ui.launching) return;
    S.ui.launching = true;
    if (el) { el.classList.add('loading'); el.disabled = true; }
    try {
      const res = await apiPost('/api/jlc/open', { path: null, headless: false });
      if (!res.ok) throw new Error(res.error?.message || '启动失败');
      toast('已启动嘉立创 EDA 专业版：请在编辑器里打开工程，再回到连接中心点「连接嘉立创」；板图同步按钮在板图工作区。', 'success', 4800);
      await refreshJlc();
    } catch (err) {
      toast('启动嘉立创 EDA 失败：' + (err.message || String(err)), 'error', 5200);
    }
    S.ui.launching = false;
    renderAllViews();
    updateTopbar();
  }

  async function openProjectFromPath(path) {
    path = String(path || '').trim();
    if (!path) { toast('请输入工程文件路径', 'warn'); return false; }
    if (S.ui.projectOpening) return false;
    S.ui.projectOpening = true;
    if (S.ui.modal && S.ui.modal.type === 'projects') renderProjectsModal();
    toast('正在启动嘉立创 EDA 并打开工程…首次打开可能需要几秒', 'info', 4200);
    try {
      const res = await apiPost('/api/jlc/open', { path });
      if (!res.ok) throw new Error(res.error?.message || '打开工程失败');
      const sess = res.session;
      if (sess && sess.session_id) {
        const att = await apiPost('/api/jlc/attach', { session_id: sess.session_id });
        if (!att.ok) throw new Error(att.error?.message || '连接嘉立创会话失败');
        S.jlc = { ...S.jlc, ...att.jlc };
      }
      closeModal();
      await refreshJlc();
      S.ui.projectOpening = false;
      renderAllViews();
      updateTopbar();
      await syncBoard({ from: 'open', goBoard: true });
      return true;
    } catch (err) {
      S.ui.projectOpening = false;
      toast('打开工程失败：' + (err.message || String(err)), 'error', 5600);
      if (S.ui.modal && S.ui.modal.type === 'projects') renderProjectsModal();
      else if (S.view === 'connect') renderConnect();
      return false;
    }
  }

  function openProjectByIndex(idx) {
    const p = (S.jlc.recent_projects || [])[idx];
    if (p && p.path) openProjectFromPath(p.path);
  }

  function supportsLocalOffline(path) {
    const s = String(path || '').trim().toLowerCase();
    return s.endsWith('.eprj3') || s.endsWith('.eprj2');
  }

  function openLocalProjectByIndex(idx) {
    const p = (S.jlc.recent_projects || [])[idx];
    if (p && p.path) openLocalFromPath(p.path);
  }

  /** 离线直接读取本地 .eprj3 / .eprj2 工程（不启动、不连接嘉立创 EDA），载入 PCB / 原理图工作区 */
  async function openLocalFromPath(path, { from = 'picker', goBoard = true, pcbUuid = '' } = {}) {
    path = String(path || '').trim();
    if (!path) { toast('请选择 .eprj3 或 .eprj2 工程文件', 'warn'); return false; }
    if (S.ui.projectOpening || S.ui.syncing) return false;
    const isSync = from === 'sync';
    if (isSync) S.ui.syncing = true; else S.ui.projectOpening = true;
    if (goBoard && S.view !== 'board') setView('board');
    showStageLoading(true, isSync ? '正在重新读取本地工程…' : '正在离线读取本地工程…', '直接解析 .eprj3 / .eprj2 板图数据，不需要启动嘉立创 EDA');
    syncBoardLoadingUI();
    if (S.ui.modal && S.ui.modal.type === 'projects') renderProjectsModal();
    try {
      const body = { path };
      if (pcbUuid) body.pcb_uuid = pcbUuid;
      const res = await apiPost('/api/local/open', body);
      if (!res || !res.ok) throw new Error(res?.error?.message || '离线读取工程失败');
      closeModal();
      S.board.snapshot = res.board.snapshot;
      S.board.state = { ...S.board.state, ...res.board.state };
      if (res.jlc) S.jlc = { ...S.jlc, ...res.jlc, connected: false, attached_session: null };
      S.ui.netQuery = '';
      if (res.docs) { S.ui.docs = res.docs; S.ui.docsSig = ''; S.ui.schSheet = ''; S.ui.boardDocKey = ''; }
      afterSnapshotChange({ fit: true });
      refreshProjectDocs({ forceSchematic: true }).catch(() => {});
      const snap = res.board.snapshot || {};
      const st = snap.stats || {};
      const fmt = String(snap.local_format || '').toUpperCase() || '本地工程';
      toast(`${isSync ? '已重新读取' : '已离线读取'}「${snap.title || snap.board || '本地工程'}」：${st.components ?? 0} 个器件 / ${st.nets ?? 0} 个网络 / ${st.tracks ?? 0} 段走线（${fmt} 本地只读）`, 'success', 4600);
      if (snap.local_note) toast(snap.local_note, 'info', 5200);
      if (res.board.warning) toast(res.board.warning, 'warn', 5200);
      return true;
    } catch (err) {
      toast((isSync ? '重新读取失败：' : '离线读取失败：') + (err.message || String(err)), 'error', 6000);
      if (S.ui.modal && S.ui.modal.type === 'projects') renderProjectsModal();
      else if (S.view === 'connect') renderConnect();
      else if (S.view === 'board') renderBoardSide();
      return false;
    } finally {
      S.ui.projectOpening = false;
      S.ui.syncing = false;
      showStageLoading(false);
      syncBoardLoadingUI();
      if (S.view === 'board') renderBoardSide();
      updateTopbar();
    }
  }

  // ==========================================================================
  // 审查 / BOM / 设置动作
  // ========================================================================
  async function runRealtimeDrc(el) {
    if (S.ui.runningDrc) return;
    const snap = getSnap();
    if (!snap) return;
    if (snap.source === 'demo') {
      toast('这是合成演示板，DRC 结果是内置示例数据。连接真实工程后可运行嘉立创实时 DRC。', 'info', 4200);
      return;
    }
    if (isLocalSnapshot(snap)) {
      toast('当前离线板图来自本地工程文件（只读），不包含嘉立创实时 DRC；请先连接嘉立创 EDA 并同步最新板图后再运行 DRC。', 'info', 5200);
      return;
    }
    if (!S.jlc.connected) {
      toast('尚未连接嘉立创 EDA，无法运行实时 DRC。请先在连接中心点「连接嘉立创」。', 'warn', 4200);
      return;
    }
    S.ui.runningDrc = true;
    renderReview();
    try {
      const res = await apiPost('/api/jlc/action', { action: 'run_drc', payload: {} });
      if (!res || !res.ok) throw new Error(res?.error?.message || 'DRC 运行失败');
      if (res.state) S.board.state = { ...S.board.state, ...res.state };
      await refreshBoardFromServer({ fit: false });
      const total = Number(getSnap()?.drc?.total ?? 0);
      toast(total > 0 ? `实时 DRC 完成：发现 ${total} 项违规` : '实时 DRC 完成：未发现违规', total > 0 ? 'warn' : 'success', 4200);
    } catch (err) {
      toast('运行 DRC 失败：' + (err.message || String(err)), 'error', 5200);
    } finally {
      S.ui.runningDrc = false;
      if (S.view === 'review') renderReview();
    }
  }

  async function exportReport(el) {
    if (S.ui.exportingReport) return;
    S.ui.exportingReport = true;
    if (el) { el.classList.add('loading'); el.disabled = true; }
    try {
      const conversation = S.ui.chat
        .filter((m) => m.role === 'user' || (m.role === 'assistant' && m.content))
        .map((m) => ({ role: m.role, content: m.content }));
      const res = await apiPost('/api/export/report', { conversation });
      if (!res.ok) throw new Error(res.error?.message || '导出失败');
      const a = document.createElement('a');
      a.href = res.url;
      a.download = res.file || 'PCB审查报告.md';
      document.body.appendChild(a); a.click(); a.remove();
      toast(`已导出审查报告：${res.file}（${Math.max(1, Math.round((res.size || 0) / 1024))} KB）`, 'success', 4600);
    } catch (err) {
      toast('导出失败：' + (err.message || String(err)), 'error', 5000);
    } finally {
      S.ui.exportingReport = false;
      if (el) { el.classList.remove('loading'); el.disabled = false; }
    }
  }

  function exportBom() {
    try {
      const a = document.createElement('a');
      a.href = '/api/export/bom.csv';
      document.body.appendChild(a); a.click(); a.remove();
      toast('已开始导出 BOM CSV（UTF-8 带 BOM，可直接用 Excel 打开）', 'success', 3800);
    } catch (e) {
      toast('导出 BOM 失败：' + e.message, 'error');
    }
  }

  async function loadDemo() {
    try {
      const res = await apiPost('/api/board/demo', {});
      if (!res.ok) throw new Error(res.error?.message || '切换失败');
      S.board.snapshot = res.board.snapshot;
      S.board.state = { ...S.board.state, ...res.board.state };
      S.ui.netQuery = '';
      closeModal();
      afterSnapshotChange({ fit: true });
      setView('overview');
      toast('已切换到内置演示板 LumenDrive-M1', 'success');
    } catch (err) {
      toast('切换演示板失败：' + (err.message || String(err)), 'error');
    }
  }

  async function afterSettingsChanged() {
    if (S.settings?.ai) S.board.state.ai_configured = !!S.settings.ai.configured;
    renderAllViews();
    updateTopbar();
    renderAiChrome();
    refreshBalance();
    await refreshJlc();
  }

  // ---------- 连接中心：测试当前 AI ----------
  async function testCurrentAi() {
    if (S.ui.connectAiTest?.type === 'loading') return;
    const ai = S.settings.ai || {};
    const localLike = ai.provider === 'ollama' || (ai.provider === 'custom' && /127\.0\.0\.1|localhost/.test(ai.base_url || ''));
    if (!ai.configured && !localLike) {
      S.ui.connectAiTest = { type: 'warn', message: '还没有可用的 AI 配置（缺少 API Key、Base URL 或模型）。请先点击“配置 AI 接口”完成配置并保存。' };
      if (S.view === 'connect') renderConnect();
      return;
    }
    S.ui.connectAiTest = { type: 'loading', message: '正在向模型发送测试请求…' };
    if (S.view === 'connect') renderConnect();
    try {
      const res = await apiPost('/api/ai/test', {});
      if (res.ok) S.ui.connectAiTest = { type: 'ok', result: res.result };
      else S.ui.connectAiTest = { type: 'err', error: res.error || { message: '连接失败' } };
    } catch (err) {
      S.ui.connectAiTest = { type: 'err', error: err.payload?.error || { message: err.message || '测试失败' } };
    }
    if (S.view === 'connect') renderConnect();
  }

  // ========================================================================
  // 设置弹窗
  // ========================================================================
  function openSettings(tab = 'ai') {
    if (!S.settings) return;
    const pub = S.settings;
    S.ui.modal = { type: 'settings' };
    S.ui.sd = {
      tab: ['ai', 'jlc', 'workbench'].includes(tab) ? tab : 'ai',
      ai: { ...pub.ai },
      jlc: { ...pub.jlc, project_dirs_text: (pub.jlc.project_dirs || []).join('\n') },
      ui: { ...pub.ui },
      keyInput: '',
      clearKey: false,
      test: null,
      models: [],
      pulling: false,
      saving: false,
    };
    renderSettingsModal();
  }

  function sdSelectProvider(id) {
    const sd = S.ui.sd;
    if (!sd) return;
    const p = providerById(id);
    const saved = S.settings.ai || {};
    sd.ai.provider = id;
    sd.models = [];
    sd.test = null;
    sd.keyInput = '';
    sd.clearKey = false;
    if (id === saved.provider) {
      sd.ai.base_url = saved.base_url;
      sd.ai.model = saved.model;
    } else {
      sd.ai.base_url = p.base_url || '';
      sd.ai.model = (p.models && p.models[0]) || '';
    }
    renderSettingsModal();
  }

  function aiDraftPayload() {
    const sd = S.ui.sd;
    const out = {
      provider: sd.ai.provider,
      base_url: String(sd.ai.base_url || '').trim(),
      model: String(sd.ai.model || '').trim(),
      temperature: Number(sd.ai.temperature ?? 0.3),
      max_tokens: clamp(parseInt(sd.ai.max_tokens || 32768, 10) || 32768, 128, 393216),
    };
    const k = String(sd.keyInput || '').trim();
    if (k) out.api_key = k;
    return out;
  }

  async function runAiTestFromModal() {
    const sd = S.ui.sd;
    if (!sd || sd.test?.type === 'loading') return;
    const saved = S.settings.ai || {};
    const curP = providerById(sd.ai.provider);
    const key = String(sd.keyInput || '').trim();
    if (sd.ai.provider !== saved.provider && !key && curP.key_required !== false) {
      sd.test = { type: 'err', error: { message: '更换服务商后需要填写新的 API Key 才能测试。', hint: '填入新服务商的 Key，或先切回原来的服务商测试已保存的配置。' } };
      renderSettingsModal();
      return;
    }
    sd.test = { type: 'loading', message: '正在发送测试对话…' };
    renderSettingsModal();
    try {
      const res = await apiPost('/api/ai/test', { ai: aiDraftPayload() });
      if (res.ok) sd.test = { type: 'ok', result: res.result };
      else sd.test = { type: 'err', error: res.error || { message: '连接失败' } };
    } catch (err) {
      sd.test = { type: 'err', error: err.payload?.error || { message: err.message || '测试失败' } };
    }
    if (S.ui.modal?.type === 'settings' && S.ui.sd === sd) renderSettingsModal();
  }

  async function pullModelsFromModal() {
    const sd = S.ui.sd;
    if (!sd || sd.pulling) return;
    const saved = S.settings.ai || {};
    const curP = providerById(sd.ai.provider);
    const key = String(sd.keyInput || '').trim();
    if (sd.ai.provider !== saved.provider && !key && curP.key_required !== false) {
      sd.test = { type: 'err', error: { message: '更换服务商后需要填写新的 API Key 才能拉取模型。' } };
      renderSettingsModal();
      return;
    }
    sd.pulling = true;
    sd.test = null;
    renderSettingsModal();
    try {
      const res = await apiPost('/api/ai/models', { ai: aiDraftPayload() });
      if (res.ok && Array.isArray(res.models)) {
        sd.models = res.models;
        toast(`已拉取 ${res.models.length} 个模型`, 'success', 2600);
      } else {
        sd.test = { type: 'err', error: res.error || { message: '拉取模型失败' } };
      }
    } catch (err) {
      sd.test = { type: 'err', error: err.payload?.error || { message: err.message || '拉取模型失败' } };
    }
    sd.pulling = false;
    if (S.ui.modal?.type === 'settings' && S.ui.sd === sd) renderSettingsModal();
  }

  async function saveSettingsFromModal() {
    const sd = S.ui.sd;
    if (!sd || sd.saving) return;
    const saved = S.settings;
    const sameProv = sd.ai.provider === saved.ai.provider;
    const key = String(sd.keyInput || '').trim();
    const payload = {
      ai: {
        provider: sd.ai.provider,
        base_url: String(sd.ai.base_url || '').trim(),
        model: String(sd.ai.model || '').trim(),
        temperature: Number(sd.ai.temperature ?? 0.3),
        max_tokens: clamp(parseInt(sd.ai.max_tokens || 32768, 10) || 32768, 128, 393216),
      },
      jlc: {
        exe_path: String(sd.jlc.exe_path || '').trim(),
        project_dirs: sd.jlc.project_dirs_text || '',
        allow_ai_writes: sd.jlc.allow_ai_writes !== false,
      },
      ui: { allow_view_actions: !!sd.ui.allow_view_actions },
    };
    if (key) payload.ai.api_key = key;
    if (!key && (sd.clearKey || !sameProv)) payload.clear_api_key = true;
    sd.saving = true;
    const btn = $('#btnModalSave');
    if (btn) { btn.classList.add('loading'); btn.disabled = true; btn.textContent = '保存中…'; }
    try {
      const res = await apiPost('/api/settings', payload);
      if (!res.ok) throw new Error(res.error?.message || '保存失败');
      S.settings = res.settings;
      S.providers = res.settings.providers || S.providers;
      if (res.jlc) S.jlc = { ...S.jlc, ...res.jlc };
      sd.saving = false;
      closeModal();
      toast('设置已保存', 'success', 2600);
      await afterSettingsChanged();
    } catch (err) {
      sd.saving = false;
      if (btn) { btn.classList.remove('loading'); btn.disabled = false; btn.textContent = '保存设置'; }
      toast('保存设置失败：' + (err.message || String(err)), 'error', 5000);
    }
  }

  function bindSettingsModal() {
    const root = $('#modalRoot'), sd = S.ui.sd;
    if (!root || !sd) return;
    const q = (sel) => root.querySelector(sel);
    root.querySelectorAll('[data-close-modal]').forEach((b) => b.addEventListener('click', () => { if (!sd.saving) closeModal(); }));
    const bc = root.querySelector('.modal-backdrop');
    bc?.addEventListener('mousedown', (e) => { if (e.target === bc && !sd.saving) closeModal(); });
    root.querySelectorAll('.modal-tab').forEach((b) => b.addEventListener('click', () => { sd.tab = b.dataset.tab; renderSettingsModal(); }));
    q('#btnModalCancel')?.addEventListener('click', () => { if (!sd.saving) closeModal(); });
    q('#btnModalSave')?.addEventListener('click', saveSettingsFromModal);
    if (sd.tab === 'ai') {
      q('#setBaseUrl')?.addEventListener('input', (e) => { sd.ai.base_url = e.target.value; });
      q('#setModel')?.addEventListener('input', (e) => { sd.ai.model = e.target.value; });
      q('#setApiKey')?.addEventListener('input', (e) => { sd.keyInput = e.target.value; });
      q('#btnToggleKey')?.addEventListener('click', () => {
        const inp = q('#setApiKey');
        if (!inp) return;
        const show = inp.type === 'password';
        inp.type = show ? 'text' : 'password';
        const b = q('#btnToggleKey');
        if (b) b.innerHTML = icon(show ? 'eye-off' : 'eye');
      });
      q('#btnClearKey')?.addEventListener('click', () => { sd.clearKey = !sd.clearKey; sd.keyInput = ''; sd.test = null; renderSettingsModal(); });
      q('#setTemp')?.addEventListener('input', (e) => {
        const val = parseFloat(e.target.value);
        sd.ai.temperature = isNaN(val) ? 0.3 : val;
        const tv = q('#tempVal');
        if (tv) tv.textContent = Number(sd.ai.temperature).toFixed(2);
      });
      q('#setMaxTokens')?.addEventListener('input', (e) => {
        const v = parseInt(e.target.value, 10);
        sd.ai.max_tokens = isNaN(v) ? 32768 : clamp(v, 128, 393216);
      });
      root.querySelectorAll('[data-provider]').forEach((b) => b.addEventListener('click', () => sdSelectProvider(b.dataset.provider)));
      root.querySelectorAll('[data-model]').forEach((b) => b.addEventListener('click', () => {
        const m = b.dataset.model;
        sd.ai.model = m;
        const inp = q('#setModel');
        if (inp) inp.value = m;
        root.querySelectorAll('.model-sug').forEach((x) => x.classList.toggle('active', x.dataset.model === m));
      }));
      q('#btnPullModels')?.addEventListener('click', pullModelsFromModal);
      q('#btnTestAi')?.addEventListener('click', runAiTestFromModal);
    }
    if (sd.tab === 'jlc') {
      q('#setJlcExe')?.addEventListener('input', (e) => { sd.jlc.exe_path = e.target.value; });
      q('#setJlcDirs')?.addEventListener('input', (e) => { sd.jlc.project_dirs_text = e.target.value; });
            q('#swAllowWrites')?.addEventListener('click', () => {
        sd.jlc.allow_ai_writes = sd.jlc.allow_ai_writes === false;
        q('#swAllowWrites')?.classList.toggle('on', sd.jlc.allow_ai_writes !== false);
      });
    }
    if (sd.tab === 'workbench') {
      q('#swAllowView')?.addEventListener('click', () => {
        sd.ui.allow_view_actions = !sd.ui.allow_view_actions;
        q('#swAllowView')?.classList.toggle('on', sd.ui.allow_view_actions);
      });
    }
  }

  function renderSettingsModal() {
    const root = $('#modalRoot'), sd = S.ui.sd;
    if (!root || !sd) return;
    const tab = sd.tab;
    const saved = S.settings;
    const curP = providerById(sd.ai.provider);
    const tabs = [['ai', 'sparkles', 'AI 接口'], ['jlc', 'plug', '嘉立创 EDA'], ['workbench', 'settings', '工作台']];
    const tabHtml = tabs.map(([k, ic, label]) => `<button type="button" class="modal-tab ${tab === k ? 'active' : ''}" data-tab="${k}">${icon(ic)}${label}</button>`).join('');
    let body = '';
    const footNote = '保存后立即生效 · 所有设置仅保存在本机';

    if (tab === 'ai') {
      const provCards = (S.providers || []).map((p) => `<button type="button" class="provider-card ${sd.ai.provider === p.id ? 'active' : ''}" data-provider="${esc(p.id)}"><span class="provider-card-top"><span class="provider-dot" style="background:${p.accent || '#94a3b8'}"></span>${esc(String(p.label || p.id).replace(/（.*）/, ''))}</span><small>${esc(p.base_url ? urlHost(p.base_url) : '自定义 Base URL')}</small></button>`).join('');
      const models = unique([...(sd.models || []), ...(curP.models || [])]);
      const sameProv = sd.ai.provider === saved.ai.provider;
      const keySetVisible = !!(sameProv && sd.ai.api_key_set && !sd.clearKey);
      const keyRequired = curP.key_required !== false;
      const temp = Number(sd.ai.temperature ?? 0.3);
      body = `
        <div class="field full" style="margin-bottom:13px">
          <label>选择 AI 服务商 <small>${esc(curP.hint || '')}</small></label>
          <div class="provider-grid">${provCards}</div>
          <div class="hint">全部使用 OpenAI 兼容的 /chat/completions 协议；选“自定义”可填写任意网关、代理或本地推理服务。</div>
        </div>
        <div class="form-grid">
          <div class="field">
            <label>Base URL <small>兼容 OpenAI 接口地址</small></label>
            <input class="input" id="setBaseUrl" value="${esc(sd.ai.base_url || '')}" placeholder="https://api.deepseek.com/v1" spellcheck="false" autocomplete="off">
            <div class="hint">程序会自动拼接到 /chat/completions 与 /models。</div>
          </div>
          <div class="field">
            <label>模型名称 <small>可手填、点选或拉取</small></label>
            <div class="input-row">
              <input class="input" id="setModel" value="${esc(sd.ai.model || '')}" placeholder="例如 deepseek-chat" spellcheck="false" autocomplete="off">
              <button class="btn ghost sm" id="btnPullModels" type="button" style="height:36px" ${sd.pulling ? 'disabled' : ''}>${icon('refresh')}${sd.pulling ? '拉取中…' : '拉取模型'}</button>
            </div>
            <div class="search-model-list" id="modelSuggest">${models.slice(0, 20).map((m) => `<button type="button" class="model-sug ${sd.ai.model === m ? 'active' : ''}" data-model="${esc(m)}">${esc(m)}</button>`).join('') || '<span class="hint">暂无候选模型，点击“拉取模型”或直接手动输入。</span>'}</div>
          </div>
          <div class="field full">
            <label>API Key <small>${keySetVisible ? `已保存：${esc(sd.ai.api_key_masked || '••••••••')}` : (sd.clearKey && sameProv ? '已标记清除，保存后生效' : (keyRequired ? '必填 · 仅保存在本机' : '该服务商可留空'))}</small></label>
            <div class="input-row">
              <input class="input" id="setApiKey" type="password" value="${esc(sd.keyInput || '')}" placeholder="${keySetVisible ? '留空表示不修改已保存的 Key' : (keyRequired ? '输入 API Key（例如 sk-...）' : '本地服务可留空')}" spellcheck="false" autocomplete="new-password">
              <button class="btn ghost" id="btnToggleKey" type="button" title="显示 / 隐藏">${icon('eye')}</button>
              ${sameProv && sd.ai.api_key_set ? `<button class="btn ${sd.clearKey ? 'ghost' : 'danger'}" id="btnClearKey" type="button">${sd.clearKey ? '撤销清除' : '清除'}</button>` : ''}
            </div>
            <div class="hint">Key 只保存在本机 <code>data/settings.json</code>，接口与页面只返回掩码；更换服务商时旧 Key 会被清除，除非输入新的 Key。环境变量 <code>PCB_COPILOT_API_KEY</code> 也可提供 Key（不落盘、优先级更高）。</div>
          </div>
          <div class="field">
            <label>温度 Temperature <small>越低越稳定，建议 0.2–0.5</small></label>
            <div class="range-wrap"><input type="range" id="setTemp" min="0" max="1.5" step="0.05" value="${temp}"><span class="range-val" id="tempVal">${temp.toFixed(2)}</span></div>
          </div>
          <div class="field">
            <label>最大输出 tokens <small>默认 32768 · 最高 393216（不要超过所选模型上限）</small></label>
            <input class="input" id="setMaxTokens" type="number" min="128" max="393216" step="128" value="${Number(sd.ai.max_tokens || 32768)}">
          </div>
        </div>
        <div style="display:flex;gap:9px;align-items:center;margin-top:13px;flex-wrap:wrap">
          <button class="btn ghost" id="btnTestAi" type="button" ${sd.test?.type === 'loading' ? 'disabled' : ''}>${icon('bolt')}${sd.test?.type === 'loading' ? '测试中…' : '测试连接'}</button>
          <span class="hint">用当前表单参数（无需先保存）发送一次最小对话请求，验证地址、Key 与模型。</span>
        </div>
        <div id="aiTestResult">${testResultHtml(sd.test)}</div>`;
    } else if (tab === 'jlc') {
      const exeOk = !!saved.jlc.exe_exists;
      body = `
        <div class="form-grid">
          <div class="field full">
            <label>嘉立创 EDA 专业版可执行文件 <small>${exeOk ? '当前路径可用' : '当前路径未找到'}</small></label>
            <input class="input" id="setJlcExe" value="${esc(sd.jlc.exe_path || '')}" placeholder="E:\\lceda-pro\\lceda-pro.exe" spellcheck="false">
            <div class="hint">工作台通过该程序的官方命令行接口（open / session / invoke）读取板图、同步选中与高亮；受控写入则经由本机托管的 <span class="mono">lceda-pro --mcp http</span> 通道执行。</div>
          </div>
          <div class="field full">
            <label>工程扫描目录 <small>每行一个路径</small></label>
            <textarea class="input" id="setJlcDirs" rows="4" spellcheck="false">${esc(sd.jlc.project_dirs_text || '')}</textarea>
            <div class="hint">在这些目录中递归查找 .eprj3 / .eprj2 / .epro2 等嘉立创工程，用于“打开工程”列表；内置示例工程始终置顶。</div>
          </div>
        </div>
        <div class="settings-row" style="margin-top:12px">
          <div class="settings-row-main"><b>允许 AI 提议修改板图（受控写入）</b><span>开启后 AI 可生成器件 move（移动器件）/ set_value（改器件值）/ set_designator（改位号），以及走线/铺铜/过孔 add / update / delete 的待确认变更；必须由你在卡片上点击「确认执行」才会通过 MCP（走线/铺铜/过孔分别调用 Line/Pour/Via API）写入，执行前自动备份到 data/backups，执行后可撤销一次。铺铜或走线修改会自动重建覆铜并保存工程，过孔修改自动保存并同步板图。关闭后 AI 只能分析。</span></div>
          <button type="button" class="switch ${sd.jlc.allow_ai_writes !== false ? 'on' : ''}" id="swAllowWrites" aria-label="允许 AI 修改板图"></button>
        </div>
        <div class="notice info" style="margin-top:12px">${icon('info')}<span>当前检测：${exeOk ? `已找到嘉立创 EDA <b>v${esc(S.jlc.version || '—')}</b>，${(S.jlc.sessions || []).length} 个会话运行中。` : '未在指定路径找到 lceda-pro.exe，请检查安装位置。'} 修改路径保存后会自动重新检测，无需重启工作台。</span></div>`;
    } else {
      body = `
        <div class="settings-about">
          <div class="about-item"><span>应用版本</span><b>v${esc(S.app?.version || '0.3.1')} · 本地工作台</b></div>
          <div class="about-item"><span>本地服务</span><b>http://127.0.0.1:${esc(String(S.app?.port || 8765))}</b></div>
          <div class="about-item full"><span>数据目录（配置 / 缓存 / 导出）</span><b>${esc(S.app?.data_dir || '')}</b></div>
          <div class="about-item full"><span>安装目录</span><b>${esc(S.app?.base_dir || '')}</b></div>
        </div>
        <div style="margin-top:13px">
          <div class="settings-row"><div class="settings-row-main"><b>允许 AI 与手动点选联动嘉立创 EDA 视图</b><span>选中器件、高亮网络时，同步在嘉立创编辑器中定位和缩放；关闭后只在本地工作台生效。</span></div><button type="button" class="switch ${sd.ui.allow_view_actions ? 'on' : ''}" id="swAllowView" aria-label="允许联动视图"></button></div>
          <div class="settings-row"><div class="settings-row-main"><b>重新载入内置演示板</b><span>不删除设置与嘉立创缓存，只把当前工作台切换回合成的 LumenDrive-M1 演示板，用于体验或演示。</span></div><button class="btn ghost sm" type="button" data-action="load-demo">${icon('rotate')}载入演示板</button></div>
        </div>
        <div class="notice" style="margin-top:12px">${icon('info')}<span>所有数据只保存在本机：嘉立创桥接走本地官方 CLI，AI 请求从本机直接发往你配置的服务商，不经过任何中转服务器。</span></div>`;
    }

    root.innerHTML = `<div class="modal-backdrop">
      <div class="modal" role="dialog" aria-modal="true" aria-label="设置">
        <div class="modal-head">
          <div><h2 class="modal-title">${icon('settings')}设置</h2><div class="modal-sub">连接 AI 与嘉立创 EDA，调整工作台行为。所有配置都保存在这台电脑上。</div></div>
          <button type="button" class="icon-btn" data-close-modal title="关闭">${icon('x')}</button>
        </div>
        <div class="modal-tabs">${tabHtml}</div>
        <div class="modal-body">${body}</div>
        <div class="modal-foot">
          <div class="modal-foot-note">${footNote}</div>
          <div class="modal-foot-actions">
            <button class="btn ghost" id="btnModalCancel" type="button">取消</button>
            <button class="btn primary ${sd.saving ? 'loading' : ''}" id="btnModalSave" type="button" ${sd.saving ? 'disabled' : ''}>${sd.saving ? '保存中…' : '保存设置'}</button>
          </div>
        </div>
      </div>
    </div>`;
    bindSettingsModal();
  }

  function closeModal() {
    const root = $('#modalRoot');
    if (root) root.innerHTML = '';
    S.ui.modal = null;
    S.ui.sd = null;
  }

  // ========================================================================
  // 新建工程（本地工程目录 + 嘉立创 EDA 同名空白工程）
  // ========================================================================
  function joinLocalPath(parent, name) {
    const p = String(parent || '').trim().replace(/[\\/]+$/, '');
    const n = String(name || '').trim();
    if (!p) return n;
    if (!n) return p;
    const sep = (p.includes('\\') || /^[A-Za-z]:/.test(p)) ? '\\' : '/';
    return p + sep + n;
  }

  function openNewProjectModal() {
    if (S.ui.modal?.type === 'new-project' && S.ui.newProj?.busy) return;
    const defaultDir = S.jlc?.new_project_dir || 'E:\\豆包生成文件\\PCB_Projects';
    S.ui.newProj = { name: '', parent: defaultDir, busy: false, error: '' };
    S.ui.modal = { type: 'new-project' };
    renderNewProjectModal();
    setTimeout(() => { const inp = $('#newProjName'); if (inp) inp.focus(); }, 30);
  }

  function renderNewProjectModal() {
    const root = $('#modalRoot');
    const np = S.ui.newProj;
    if (!root || S.ui.modal?.type !== 'new-project' || !np) return;
    const busy = !!np.busy;
    const defaultDir = S.jlc?.new_project_dir || 'E:\\豆包生成文件\\PCB_Projects';
    const parent = np.parent || defaultDir;
    const previewPath = joinLocalPath(parent, String(np.name || '').trim() || '工程名');
    root.innerHTML = `<div class="modal-backdrop">
      <div class="modal sm newproj-modal" role="dialog" aria-modal="true" aria-label="新建工程">
        <div class="modal-head">
          <div><h2 class="modal-title">${icon('plus')}新建工程</h2><div class="modal-sub">同时在嘉立创 EDA 新建一个同名空白工程，并在本地建立对应的工程目录。</div></div>
          <button type="button" class="icon-btn" data-close-modal title="关闭" ${busy ? 'disabled' : ''}>${icon('x')}</button>
        </div>
        <div class="modal-body">
          <div class="newproj-form">
            <div class="field full">
              <label for="newProjName">工程名称 <small>必填 · 最多 50 个字符</small></label>
              <input class="input" id="newProjName" type="text" maxlength="50" value="${esc(np.name || '')}" placeholder="例如：电机驱动_v1" autocomplete="off" spellcheck="false" ${busy ? 'disabled' : ''}>
            </div>
            <div class="field full">
              <label for="newProjParent">本地工程保存位置 <small>本地目录将建在该文件夹下</small></label>
              <input class="input mono" id="newProjParent" type="text" value="${esc(parent)}" placeholder="${esc(defaultDir)}" autocomplete="off" spellcheck="false" ${busy ? 'disabled' : ''}>
            </div>
            <div class="newproj-preview"><span class="newproj-preview-label">本地目录</span><code id="newProjPathPreview">${esc(previewPath)}</code></div>
            <div class="notice info">${icon('info')}<span><b>会同时创建：</b>① 本地工程目录（含 <span class="mono">project.json</span> 工程清单与空白工程备份 <span class="mono">.epro2</span>）；② 嘉立创 EDA 同名空白工程并自动切换到它，默认生成 <b>Board1 / Schematic1 / PCB1</b>；创建完成后工作台自动刷新原理图与空白 PCB。</span></div>
            <div class="notice warn">${icon('alert')}<span>新建工程会切换嘉立创当前工程并尝试保存当前文档；如果当前工程还有未保存修改，建议先在嘉立创里按 <b>Ctrl+S</b> 保存。</span></div>
            <div id="newProjStatus" class="newproj-status ${busy ? '' : 'hidden'}"><span class="mini-spin"></span><span>正在嘉立创 EDA 中新建工程并等待默认 Board1 / Schematic1 / PCB1 生成…</span></div>
            <div id="newProjError" class="notice danger ${np.error ? '' : 'hidden'}">${icon('alert')}<span>${esc(np.error || '')}</span></div>
          </div>
        </div>
        <div class="modal-foot">
          <div class="modal-foot-note">${busy ? '请稍候，正在与嘉立创 EDA 通信…' : '创建后本地目录与嘉立创工程同名，板图与原理图自动切到新工程。'}</div>
          <div class="modal-foot-actions">
            <button class="btn ghost" id="btnNewProjCancel" type="button" ${busy ? 'disabled' : ''}>取消</button>
            <button class="btn primary" id="btnNewProjCreate" type="button" ${busy ? 'disabled' : ''}>${busy ? '<span class="mini-spin"></span>正在创建…' : icon('plus') + '创建工程'}</button>
          </div>
        </div>
      </div>
    </div>`;
    const bc = root.querySelector('.modal-backdrop');
    bc?.addEventListener('mousedown', (e) => { if (e.target === bc && !busy) closeModal(); });
    root.querySelectorAll('[data-close-modal]').forEach((b) => b.addEventListener('click', () => { if (!busy) closeModal(); }));
    const nameEl = $('#newProjName'), parentEl = $('#newProjParent'), preview = $('#newProjPathPreview');
    const syncPreview = () => {
      if (!np) return;
      np.name = String(nameEl?.value || '');
      np.parent = String(parentEl?.value || '');
      if (preview) preview.textContent = joinLocalPath(np.parent || defaultDir, np.name.trim() || '工程名');
    };
    nameEl?.addEventListener('input', syncPreview);
    parentEl?.addEventListener('input', syncPreview);
    const onKey = (e) => {
      if (e.key === 'Enter' && !busy) { e.preventDefault(); submitNewProject(); }
    };
    nameEl?.addEventListener('keydown', onKey);
    parentEl?.addEventListener('keydown', onKey);
    $('#btnNewProjCancel')?.addEventListener('click', () => { if (!busy) closeModal(); });
    $('#btnNewProjCreate')?.addEventListener('click', submitNewProject);
  }

  async function submitNewProject() {
    const np = S.ui.newProj;
    if (!np || np.busy) return;
    const nameEl = $('#newProjName'), parentEl = $('#newProjParent');
    np.name = String(nameEl?.value ?? np.name ?? '').trim();
    np.parent = String(parentEl?.value ?? np.parent ?? '').trim();
    const invalid = (msg) => {
      np.busy = false; np.error = msg;
      renderNewProjectModal();
      setTimeout(() => { const inp = $('#newProjName'); if (inp) { inp.focus(); inp.select?.(); } }, 20);
    };
    if (!np.name) { invalid('请输入工程名称。'); return; }
    if (np.name.length > 50) { invalid('工程名称太长，请控制在 50 个字符以内。'); return; }
    if (/[\\/:*?"<>|]/.test(np.name) || np.name === '.' || np.name === '..' || /[. ]$/.test(np.name)) {
      invalid('工程名称不能包含 \\ / : * ? " < > | 等字符，也不能以点或空格结尾。'); return;
    }
    np.busy = true;
    np.error = '';
    renderNewProjectModal();
    try {
      const res = await apiPost('/api/project/new', { name: np.name, parent_dir: np.parent || '' });
      if (!res || !res.ok) throw new Error(res?.error?.message || '新建工程失败');
      if (res.status) { const { ok, ...rest } = res.status; S.jlc = { ...S.jlc, ...rest }; }
      if (res.docs) {
        S.ui.docs = res.docs;
        S.ui.docsSig = docsSignature(res.docs);
        const firstSheet = (res.docs.sheets || [])[0];
        S.ui.schSheet = firstSheet ? String(firstSheet.uuid || '') : '';
        renderDocSelectors();
      }
      closeModal();
      S.ui.newProj = null;
      if (res.board?.snapshot) {
        const s = res.board.snapshot;
        S.ui.boardDocKey = [s.source || '', s.project_path || '', s.project_uuid || '', s.pcb_uuid || ''].join('|');
        applyBoardPayload(res.board, { fit: true });
      }
      await refreshProjectDocs({ forceSchematic: true });
      if (!res.board?.snapshot) await refreshBoardFromServer({ fit: true });
      const createdName = res.name || np.name;
      const localDir = res.local_dir ? `；本地目录：${res.local_dir}` : '';
      toast(`已新建工程「${createdName}」：嘉立创工程已打开，本地目录已创建${localDir}`, 'success', 6800);
      if (res.sync_error) toast('新工程空白板图同步提示：' + res.sync_error, 'warn', 6200);
    } catch (err) {
      np.busy = false;
      np.error = String(err.message || err);
      renderNewProjectModal();
    }
  }

  // ========================================================================
  // 工程选择弹窗
  // ========================================================================
  async function openProjectPicker() {
    S.ui.modal = { type: 'projects' };
    S.ui.projectMode = 'local';
    S.ui.projects = S.jlc.recent_projects || [];
    S.ui.projectsLoading = true;
    renderProjectsModal();
    try {
      const [st, pr] = await Promise.all([apiGet('/api/jlc/status'), apiGet('/api/jlc/projects')]);
      if (st && st.ok !== false) { const { ok, ...rest } = st; S.jlc = { ...S.jlc, ...rest }; }
      if (pr && Array.isArray(pr.projects)) S.ui.projects = pr.projects;
    } catch (e) { /* 使用已有列表 */ }
    S.ui.projectsLoading = false;
    if (S.ui.modal?.type === 'projects') renderProjectsModal();
    updateTopbar();
  }

  async function pickProjectFile() {
    if (S.ui.projectPicking || S.ui.projectOpening) return;
    S.ui.projectPicking = true;
    if (S.ui.modal?.type === 'projects') renderProjectsModal();
    try {
      const list = S.ui.projects || [];
      const seed = list.find((p) => p && p.path && !p.is_bundled) || list.find((p) => p && p.path);
      const res = await apiPost('/api/jlc/pick-project', { initial: (seed && seed.path) || '' });
      S.ui.projectPicking = false;
      if (!res || res.ok === false) throw new Error(res?.error?.message || '打开文件选择框失败');
      const chosen = String(res.path || '').trim();
      if (!chosen) {
        if (S.ui.modal?.type === 'projects') renderProjectsModal();
        return;
      }
      if ((S.ui.projectMode || 'local') === 'eda') await openProjectFromPath(chosen);
      else await openLocalFromPath(chosen);
    } catch (err) {
      S.ui.projectPicking = false;
      if (S.ui.modal?.type === 'projects') renderProjectsModal();
      toast('选择工程文件失败：' + (err.message || String(err)), 'error', 5400);
    }
  }

  function renderProjectsModal() {
    const root = $('#modalRoot');
    if (!root || S.ui.modal?.type !== 'projects') return;
    const list = S.ui.projects || [];
    const picking = !!S.ui.projectPicking;
    const busy = !!S.ui.projectOpening || !!S.ui.syncing || picking;
    const mode = S.ui.projectMode === 'eda' ? 'eda' : 'local';
    const localMode = mode === 'local';
    const rows = list.length ? list.map((p, i) => `<div class="project-item">
        <div class="project-item-ico">${icon('file')}</div>
        <div class="project-item-main">
          <div class="project-item-name">${esc(p.name || '未命名工程')}${p.is_bundled ? '<span class="badge teal">内置示例</span>' : ''}</div>
          <div class="project-item-path">${esc(p.path || '')}</div>
        </div>
        <button class="btn ${localMode ? 'primary' : 'ghost'} sm" type="button" data-picker-idx="${i}" ${busy ? 'disabled' : ''}>${icon(localMode ? 'eye' : 'folder')}${localMode ? '离线查看' : '打开'}</button>
      </div>`).join('') : `<div class="project-empty">${S.ui.projectsLoading ? '正在扫描本地工程…' : (localMode ? '没有扫描到可离线查看的工程。点击下方「选择工程文件…」从电脑里选择 .eprj3 / .eprj2 文件。' : '没有找到可打开的工程。点击下方「选择工程文件…」从电脑里选择 .eprj3 文件，或先启动嘉立创 EDA 并保存一个工程。')}</div>`;
    root.innerHTML = `<div class="modal-backdrop">
      <div class="modal sm" role="dialog" aria-modal="true" aria-label="打开工程">
        <div class="modal-head">
          <div><h2 class="modal-title">${icon('folder')}打开工程</h2><div class="modal-sub">${localMode ? '离线直接读取本地 .eprj3 / .eprj2 工程，不启动、不连接嘉立创 EDA；载入后进入 PCB / 原理图工作区（只读）。' : '从电脑选择一个本地工程文件，或直接点下方已扫描的工程；工作台会启动或复用嘉立创 EDA 会话，并载入板图与 DRC。'}</div></div>
          <button type="button" class="icon-btn" data-close-modal title="关闭" ${busy ? 'disabled' : ''}>${icon('x')}</button>
        </div>
        <div class="modal-body">
          <div class="segmented" style="margin-bottom:12px" role="group" aria-label="打开方式">
            <button type="button" class="${localMode ? 'active' : ''}" data-project-mode="local" ${busy ? 'disabled' : ''}>${icon('eye')}离线查看板图</button>
            <button type="button" class="${!localMode ? 'active' : ''}" data-project-mode="eda" ${busy ? 'disabled' : ''}>${icon('play')}用嘉立创 EDA 打开</button>
          </div>
          <div class="project-list">${rows}</div>
          <div class="project-manual">
            <button class="btn primary" id="btnPickProject" type="button" ${busy ? 'disabled' : ''}>${icon('folder')}${busy ? (picking ? '正在选择…' : (localMode ? '正在离线读取…' : '正在打开…')) : (localMode ? '选择工程文件并离线查看…' : '选择工程文件…')}</button>
            <span class="project-pick-hint">${localMode ? '从电脑选择 <span class="mono">.eprj3</span> / <span class="mono">.eprj2</span> 工程文件，直接离线解析' : '从电脑选择 <span class="mono">.eprj3</span> 工程文件，不用手输路径'}</span>
          </div>
          <div class="project-hint">${localMode
            ? '离线查看为只读，不启动、不连接嘉立创 EDA，支持 <span class="mono">.eprj3</span> 与 <span class="mono">.eprj2</span>（新旧版本格式均可）；可查看器件、焊盘、网络、走线、过孔、铺铜与本地规则预检。需要实时 DRC 或让 AI 改板时，请切换到「用嘉立创 EDA 打开」并连接。<br>内置示例工程：<span class="mono">samples\\official-example\\eprj3-example.eprj3</span>'
            : '用嘉立创 EDA 打开支持：<span class="mono">.eprj3</span>、<span class="mono">.eprj2</span>、<span class="mono">.epro2</span>、<span class="mono">.eprj</span>；会启动或复用嘉立创 EDA 会话并同步实时板图与 DRC。若工程是备份压缩包，请先在嘉立创 EDA 中打开 / 另存为工程文件。<br>内置示例工程：<span class="mono">samples\\official-example\\eprj3-example.eprj3</span>'}</div>
        </div>
      </div>
    </div>`;
    const bc = root.querySelector('.modal-backdrop');
    bc?.addEventListener('mousedown', (e) => { if (e.target === bc && !busy) closeModal(); });
    root.querySelectorAll('[data-close-modal]').forEach((b) => b.addEventListener('click', () => { if (!busy) closeModal(); }));
    root.querySelectorAll('[data-project-mode]').forEach((b) => b.addEventListener('click', () => {
      if (busy) return;
      S.ui.projectMode = b.dataset.projectMode === 'eda' ? 'eda' : 'local';
      renderProjectsModal();
    }));
    root.querySelectorAll('[data-picker-idx]').forEach((b) => b.addEventListener('click', () => {
      const p = (S.ui.projects || [])[Number(b.dataset.pickerIdx)];
      if (!p || !p.path) return;
      if (localMode) openLocalFromPath(p.path);
      else openProjectFromPath(p.path);
    }));
    $('#btnPickProject')?.addEventListener('click', pickProjectFile);
  }

  // ========================================================================
  // 库存 · 内嵌「硬件物料核对清单 + 库存台账」
  // ========================================================================
  const INV_FIELD_KEYS = ['name', 'value', 'mfr', 'spec', 'footprint', 'qty'];
  const INV_STATUS_META = {
    ok: { cls: 'green', text: '已验证' },
    mismatch: { cls: 'amber', text: '型号不符' },
    local: { cls: 'blue', text: '本地命名' },
    notfound: { cls: 'red', text: '未找到' },
  };

  function invData() { return S.inventory || null; }
  function invChecklist() {
    const d = invData();
    return (d && d.checklist) ? d.checklist : { loaded: false, items: [], total: 0, checked: 0, unchecked: 0, percent: 0, named: 0, source_name: '', source_sheet: '', usage: {}, usage_pending: false };
  }
  function invLedger() {
    const d = invData();
    return (d && d.ledger) ? d.ledger : { items: [], history: [], updated: '', stats: { total_items: 0, stock_sum_text: '0', short_count: 0, zero_count: 0 } };
  }
  function invColLetter(n) {
    let s = '';
    let x = Number(n);
    while (x > 0) { const r = (x - 1) % 26; s = String.fromCharCode(65 + r) + s; x = Math.floor((x - 1) / 26); }
    return s;
  }
  function invNoticeClass(tone) {
    return ({ ok: 'ok', success: 'ok', warn: 'warn', danger: 'error', error: 'danger', info: 'info' })[tone] || '';
  }
  function updateInvBadge() {
    const el = $('#railInvBadge');
    if (!el) return;
    const c = invChecklist();
    const l = invLedger();
    let n = 0, tip = '';
    if (c.loaded && c.unchecked > 0) { n = c.unchecked; tip = `核对清单还有 ${n} 项未核对 · 点击打开库存`; }
    else if (l.stats && l.stats.short_count > 0) { n = l.stats.short_count; tip = `库存台账有 ${n} 项欠料 · 点击打开库存`; }
    el.textContent = n > 99 ? '99+' : String(n);
    el.classList.toggle('zero', n === 0);
    el.title = tip || `库存台账共 ${l.stats?.total_items ?? 0} 种物料`;
  }
  async function invFetchState() {
    if (S.ui.invFetching) return;
    S.ui.invFetching = true;
    try {
      const res = await apiGet('/api/inventory');
      if (res && res.inventory) {
        S.inventory = res.inventory;
        updateInvBadge();
        if (S.view === 'inventory' && !S.ui.modal) renderInventory();
      }
    } catch (e) { /* 页面保留加载态 */ }
    S.ui.invFetching = false;
  }

  // ---------- 库存页渲染 ----------
  function renderInventory() {
    const root = $('#inventoryContent');
    if (!root) return;
    if (!S.inventory) {
      root.innerHTML = `<div class="page-inner inv-page"><div class="empty-panel" style="margin-top:60px">${icon('inventory', 'ic inv-big-ico')}<strong>正在读取库存与核对清单…</strong><span>数据来自本机 data/inventory 目录</span></div></div>`;
      invFetchState();
      return;
    }
    const sc = $('#view-inventory .view-scroll');
    const keepTop = sc ? sc.scrollTop : 0;
    const inv = S.inventory;
    const c = inv.checklist || invChecklist();
    const l = inv.ledger || invLedger();
    const tab = S.ui.invTab === 'ledger' ? 'ledger' : 'checklist';
    const st = l.stats || { total_items: 0, stock_sum_text: '0', short_count: 0, zero_count: 0 };
    const hist = Array.isArray(l.history) ? l.history : [];
    const lastHist = hist.length ? hist[hist.length - 1] : null;
    const usageLine = invUsageLine(c);
    const tabsHtml = `
      <div class="inv-tabs-row">
        <div class="segmented inv-tabs">
          <button type="button" data-inv-tab="checklist" class="${tab === 'checklist' ? 'active' : ''}">${icon('clipboard')}核对清单${c.loaded ? `<span class="inv-tab-count">${c.unchecked > 0 ? `${c.unchecked} 待核对` : `${c.total} 项`}</span>` : ''}</button>
          <button type="button" data-inv-tab="ledger" class="${tab === 'ledger' ? 'active' : ''}">${icon('inventory')}库存台账<span class="inv-tab-count">${st.total_items}</span></button>
        </div>
        <div class="inv-tabs-note">${tab === 'checklist' ? '打勾核对 → 登记本次用料 → 自动扣库存；缺料按起订量入库' : '名称列显示器件类型（按原名称 / 数值 / 封装识别）；负库存表示欠料'}</div>
      </div>`;
    const noticeHtml = S.ui.invNotice ? `<div class="notice ${invNoticeClass(S.ui.invNotice.tone)} inv-page-notice">${icon(S.ui.invNotice.tone === 'warn' || S.ui.invNotice.tone === 'error' ? 'alert' : (S.ui.invNotice.tone === 'ok' || S.ui.invNotice.tone === 'success' ? 'check' : 'info'))}<span>${esc(S.ui.invNotice.text || '')}</span><button type="button" class="icon-btn inv-notice-x" data-action="inv-notice-close" title="收起提示">${icon('x')}</button></div>` : '';
    root.innerHTML = `
      <div class="page-inner inv-page">
        <div class="page-head">
          <div>
            <div class="eyebrow">INVENTORY &amp; CHECKLIST</div>
            <h1 class="page-title">库存与物料核对</h1>
            <p class="page-sub">原「硬件物料核对清单」已内置到工作台：导入 BOM → 逐项打勾核对 → 登记本次用料 / 扣库存 → 库存台账与采购入库。数据保存在本机 <span class="mono">data/inventory/</span>。</p>
          </div>
          <div class="page-actions">
            <button class="btn primary" type="button" data-action="inv-import">${icon('file')}导入物料表</button>
            <button class="btn ghost" type="button" data-action="inv-export-checklist" data-fmt="xlsx" ${!c.loaded ? 'disabled' : ''} title="${c.loaded ? '导出带勾选状态的 Excel 核对结果' : '导入物料表后可导出'}">${icon('download')}导出核对清单</button>
            <button class="btn ghost" type="button" data-action="inv-export-ledger" ${st.total_items ? '' : 'disabled'} title="${st.total_items ? '导出库存台账 Excel（含变动流水）' : '台账为空'}">${icon('download')}导出库存表</button>
          </div>
        </div>
        <div class="inv-stats"${tab === 'ledger' ? ' style="display:none"' : ''}>
          <div class="stat-card">
            <div class="stat-ico copper">${icon('clipboard')}</div>
            <div class="stat-main"><div class="stat-value">${c.loaded ? `${c.checked} / ${c.total}` : '—'}${c.loaded ? '<small>项</small>' : ''}</div><div class="stat-label">核对进度</div><div class="stat-sub">${c.loaded ? `完成 ${c.percent}% · 未核对 ${c.unchecked} 项` : '尚未导入物料表'}</div></div>
          </div>
          <div class="stat-card">
            <div class="stat-ico blue">${icon('inventory')}</div>
            <div class="stat-main"><div class="stat-value">${st.total_items}<small>种</small></div><div class="stat-label">库存物料</div><div class="stat-sub">库存合计 ${esc(String(st.stock_sum_text ?? 0))} 个 · 更新于 ${esc(l.updated || '—')}</div></div>
          </div>
          <div class="stat-card">
            <div class="stat-ico ${st.short_count > 0 ? 'red' : 'green'}">${icon('alert')}</div>
            <div class="stat-main"><div class="stat-value">${st.short_count}<small>项</small></div><div class="stat-label">欠料物料</div><div class="stat-sub">零库存 ${st.zero_count} 项 · 负库存即欠料</div></div>
          </div>
          <div class="stat-card">
            <div class="stat-ico teal">${icon('clock')}</div>
            <div class="stat-main"><div class="stat-value" style="font-size:16px">${lastHist ? esc(String(lastHist.type || '变动')) : '—'}</div><div class="stat-label">最近变动</div><div class="stat-sub">${lastHist ? `${esc(String(lastHist.time || ''))} · 共 ${hist.length} 条记录` : '还没有库存流水'}</div></div>
          </div>
        </div>
        ${noticeHtml}
        ${tabsHtml}
        <div id="invTabBody">${tab === 'checklist' ? invChecklistPanelHtml() : invLedgerPanelHtml()}</div>
      </div>`;
    if (sc) sc.scrollTop = keepTop;
  }

  function invUsageLine(c) {
    const u = c.usage || {};
    if (u.registered && !u.skipped) return `已登记本次用料：核对并扣库存 × ${u.sets} 套（${u.time || ''}）`;
    if (u.registered && u.skipped) return '本次未扣库存（仅核对 / 未登记用料）';
    if (c.usage_pending) return '尚未登记用料：打第一个勾或点「核对库存」时会询问做几套、扣库存';
    return '尚未登记本次用料';
  }

  function invChecklistPanelHtml() {
    const c = invChecklist();
    if (!c.loaded) {
      return `<div class="card inv-panel inv-drop-card" id="invDropZone">
        <div class="inv-empty-state">
          <div class="inv-empty-ico">${icon('inventory')}</div>
          <strong>还没有核对清单</strong>
          <span>导入嘉立创导出的 BOM 或自己的物料表（.xlsx / .xlsm / .csv），工作台会自动识别表头与列，生成可逐项打勾的核对清单。<br>也可以直接把文件拖到这个页面。</span>
          <div class="inv-empty-actions">
            <button class="btn primary" type="button" data-action="inv-import">${icon('file')}导入物料表</button>
            <button class="btn ghost" type="button" data-action="inv-import-sample" ${(invData()?.sample?.available === false) ? 'disabled' : ''}>${icon('play')}载入示例 BOM</button>
          </div>
          <small>当前库存台账已有 ${invLedger().stats?.total_items ?? 0} 种物料；导入清单后打第一个勾时会问这份 BOM 做几套、要不要扣库存。</small>
        </div>
      </div>`;
    }
    const u = c.usage || {};
    const usageBadge = (u.registered && !u.skipped)
      ? `<span class="badge green">已登记用料 × ${esc(String(u.sets))} 套</span>`
      : ((u.registered && u.skipped) ? '<span class="badge gray">本次未扣库存</span>' : '');
    return `<div class="card inv-panel">
      <div class="inv-source-row">
        <div class="inv-source-main">
          <span class="inv-source-ico">${icon('file')}</span>
          <div class="inv-source-text">
            <div class="inv-source-name" title="${esc(c.source_path || '')}">${esc(c.source_name || '当前清单')}<span class="badge gray">${esc(c.source_sheet || '')}</span></div>
            <div class="inv-source-sub">共 ${c.total} 项 · ${esc(invUsageLine(c))}</div>
          </div>
        </div>
        <div class="inv-source-tags">
          ${c.named ? `<span class="badge blue">立创命名 ${c.named} 项</span>` : ''}
          ${usageBadge}
          <button class="card-link" type="button" data-action="inv-export-checklist" data-fmt="csv" title="导出 CSV 核对结果">${icon('download')}导出 CSV</button>
        </div>
      </div>
      <div class="inv-progress-block">
        <div class="inv-progress-top"><span>核对进度</span><span id="invProgressText">${invProgressText()}</span></div>
        <div class="inv-progress-bar"><i id="invProgressFill" style="width:${Number(c.percent) || 0}%"></i></div>
      </div>
      <div class="inv-toolbar">
        <div class="search-box inv-search">${icon('search')}<input id="invSearch" type="search" value="${esc(S.ui.invQuery)}" placeholder="搜索名称、数值、厂家、规格、封装…" spellcheck="false" autocomplete="off"></div>
        <div class="inv-filter-chips" id="invFilterChips">${invFilterChipsHtml()}</div>
        <div class="spacer"></div>
        <div class="inv-toolbar-actions">
          <button class="btn sm inv-btn-stock" type="button" data-action="inv-check-stock" title="拿当前清单和库存台账逐项比对：库存 > 0 的打勾，然后登记本次用料">${icon('clipboard')}核对库存</button>
          <button class="btn ghost sm inv-btn-lcsc" type="button" data-action="inv-lcsc" title="到立创商城核验元器件型号，并用器件类型命名（需授权）">${icon('sparkles')}立创核验</button>
          <button class="btn ghost sm" type="button" data-action="inv-reload" title="重新读取原文件，保留能对应上的勾选">${icon('refresh')}重新读取</button>
          <button class="btn subtle sm" type="button" data-action="inv-clear" title="清空当前清单及其核对进度">${icon('trash')}清空清单</button>
        </div>
      </div>
      <div id="invTableWrap">${invChecklistTableHtml()}</div>
      <div class="bom-note">${icon('info')}<span>点「核对」方框或双击一行即可打勾；打第一个勾时会询问这份 BOM 做几套（可仅核对不扣库存，也可按套数扣库存、缺料按起订量入库）。勾选进度自动保存，重新打开或重新导入会恢复。</span></div>
    </div>`;
  }

  function invProgressText() {
    const c = invChecklist();
    return `已核对 ${c.checked} / ${c.total} 项 · 完成 ${Number(c.percent || 0).toFixed(1)}% · 未核对 ${c.unchecked} 项`;
  }
  function invFilterCounts() {
    const items = invChecklist().items || [];
    const done = items.filter((it) => it.checked).length;
    return { all: items.length, todo: items.length - done, done };
  }
  function invFilterChipsHtml() {
    const n = invFilterCounts();
    const defs = [['all', '全部', n.all], ['todo', '未核对', n.todo], ['done', '已核对', n.done]];
    return defs.map(([k, label, cnt]) => `<button type="button" class="chip-btn ${S.ui.invFilter === k ? 'active' : ''}" data-inv-filter="${k}">${label} <span class="inv-chip-n">${cnt}</span></button>`).join('');
  }
  function invFilteredItems() {
    const c = invChecklist();
    let out = (c.items || []).slice();
    const mode = S.ui.invFilter || 'all';
    const tokens = String(S.ui.invQuery || '').trim().toLowerCase().split(/\s+/).filter(Boolean);
    out = out.filter((it) => {
      if (mode === 'todo' && it.checked) return false;
      if (mode === 'done' && !it.checked) return false;
      if (tokens.length) {
        const hay = [it.display_name, it.name, it.value, it.mfr, it.spec, it.footprint, it.qty_text, String(it.no)].join(' ').toLowerCase();
        if (!tokens.every((t) => hay.includes(t))) return false;
      }
      return true;
    });
    const sf = S.ui.invSort.field;
    if (sf) {
      const collator = new Intl.Collator('zh-CN', { numeric: true, sensitivity: 'base' });
      out.sort((a, b) => {
        let av, bv;
        if (sf === 'name') { av = a.display_name; bv = b.display_name; }
        else if (sf === 'qty') { av = Number(a.qty) || 0; bv = Number(b.qty) || 0; }
        else { av = a[sf] || ''; bv = b[sf] || ''; }
        let cmp = (sf === 'qty') ? (av - bv) : collator.compare(String(av), String(bv));
        if (cmp === 0) cmp = a.no - b.no;
        return S.ui.invSort.asc ? cmp : -cmp;
      });
    } else {
      out.sort((a, b) => a.no - b.no);
    }
    return out;
  }
  function invSortArrow(field) {
    const active = (S.ui.invSort.field || '') === field;
    if (!active) return '<span class="inv-sort-arrow">↕</span>';
    return `<span class="inv-sort-arrow active">${S.ui.invSort.asc ? '▲' : '▼'}</span>`;
  }
  function invChecklistTableHtml() {
    const rows = invFilteredItems();
    if (!rows.length) {
      const c = invChecklist();
      const filtered = (c.items || []).length > 0;
      if (filtered) return `<div class="empty-panel inv-empty"><svg class="ic"><use href="#i-search"/></svg><strong>没有匹配的物料</strong><span>换个关键词，或切换筛选条件（当前：${S.ui.invFilter === 'todo' ? '未核对' : S.ui.invFilter === 'done' ? '已核对' : '全部'}）。</span></div>`;
      return `<div class="empty-panel inv-empty"><svg class="ic"><use href="#i-bom"/></svg><strong>清单里还没有物料</strong><span>重新导入一份包含数据行的物料表。</span></div>`;
    }
    const head = `<thead><tr>
      <th class="sortable inv-col-no ${!S.ui.invSort.field ? 'active' : ''}" data-inv-sort="">序号${invSortArrow('')}</th>
      <th class="inv-col-check">核对</th>
      <th class="sortable ${S.ui.invSort.field === 'name' ? 'active' : ''}" data-inv-sort="name">名称（器件类型）${invSortArrow('name')}</th>
      <th class="sortable ${S.ui.invSort.field === 'value' ? 'active' : ''}" data-inv-sort="value">数值${invSortArrow('value')}</th>
      <th class="sortable ${S.ui.invSort.field === 'mfr' ? 'active' : ''}" data-inv-sort="mfr">厂家${invSortArrow('mfr')}</th>
      <th class="sortable ${S.ui.invSort.field === 'spec' ? 'active' : ''}" data-inv-sort="spec">规格型号${invSortArrow('spec')}</th>
      <th class="sortable ${S.ui.invSort.field === 'footprint' ? 'active' : ''}" data-inv-sort="footprint">封装${invSortArrow('footprint')}</th>
      <th class="sortable ${S.ui.invSort.field === 'qty' ? 'active' : ''}" data-inv-sort="qty">数量${invSortArrow('qty')}</th>
      <th class="inv-col-op">复制</th>
    </tr></thead>`;
    const body = rows.map((it) => {
      const subParts = [];
      if (it.kind && it.kind !== it.name) subParts.push(`原：${esc(it.name)}`);
      if (it.lcsc) subParts.push(`<span class="mono inv-lcsc-code">${esc(it.lcsc)}</span>`);
      return `<tr class="${it.checked ? 'inv-row-done' : ''}" data-inv-row="${it.no}">
        <td class="inv-col-no mono">${it.no}</td>
        <td class="inv-col-check"><button type="button" class="inv-check ${it.checked ? 'on' : ''}" data-action="inv-toggle" data-no="${it.no}" title="${it.checked ? '取消核对' : '标记已核对'}" aria-label="${it.checked ? '取消核对' : '标记已核对'}">${it.checked ? icon('check') : ''}</button></td>
        <td><div class="inv-name-main">${esc(it.display_name || '')}</div>${subParts.length ? `<div class="inv-name-sub">${subParts.join(' · ')}</div>` : ''}</td>
        <td class="inv-cell-val">${esc(it.value || '')}</td>
        <td>${esc(it.mfr || '')}</td>
        <td class="inv-cell-spec" title="${esc(it.spec || '')}">${esc(it.spec || '')}</td>
        <td>${esc(it.footprint || '')}</td>
        <td class="mono">${esc(it.qty_text || String(it.qty ?? ''))}</td>
        <td class="inv-col-op"><button type="button" class="icon-btn inv-row-btn" data-action="inv-copy-row" data-no="${it.no}" title="复制这一行">${icon('copy')}</button></td>
      </tr>`;
    }).join('');
    return `<div class="table-wrap inv-table-wrap"><table class="data-table inv-table">${head}<tbody>${body}</tbody></table></div>`;
  }
  function renderInvChecklistTable() {
    const wrap = $('#invTableWrap');
    if (wrap) wrap.innerHTML = invChecklistTableHtml();
    const chips = $('#invFilterChips');
    if (chips) chips.innerHTML = invFilterChipsHtml();
    const pt = $('#invProgressText');
    if (pt) pt.textContent = invProgressText();
    const pf = $('#invProgressFill');
    if (pf) pf.style.width = `${Number(invChecklist().percent) || 0}%`;
  }

  // ---------- 库存台账 ----------
  function invLedgerSorted() {
    const items = (invLedger().items || []).map((it, idx) => ({ ...it, _idx: idx }));
    const tokens = String(S.ui.invLedgerQuery || '').trim().toLowerCase().split(/\s+/).filter(Boolean);
    let out = items;
    if (tokens.length) {
      out = out.filter((it) => {
        const hay = [it.kind, it.display_name, it.name, it.value, it.mfr, it.spec, it.footprint, String(it.stock), it.stock_text].join(' ').toLowerCase();
        return tokens.every((t) => hay.includes(t));
      });
    }
    const collator = new Intl.Collator('zh-CN', { numeric: true, sensitivity: 'base' });
    out.sort((a, b) => {
      const sa = Number(a.stock), sb = Number(b.stock);
      const ra = sa < 0 ? 0 : (sa === 0 ? 1 : 2);
      const rb = sb < 0 ? 0 : (sb === 0 ? 1 : 2);
      if (ra !== rb) return ra - rb;
      if (ra < 2 && sa !== sb) return sa - sb;
      const ka = a.kind || a.display_name || a.name || '';
      const kb = b.kind || b.display_name || b.name || '';
      return collator.compare([ka, a.value, a.spec, a.footprint].join(' '), [kb, b.value, b.spec, b.footprint].join(' '));
    });
    return out;
  }
  function invLedgerPanelHtml() {
    const l = invLedger();
    const st = l.stats || { total_items: 0, stock_sum_text: '0', short_count: 0, zero_count: 0 };
    const busy = !!S.ui.invBusy.ledgerExport;
    return `<div class="card inv-panel">
      <div class="inv-ledger-top">
        <div class="table-wrap inv-ledger-pills">
          <span class="bom-pill">${icon('refresh')}最近更新 <b style="font-weight:600;font-size:12px">${esc(l.updated || '—')}</b></span>
        </div>
        <div class="inv-toolbar-actions inv-ledger-actions">
          <button class="btn sm inv-btn-stock" type="button" data-action="inv-purchase" title="按当前 BOM 的建议采购量入库（缺料按起订量 / 递增量）">${icon('plus')}按当前 BOM 采购入库…</button>
          <button class="btn ghost sm" type="button" data-action="inv-ledger-history" ${(l.history || []).length ? '' : 'disabled'}>${icon('clock')}变动记录${(l.history || []).length ? ` (${l.history.length})` : ''}</button>
          <button class="btn ghost sm" type="button" data-action="inv-export-ledger" ${st.total_items ? '' : 'disabled'}>${icon('download')}导出库存表</button>
          <button class="btn danger sm" type="button" data-action="inv-ledger-clear" ${st.total_items ? '' : 'disabled'}>${icon('trash')}清空台账</button>
        </div>
      </div>
      <div class="inv-toolbar">
        <div class="search-box inv-search">${icon('search')}<input id="invLedgerSearch" type="search" value="${esc(S.ui.invLedgerQuery)}" placeholder="搜索台账：器件类型、型号、厂家、封装…" spellcheck="false" autocomplete="off"></div>
        <div class="spacer"></div>
        <span class="inv-ledger-hint">${icon('info')}库存为负 = 欠料；双击一行可盘点修正库存</span>
      </div>
      <div id="invLedgerTableWrap">${invLedgerTableHtml()}</div>
      <div class="bom-note">${icon('info')}<span>台账匹配键 = 原名称 + 数值 + 厂家 + 规格型号 + 封装（完全一致才算同一物料）；名称列显示器件类型。起订规则仍可在编辑弹窗里手动改，用于后续采购估算。</span></div>
    </div>`;
  }
  function invLedgerTableHtml() {
    const rows = invLedgerSorted();
    const total = (invLedger().items || []).length;
    if (!total) {
      return `<div class="empty-panel inv-empty"><svg class="ic"><use href="#i-inventory"/></svg><strong>库存台账还是空的</strong><span>导入物料表后，在核对清单打第一个勾并选择「核对并扣库存」，或按当前 BOM 采购入库，台账就会自动建立。</span></div>`;
    }
    if (!rows.length) {
      return `<div class="empty-panel inv-empty"><svg class="ic"><use href="#i-search"/></svg><strong>没有匹配的台账物料</strong><span>换个关键词试试。</span></div>`;
    }
    const body = rows.map((it, i) => {
      const stock = Number(it.stock) || 0;
      const rowCls = stock < 0 ? 'inv-row-short' : (stock === 0 ? 'inv-row-zero' : '');
      const stockCls = stock < 0 ? 'neg' : (stock === 0 ? 'zero' : 'ok');
      const badge = stock < 0 ? `<span class="badge red">欠料 ${fmtNum(-stock, 4)}</span>` : (stock === 0 ? '<span class="badge amber">零库存</span>' : '<span class="badge green">充足</span>');
      const kind = it.kind || it.display_name || it.name || '';
      return `<tr class="${rowCls}" data-inv-ledger-row="${it._idx}">
        <td class="mono inv-col-no">${i + 1}</td>
        <td><div class="inv-name-main" title="原名称：${esc(it.name || '')}">${esc(kind)}</div></td>
        <td class="inv-cell-spec" title="${esc(it.spec || '')}">${esc(it.spec || '')}</td>
        <td>${esc(it.footprint || '')}</td>
        <td>${esc(it.mfr || '')}</td>
        <td><div class="inv-stock-cell"><span class="inv-stock ${stockCls}">${fmtNum(stock, 4)}</span>${badge}</div></td>
        <td class="inv-last-cell">${it.last ? esc(it.last) : '—'}</td>
        <td class="inv-col-op"><div class="inv-op-btns">
          <button type="button" class="icon-btn inv-row-btn" data-action="inv-ledger-edit" data-idx="${it._idx}" title="调整库存 / 采购规则">${icon('edit')}</button>
          <button type="button" class="icon-btn inv-row-btn danger" data-action="inv-ledger-delete" data-idx="${it._idx}" title="从台账删除">${icon('trash')}</button>
        </div></td>
      </tr>`;
    }).join('');
    return `<div class="table-wrap inv-table-wrap"><table class="data-table inv-table inv-ledger-table">
      <thead><tr><th class="inv-col-no">序号</th><th>名称（器件类型）</th><th>规格型号</th><th>封装</th><th>厂家</th><th>库存状态</th><th>最近更新</th><th class="inv-col-op">操作</th></tr></thead>
      <tbody>${body}</tbody></table></div>`;
  }
  function renderInvLedgerTable() {
    const wrap = $('#invLedgerTableWrap');
    if (wrap) wrap.innerHTML = invLedgerTableHtml();
  }

  // ---------- 通用弹窗 ----------
  function invModalShell({ cls = '', title, iconName = 'inventory', sub = '', body = '', foot = '', footNote = '', dismissible = true }) {
    return `<div class="modal-backdrop inv-backdrop" data-inv-backdrop>
      <div class="modal inv-modal ${cls}" role="dialog" aria-modal="true" aria-label="${esc(title)}">
        <div class="modal-head">
          <div class="inv-modal-head-main"><h2 class="modal-title">${icon(iconName)}${esc(title)}</h2>${sub ? `<div class="modal-sub">${sub}</div>` : ''}</div>
          ${dismissible ? `<button type="button" class="icon-btn" data-inv-dismiss title="关闭">${icon('x')}</button>` : ''}
        </div>
        <div class="modal-body">${body}</div>
        ${foot ? `<div class="modal-foot"><div class="modal-foot-note">${footNote || ''}</div><div class="modal-foot-actions">${foot}</div></div>` : ''}
      </div>
    </div>`;
  }
  function invCloseModalHard() {
    clearTimeout(S.ui.invPlanTimer);
    S.ui.invPlanTimer = null;
    if (S.ui.invLcsc && S.ui.invLcsc.pollTimer) clearTimeout(S.ui.invLcsc.pollTimer);
    S.ui.invImport = null;
    S.ui.invUsage = null;
    S.ui.invPurchase = null;
    S.ui.invEdit = null;
    S.ui.invHistory = null;
    S.ui.invLcsc = null;
    S.ui.invConfirm = null;
    S.ui.invPlanTimer = null;
    closeModal();
  }
  function invCloseModal() {
    const type = S.ui.modal?.type;
    if (type === 'inv-usage') { invUsageDecide('skip'); return; }
    if (type === 'inv-import') { if (S.ui.invImport?.busy) return; invCloseModalHard(); return; }
    if (type === 'inv-purchase') { if (S.ui.invPurchase?.busy) return; invCloseModalHard(); return; }
    if (type === 'inv-edit') { if (S.ui.invEdit?.busy) return; invCloseModalHard(); return; }
    if (type === 'inv-confirm') { if (S.ui.invConfirm?.busy) return; invCloseModalHard(); return; }
    if (type === 'inv-history') { invCloseModalHard(); return; }
    if (type === 'inv-lcsc') {
      const st = S.ui.invLcsc;
      if (st && !st.done) { toast('立创核验进行中，请稍候…（首次会打开浏览器授权）', 'info', 3200); return; }
      invCloseModalHard();
      return;
    }
    invCloseModalHard();
  }

  // ---------- 导入物料表 ----------
  function invNewImportState() {
    return { step: 'pick', busy: false, error: '', upload_id: '', filename: '', sheets: [], sheet: '', header_row: 0, header_line: 1, nrows: 0, ncols: 0, mapping: {}, supplier_col: null, supplier_letter: '', fields: [], choices: [], preview_rows: [], tip: null };
  }
  function invOpenImport() {
    S.ui.modal = { type: 'inv-import' };
    S.ui.invImport = invNewImportState();
    renderInvImportModal();
  }
  function invImportLocalTip(st) {
    const m = st.mapping || {};
    if (m.name === null || m.name === undefined) return { tone: 'err', text: '未识别到：名称（器件类型）（可在下方手动指定）' };
    if (m.qty === null || m.qty === undefined) return { tone: 'warn', text: '未识别到数量列，扣库存时每项按 1 个算（可手动指定）' };
    let text = '识别正常';
    if (st.supplier_col !== null && st.supplier_col !== undefined) text += ` · 已识别立创编号列（${st.supplier_letter || '?'}）`;
    return { tone: 'ok', text };
  }
  function invImportTipHtml(st) {
    const tip = invImportLocalTip(st);
    const ic = tip.tone === 'ok' ? 'check' : 'alert';
    return `<div class="inv-import-tip ${tip.tone}">${icon(ic)}<span>${esc(tip.text)}</span></div>`;
  }
  function renderInvImportModal() {
    const root = $('#modalRoot');
    const st = S.ui.invImport;
    if (!root || S.ui.modal?.type !== 'inv-import' || !st) return;
    const canUseSample = invData()?.sample?.available !== false;
    let body = '', foot = '', footNote = '', sub = '支持 .xlsx / .xlsm / .csv：自动识别表头行和列，确认无误后生成核对清单。', title = '导入物料表';
    if (st.step === 'pick') {
      body = `<div class="inv-drop ${st.busy ? 'is-busy' : ''}" id="invDropArea">
          <div class="inv-drop-ico">${st.busy ? '<span class="mini-spin"></span>' : icon('file')}</div>
          <strong>${st.busy ? '正在读取物料表…' : '点击选择，或把物料表拖到这里'}</strong>
          <span>嘉立创导出的 BOM、手写物料表都可以。支持 .xlsx / .xlsm / .csv，单个文件不超过 32 MB。</span>
          <div class="inv-drop-actions">
            <label class="btn primary ${st.busy ? 'disabled' : ''}" for="invFileInput">${icon('folder')}选择物料表</label>
            <input id="invFileInput" type="file" accept=".xlsx,.xlsm,.csv" class="hidden" ${st.busy ? 'disabled' : ''}>
            <button class="btn ghost" type="button" data-action="inv-import-sample" ${(st.busy || !canUseSample) ? 'disabled' : ''}>${icon('play')}载入示例 BOM</button>
          </div>
          <small>提示：旧版 .xls 请先在 Excel / WPS 里另存为 .xlsx。文件会保存一份副本到本工具库存目录，原工具目录不受影响。</small>
        </div>
        ${st.error ? `<div class="notice danger" style="margin-top:12px">${icon('alert')}<span>${esc(st.error)}</span></div>` : ''}`;
      foot = `<button class="btn ghost" type="button" data-inv-dismiss ${st.busy ? 'disabled' : ''}>取消</button>`;
      footNote = st.busy ? '正在读取，请稍候…' : '读取后还可以选择工作表、表头行和列对应';
    } else {
      title = '确认表头与列对应';
      sub = `文件：<b class="inv-import-fname">${esc(st.filename || '')}</b> · 共 ${st.nrows} 行`;
      const tipHtml = invImportTipHtml(st);
      const sheetOpts = (st.sheets || []).map((s) => `<option value="${esc(s)}" ${s === st.sheet ? 'selected' : ''}>${esc(s)}</option>`).join('');
      const fields = st.fields || INV_FIELD_KEYS.map((k) => ({ key: k, label: ({ name: '名称（器件类型）', value: '数值', mfr: '厂家', spec: '规格型号', footprint: '封装', qty: '数量（每套用量）' })[k] }));
      const choices = st.choices || [];
      const mapHtml = fields.map((f) => {
        const cur = (st.mapping || {})[f.key];
        const opts = `<option value="">不使用</option>` + choices.map((ch) => `<option value="${ch.index}" ${Number(cur) === Number(ch.index) && cur !== null && cur !== undefined ? 'selected' : ''}>${esc(ch.label)}</option>`).join('');
        return `<div class="field"><label>${esc(f.label)}</label><select class="input" data-inv-map="${f.key}" ${st.busy ? 'disabled' : ''}>${opts}</select></div>`;
      }).join('');
      const ncols = Math.max(1, Number(st.ncols) || 1);
      const cols = Array.from({ length: ncols }, (_, i) => `<th>${invColLetter(i + 1)}</th>`).join('');
      const prowHtml = (st.preview_rows || []).map((r) => `<tr class="${r.is_header ? 'is-header' : ''}"><td class="rowno">${r.line}</td>${Array.from({ length: ncols }, (_, i) => { const v = (r.cells && r.cells[i]) || ''; return `<td title="${esc(v)}">${esc(v)}</td>`; }).join('')}</tr>`).join('');
      body = `<div class="inv-import-controls">
          <div class="field"><label>工作表 <small>共 ${(st.sheets || []).length} 个</small></label><select class="input" id="invSheetSelect" ${st.busy ? 'disabled' : ''}>${sheetOpts}</select></div>
          <div class="field"><label>表头在第几行 <small>1 – ${st.nrows}，下方黄底行</small></label><input class="input" id="invHeaderRow" type="number" min="1" max="${st.nrows}" value="${Number(st.header_row) + 1}" ${st.busy ? 'disabled' : ''}></div>
          <div id="invImportTip">${tipHtml}</div>
        </div>
        <div class="inv-map-title"><span>列对应</span><small>「名称（器件类型）」必填；数量不指定时每项按 1 个算；立创编号列会自动识别</small></div>
        <div class="inv-map-grid">${mapHtml}</div>
        <div class="inv-preview-title"><span>数据预览</span><small>前 ${(st.preview_rows || []).length} 行 · 列从 A 开始 · 黄底为表头行 · ${st.nrows} 行 × ${ncols} 列</small></div>
        <div class="inv-preview-scroll"><table class="inv-preview-table"><thead><tr><th class="rowno">#</th>${cols}</tr></thead><tbody>${prowHtml}</tbody></table></div>
        ${st.error ? `<div class="notice danger" style="margin-top:12px">${icon('alert')}<span>${esc(st.error)}</span></div>` : ''}`;
      const canApply = !st.busy && (st.mapping && st.mapping.name !== null && st.mapping.name !== undefined);
      foot = `<button class="btn ghost" type="button" data-action="inv-import-change" ${st.busy ? 'disabled' : ''}>换一个文件</button><button class="btn ghost" type="button" data-inv-dismiss ${st.busy ? 'disabled' : ''}>取消</button><button class="btn primary" id="btnInvImportApply" type="button" data-action="inv-import-apply" ${canApply ? '' : 'disabled'}>${st.busy ? '正在处理…' : `${icon('check')}生成清单`}</button>`;
      footNote = st.busy ? '正在读取工作表…' : '生成后会恢复这份 BOM 之前的勾选进度与立创命名';
    }
    root.innerHTML = invModalShell({ cls: 'inv-import-modal', title, iconName: 'file', sub, body, foot, footNote, dismissible: !st.busy });
  }
  async function invFileToBase64(file) {
    return await new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => {
        const s = String(reader.result || '');
        const i = s.indexOf(',');
        resolve(i >= 0 ? s.slice(i + 1) : s);
      };
      reader.onerror = () => reject(new Error('读取本地文件失败'));
      reader.readAsDataURL(file);
    });
  }
  async function invLoadFile(file) {
    if (!file) return;
    if (S.ui.modal?.type !== 'inv-import' || !S.ui.invImport) {
      S.ui.modal = { type: 'inv-import' };
      S.ui.invImport = invNewImportState();
    }
    const st = S.ui.invImport;
    if (st.busy) return;
    const name = file.name || '';
    if (!/\.(xlsx|xlsm|csv)$/i.test(name)) {
      st.error = name.toLowerCase().endsWith('.xls') ? '暂不支持旧版 .xls 文件，请先在 Excel / WPS 里另存为 .xlsx 后再导入。' : '不支持的文件类型，请选择 .xlsx / .xlsm / .csv 文件。';
      renderInvImportModal();
      return;
    }
    st.busy = true; st.error = ''; st.step = 'pick'; renderInvImportModal();
    try {
      const b64 = await invFileToBase64(file);
      const res = await apiPost('/api/inventory/import/preview', { filename: name, data_base64: b64 });
      if (S.ui.modal?.type !== 'inv-import' || !S.ui.invImport) return;
      Object.assign(st, res, { step: 'preview', busy: false, error: '' });
      renderInvImportModal();
    } catch (err) {
      if (!S.ui.invImport) return;
      st.busy = false; st.error = err.message || String(err);
      renderInvImportModal();
    }
  }
  async function invRefreshImportPreview(params) {
    const st = S.ui.invImport;
    if (!st || !st.upload_id || st.busy) return;
    st.busy = true; st.error = '';
    renderInvImportModal();
    try {
      const res = await apiPost('/api/inventory/import/preview', { upload_id: st.upload_id, ...params });
      if (S.ui.modal?.type !== 'inv-import' || !S.ui.invImport) return;
      Object.assign(st, res, { step: 'preview', busy: false, error: '' });
      renderInvImportModal();
    } catch (err) {
      if (!S.ui.invImport) return;
      st.busy = false; st.error = err.message || String(err);
      renderInvImportModal();
    }
  }
  function invUpdateImportMeta() {
    const st = S.ui.invImport;
    if (!st) return;
    const tipEl = $('#invImportTip');
    if (tipEl) tipEl.innerHTML = invImportTipHtml(st);
    const btn = $('#btnInvImportApply');
    if (btn) btn.disabled = !!st.busy || !st.mapping || st.mapping.name === null || st.mapping.name === undefined;
  }
  async function invImportApply() {
    const st = S.ui.invImport;
    if (!st || st.busy) return;
    if (!st.mapping || st.mapping.name === null || st.mapping.name === undefined) { toast('请至少指定「名称（器件类型）」这一列。', 'warn'); return; }
    if (Number(st.header_line) >= Number(st.nrows)) { toast('表头行下面没有数据，请检查表头行是否选对。', 'warn'); return; }
    st.busy = true; st.error = ''; renderInvImportModal();
    try {
      const mapping = {};
      INV_FIELD_KEYS.forEach((f) => { const v = st.mapping[f]; mapping[f] = (v === null || v === undefined || v === '') ? null : Number(v); });
      const res = await apiPost('/api/inventory/import/apply', { upload_id: st.upload_id, sheet: st.sheet, header_row: st.header_row, mapping });
      invCloseModalHard();
      S.ui.invTab = 'checklist'; S.ui.invQuery = ''; S.ui.invFilter = 'all'; S.ui.invSort = { field: '', asc: true };
      S.ui.invNotice = { tone: 'ok', text: res.notice || '已生成清单' };
      S.inventory = res.inventory; updateInvBadge();
      if (S.view === 'inventory') renderInventory();
      toast(S.ui.invNotice.text, 'success', 4600);
    } catch (err) {
      if (!S.ui.invImport) return;
      st.busy = false; st.error = err.message || String(err);
      renderInvImportModal();
    }
  }
  async function invImportSample() {
    if (!S.ui.invImport) {
      S.ui.modal = { type: 'inv-import' };
      S.ui.invImport = invNewImportState();
    }
    const st = S.ui.invImport;
    if (st.busy) return;
    st.busy = true; st.error = ''; renderInvImportModal();
    try {
      const res = await apiPost('/api/inventory/import/sample', {});
      invCloseModalHard();
      S.ui.invTab = 'checklist'; S.ui.invQuery = ''; S.ui.invFilter = 'all'; S.ui.invSort = { field: '', asc: true };
      S.ui.invNotice = { tone: 'ok', text: res.notice || '已载入示例 BOM' };
      S.inventory = res.inventory; updateInvBadge();
      if (S.view === 'inventory') renderInventory();
      toast(S.ui.invNotice.text, 'success', 4200);
    } catch (err) {
      if (!S.ui.invImport) return;
      st.busy = false; st.error = err.message || String(err);
      renderInvImportModal();
    }
  }

  // ---------- 核对打勾 / 核对库存 / 重新读取 ----------
  async function invToggle(no, checked) {
    if (S.ui.invBusy.toggle) return;
    S.ui.invBusy.toggle = true;
    try {
      const res = await apiPost('/api/inventory/toggle', { no: Number(no), checked: typeof checked === 'boolean' ? checked : undefined });
      S.inventory = res.inventory; updateInvBadge();
      if (S.view === 'inventory') renderInventory();
      if (res.prompt_usage) invOpenUsage();
    } catch (err) { toast('操作失败：' + (err.message || String(err)), 'error', 4200); }
    finally { S.ui.invBusy.toggle = false; }
  }
  async function invCopyRow(no) {
    const it = (invChecklist().items || []).find((x) => x.no === Number(no));
    if (!it) return;
    const text = [it.display_name, it.value, it.mfr, it.spec, it.footprint, it.qty_text].filter(Boolean).join('　');
    let ok = false;
    try { if (navigator.clipboard && window.isSecureContext) { await navigator.clipboard.writeText(text); ok = true; } } catch (e) { /* fallback */ }
    if (!ok) {
      try {
        const ta = document.createElement('textarea');
        ta.value = text; ta.style.position = 'fixed'; ta.style.opacity = '0';
        document.body.appendChild(ta); ta.select();
        ok = document.execCommand('copy'); ta.remove();
      } catch (e) { ok = false; }
    }
    toast(ok ? '已复制：' + text.slice(0, 70) : '复制失败，请手动选择文本', ok ? 'success' : 'warn', 2600);
  }
  async function invCheckStock() {
    if (!invChecklist().loaded) { toast('请先导入物料表生成清单，再点「核对库存」。', 'warn'); return; }
    if (S.ui.invBusy.stock) return;
    S.ui.invBusy.stock = true;
    try {
      const res = await apiPost('/api/inventory/check_stock', {});
      S.inventory = res.inventory; updateInvBadge();
      S.ui.invNotice = { tone: 'info', text: res.message || '' };
      if (S.view === 'inventory') renderInventory();
      toast(res.message || '已核对库存', 'info', 4600);
      if (res.prompt_usage) invOpenUsage();
    } catch (err) { toast(err.message || String(err), 'warn', 4800); }
    finally { S.ui.invBusy.stock = false; }
  }
  async function invReloadFile() {
    if (!invChecklist().loaded) return;
    if (S.ui.invBusy.reload) return;
    S.ui.invBusy.reload = true;
    try {
      const res = await apiPost('/api/inventory/reload', {});
      S.inventory = res.inventory; updateInvBadge();
      S.ui.invNotice = { tone: 'ok', text: res.notice || '已重新读取' };
      if (S.view === 'inventory') renderInventory();
      toast(S.ui.invNotice.text, 'success', 4200);
    } catch (err) { toast('重新读取失败：' + (err.message || String(err)), 'error', 4600); }
    finally { S.ui.invBusy.reload = false; }
  }
  async function invExportChecklist(fmt = 'xlsx') {
    if (!invChecklist().loaded) { toast('还没有清单，请先导入物料表生成清单。', 'warn'); return; }
    if (S.ui.invBusy.exportChecklist) return;
    S.ui.invBusy.exportChecklist = true;
    try {
      const res = await apiPost('/api/inventory/export/checklist', { format: fmt });
      const msg = `已导出核对清单（共 ${res.total} 项，已核对 ${res.done} 项）：${res.file.name}`;
      S.ui.invNotice = { tone: 'ok', text: msg };
      if (S.view === 'inventory') renderInventory();
      toast(msg, 'success', 5000);
      invTriggerDownload(res.file.url);
    } catch (err) { toast('导出失败：' + (err.message || String(err)), 'error', 4800); }
    finally { S.ui.invBusy.exportChecklist = false; }
  }
  async function invExportLedger() {
    if (!invLedger().items || !invLedger().items.length) { toast('台账是空的，还没有可导出的库存记录。', 'warn'); return; }
    if (S.ui.invBusy.exportLedger) return;
    S.ui.invBusy.exportLedger = true;
    try {
      const res = await apiPost('/api/inventory/export/ledger', {});
      const msg = `已导出库存台账（共 ${res.count} 种物料）：${res.file.name}`;
      S.ui.invNotice = { tone: 'ok', text: msg };
      if (S.view === 'inventory') renderInventory();
      toast(msg, 'success', 4800);
      invTriggerDownload(res.file.url);
    } catch (err) { toast('导出失败：' + (err.message || String(err)), 'error', 4800); }
    finally { S.ui.invBusy.exportLedger = false; }
  }
  function invTriggerDownload(url) {
    try {
      const a = document.createElement('a');
      a.href = url; a.download = ''; a.style.display = 'none';
      document.body.appendChild(a); a.click();
      setTimeout(() => a.remove(), 600);
    } catch (e) { toast('下载未触发，可到 data/exports 目录查看导出文件', 'info', 4000); }
  }

  // ---------- 登记本次用料 ----------
  function invOpenUsage() {
    if (!invChecklist().loaded) return;
    S.ui.modal = { type: 'inv-usage' };
    S.ui.invUsage = { busy: false, action: '', loadingPlan: true, error: '', sets: 1, auto_buy: true, plan: null, planError: '' };
    renderInvUsageModal();
    invUsageLoadPlan();
  }
  function invOpenPurchase() {
    if (!invChecklist().loaded) { toast('请先在核对清单导入物料表，再回来按这份 BOM 采购入库。', 'warn', 4400); return; }
    S.ui.modal = { type: 'inv-purchase' };
    S.ui.invPurchase = { busy: false, loadingPlan: true, error: '', sets: Number(invData()?.last_sets) || 1, use_stock: true, plan: null, planError: '' };
    renderInvPurchaseModal();
    invPurchaseLoadPlan();
  }
  function invCountInputHtml(id, value) {
    return `<div class="inv-number-input"><button type="button" class="inv-num-btn" data-inv-step="-1" data-for="${id}" tabindex="-1">−</button><input id="${id}" type="number" min="1" step="1" value="${esc(String(value))}" inputmode="decimal"><button type="button" class="inv-num-btn" data-inv-step="1" data-for="${id}" tabindex="-1">+</button></div>`;
  }
  function invUsageDynamicHtml() {
    const st = S.ui.invUsage;
    if (!st) return '';
    if (st.planError) return `<div class="notice danger">${icon('alert')}<span>${esc(st.planError)}</span></div>`;
    if (st.loadingPlan) return `<div class="inv-plan-loading"><span class="mini-spin"></span>正在计算本次用料，请稍候…</div>`;
    const p = st.plan;
    if (!p) return '';
    if (!p.valid) return `<div class="notice warn">${icon('alert')}<span>${esc(p.message || '套数无效')}</span></div>`;
    const rows = (p.rows || []).map((r) => {
      const cls = r.row_cls === 'short' ? 'inv-row-short' : (r.row_cls === 'restock' ? 'inv-row-restock' : '');
      const stCls = r.status === '有库存' ? 'green' : (r.status === '库存不足' ? 'amber' : 'red');
      return `<tr class="${cls}">
        <td><div class="inv-name-main">${esc(r.name)}</div></td>
        <td>${esc(r.value || '')}</td>
        <td class="inv-cell-spec" title="${esc(r.spec || '')}">${esc(r.spec || '')}</td>
        <td>${esc(r.footprint || '')}</td>
        <td class="mono">${esc(r.per_set)}</td>
        <td><span class="badge ${stCls}">${esc(r.status)}</span></td>
        <td class="mono">${esc(r.need)}</td>
        <td class="mono">${esc(r.before)}</td>
        <td class="mono">${esc(r.moq)}</td>
        <td class="mono">${esc(r.step)}</td>
        <td class="mono inv-buy-cell">${esc(r.bought)}</td>
        <td class="mono ${r.after_neg ? 'inv-neg-text' : ''}">${esc(r.after)}</td>
      </tr>`;
    }).join('');
    return `<div class="notice ${p.summary.tone === 'ok' ? 'ok' : 'warn'}">${icon(p.summary.tone === 'ok' ? 'check' : 'alert')}<span>${esc(p.summary.text)}</span></div>
      <div class="inv-plan-detail ${p.detail.tone}">${esc(p.detail.text)}</div>
      <div class="inv-plan-table-wrap"><table class="data-table inv-plan-table">
        <thead><tr><th>名称</th><th>数值</th><th>规格型号</th><th>封装</th><th>每套</th><th>库存情况</th><th>本次用量</th><th>现有库存</th><th>起订</th><th>递增</th><th>将入库</th><th>入库后库存</th></tr></thead>
        <tbody>${rows}</tbody></table></div>`;
  }
  function renderInvUsageModal() {
    const root = $('#modalRoot');
    const st = S.ui.invUsage;
    if (!root || S.ui.modal?.type !== 'inv-usage' || !st) return;
    const c = invChecklist();
    const sub = `${esc(c.source_name || '当前清单')} · 共 ${c.total} 项物料 · 按每套用量 × 套数扣减库存`;
    const body = `<div class="inv-modal-top">
        <div class="inv-qty-row">
          <div class="field inv-sets-field"><label>这份 BOM 要做几套？</label>${invCountInputHtml('invUsageSets', st.sets)}</div>
          <button type="button" class="inv-check-toggle" id="invUsageAutoBuy" role="switch" aria-checked="${st.auto_buy ? 'true' : 'false'}" ${st.busy ? 'disabled' : ''}>
            <span class="switch ${st.auto_buy ? 'on' : ''}"></span>
            <span class="inv-check-toggle-text"><b>库存没有 / 为 0 / 不够的，按起订量入库一次</b><small>取消勾选：只扣库存，缺的记为欠料（负库存）；之后可在库存台账里补货</small></span>
          </button>
        </div>
        ${st.error ? `<div class="notice danger" style="margin-top:10px">${icon('alert')}<span>${esc(st.error)}</span></div>` : ''}
      </div>
      <div id="invUsageDynamic" class="inv-plan-dynamic">${invUsageDynamicHtml()}</div>`;
    const valid = !!(st.plan && st.plan.valid && !st.loadingPlan && !st.planError);
    const foot = `<button class="btn ghost" type="button" data-action="inv-usage-check" ${st.busy ? 'disabled' : ''}>${st.busy && st.action === 'check' ? '处理中…' : '仅核对（不扣库存）'}</button>
      <button class="btn primary" type="button" data-action="inv-usage-deduct" ${(st.busy || !valid) ? 'disabled' : ''}>${st.busy && st.action === 'deduct' ? '正在登记…' : `${icon('check')}核对并扣库存`}</button>`;
    root.innerHTML = invModalShell({
      cls: 'inv-plan-modal', title: '登记本次用料', iconName: 'clipboard', sub, body, foot,
      footNote: st.busy ? '正在登记用料并更新库存台账…' : '关闭弹窗 = 这次不登记用料（库存不动）',
      dismissible: !st.busy,
    });
  }
  function invUpdateUsageDynamic() {
    const st = S.ui.invUsage;
    if (!st) return;
    const el = $('#invUsageDynamic');
    if (el) el.innerHTML = invUsageDynamicHtml();
    const valid = !!(st.plan && st.plan.valid && !st.loadingPlan && !st.planError);
    const bd = $('[data-action="inv-usage-deduct"]');
    if (bd) bd.disabled = !!st.busy || !valid;
    const bc = $('[data-action="inv-usage-check"]');
    if (bc) bc.disabled = !!st.busy;
  }
  function invSchedulePlan(kind) {
    clearTimeout(S.ui.invPlanTimer);
    S.ui.invPlanTimer = setTimeout(() => {
      S.ui.invPlanTimer = null;
      if (kind === 'usage') {
        const st = S.ui.invUsage;
        if (!st || st.busy) return;
        st.loadingPlan = true; st.planError = '';
        invUpdateUsageDynamic();
        invUsageLoadPlan();
      } else {
        const st = S.ui.invPurchase;
        if (!st || st.busy) return;
        st.loadingPlan = true; st.planError = '';
        invUpdatePurchaseDynamic();
        invPurchaseLoadPlan();
      }
    }, 160);
  }
  async function invUsageLoadPlan() {
    const st = S.ui.invUsage;
    if (!st) return;
    const seq = ++S.ui.invUsageSeq;
    st.loadingPlan = true;
    invUpdateUsageDynamic();
    try {
      const res = await apiPost('/api/inventory/usage/plan', { sets: st.sets, auto_buy: st.auto_buy });
      if (!S.ui.invUsage || seq !== S.ui.invUsageSeq) return;
      st.plan = res; st.loadingPlan = false; st.planError = '';
      invUpdateUsageDynamic();
    } catch (err) {
      if (!S.ui.invUsage || seq !== S.ui.invUsageSeq) return;
      st.loadingPlan = false; st.planError = err.message || String(err);
      invUpdateUsageDynamic();
    }
  }
  async function invUsageDecide(mode) {
    const st = S.ui.invUsage;
    if (!st || st.busy) return;
    if (mode === 'deduct') {
      const v = Number(String(st.sets).trim());
      if (!isFinite(v) || v <= 0) {
        st.planError = '请填这份 BOM 要做几套（大于 0 的数字）；只想核对、不扣库存，直接点「仅核对（不扣库存）」。';
        invUpdateUsageDynamic();
        return;
      }
    }
    st.busy = true; st.action = mode; st.error = '';
    renderInvUsageModal();
    try {
      const res = await apiPost('/api/inventory/usage/confirm', { mode, sets: st.sets, auto_buy: st.auto_buy });
      invCloseModalHard();
      S.inventory = res.inventory; updateInvBadge();
      S.ui.invTab = 'checklist';
      const tone = mode === 'deduct' ? (res.short_count > 0 ? 'warn' : 'ok') : 'info';
      S.ui.invNotice = { tone, text: res.message || '' };
      if (S.view === 'inventory') renderInventory();
      toast(res.message || '已登记', tone === 'ok' ? 'success' : (tone === 'warn' ? 'warn' : 'info'), 5200);
    } catch (err) {
      if (!S.ui.invUsage) return;
      st.busy = false; st.action = ''; st.error = err.message || String(err);
      renderInvUsageModal();
    }
  }

  // ---------- 采购入库 ----------
  function invPurchaseDynamicHtml() {
    const st = S.ui.invPurchase;
    if (!st) return '';
    if (st.planError) return `<div class="notice danger">${icon('alert')}<span>${esc(st.planError)}</span></div>`;
    if (st.loadingPlan) return `<div class="inv-plan-loading"><span class="mini-spin"></span>正在计算建议采购量，请稍候…</div>`;
    const p = st.plan;
    if (!p) return '';
    if (!p.valid) return `<div class="notice warn">${icon('alert')}<span>${esc(p.message || '套数无效')}</span></div>`;
    const rows = (p.rows || []).map((r) => `<tr class="${r.row_cls === 'buy' ? 'inv-row-restock' : ''}">
        <td><div class="inv-name-main">${esc(r.name)}</div></td>
        <td>${esc(r.value || '')}</td>
        <td class="inv-cell-spec" title="${esc(r.spec || '')}">${esc(r.spec || '')}</td>
        <td>${esc(r.footprint || '')}</td>
        <td class="mono">${esc(r.per_set)}</td>
        <td class="mono">${esc(r.need)}</td>
        <td class="mono">${esc(r.before)}</td>
        <td class="mono">${esc(r.moq)}</td>
        <td class="mono">${esc(r.step)}</td>
        <td class="mono inv-buy-cell">${esc(r.buy)}</td>
        <td class="mono">${esc(r.after)}</td>
      </tr>`).join('');
    return `<div class="notice ${p.summary.tone === 'ok' ? 'ok' : 'warn'}">${icon(p.summary.tone === 'ok' ? 'check' : 'alert')}<span>${esc(p.summary.text)}</span></div>
      <div class="inv-plan-detail muted">采购量 = 0 或 起订量 + k × 递增量（k ≥ 0）；数字只是按常见规则估算，下单前请以立创商品页为准。</div>
      <div class="inv-plan-table-wrap"><table class="data-table inv-plan-table">
        <thead><tr><th>名称</th><th>数值</th><th>规格型号</th><th>封装</th><th>每套</th><th>共需</th><th>现有库存</th><th>起订</th><th>递增</th><th>建议采购</th><th>入库后库存</th></tr></thead>
        <tbody>${rows}</tbody></table></div>`;
  }
  function renderInvPurchaseModal() {
    const root = $('#modalRoot');
    const st = S.ui.invPurchase;
    if (!root || S.ui.modal?.type !== 'inv-purchase' || !st) return;
    const c = invChecklist();
    const sub = `按当前清单 ${esc(c.source_name || '')} 的每套用量 × 套数，计算建议采购量并入库`;
    const body = `<div class="inv-modal-top">
        <div class="inv-qty-row">
          <div class="field inv-sets-field"><label>这份 BOM 要做几套？</label>${invCountInputHtml('invPurchaseSets', st.sets)}</div>
          <button type="button" class="inv-check-toggle" id="invPurchaseUseStock" role="switch" aria-checked="${st.use_stock ? 'true' : 'false'}" ${st.busy ? 'disabled' : ''}>
            <span class="switch ${st.use_stock ? 'on' : ''}"></span>
            <span class="inv-check-toggle-text"><b>先扣现有库存，只补缺口（推荐）</b><small>取消勾选：不管库存里有多少，都按共需全量采购（负库存仍按 0 算）</small></span>
          </button>
        </div>
        ${st.error ? `<div class="notice danger" style="margin-top:10px">${icon('alert')}<span>${esc(st.error)}</span></div>` : ''}
      </div>
      <div id="invPurchaseDynamic" class="inv-plan-dynamic">${invPurchaseDynamicHtml()}</div>`;
    const valid = !!(st.plan && st.plan.valid && !st.loadingPlan && !st.planError) && Number(st.plan.n_buy) > 0;
    const foot = `<button class="btn ghost" type="button" data-inv-dismiss ${st.busy ? 'disabled' : ''}>取消</button>
      <button class="btn primary" type="button" data-action="inv-purchase-confirm" ${(st.busy || !valid) ? 'disabled' : ''}>${st.busy ? '正在入库…' : `${icon('check')}确认采购入库`}</button>`;
    root.innerHTML = invModalShell({
      cls: 'inv-plan-modal', title: '按当前 BOM 采购入库', iconName: 'inventory', sub, body, foot,
      footNote: `<span id="invPurchaseFootNote">${invPurchaseFootNote(st, valid)}</span>`,
      dismissible: !st.busy,
    });
  }
  function invPurchaseFootNote(st, valid) {
    if (st.busy) return '正在写入库存台账…';
    if (st.loadingPlan) return '正在计算建议采购量…';
    if (st.planError) return '计算失败，请检查套数后重试';
    if (st.plan && st.plan.valid === false) return st.plan.message || '请先填大于 0 的套数';
    return valid ? '确认后把「建议采购」数量加进库存，并记录一条采购入库流水' : '根据当前套数与库存，没有需要采购的项目';
  }
  function invUpdatePurchaseDynamic() {
    const st = S.ui.invPurchase;
    if (!st) return;
    const el = $('#invPurchaseDynamic');
    if (el) el.innerHTML = invPurchaseDynamicHtml();
    const valid = !!(st.plan && st.plan.valid && !st.loadingPlan && !st.planError) && Number(st.plan.n_buy) > 0;
    const btn = $('[data-action="inv-purchase-confirm"]');
    if (btn) btn.disabled = !!st.busy || !valid;
    const fn = $('#invPurchaseFootNote');
    if (fn) fn.textContent = invPurchaseFootNote(st, valid);
  }
  async function invPurchaseLoadPlan() {
    const st = S.ui.invPurchase;
    if (!st) return;
    const seq = ++S.ui.invPurchaseSeq;
    st.loadingPlan = true;
    invUpdatePurchaseDynamic();
    try {
      const res = await apiPost('/api/inventory/purchase/plan', { sets: st.sets, use_stock: st.use_stock });
      if (!S.ui.invPurchase || seq !== S.ui.invPurchaseSeq) return;
      st.plan = res; st.loadingPlan = false; st.planError = '';
      invUpdatePurchaseDynamic();
    } catch (err) {
      if (!S.ui.invPurchase || seq !== S.ui.invPurchaseSeq) return;
      st.loadingPlan = false; st.planError = err.message || String(err);
      invUpdatePurchaseDynamic();
    }
  }
  async function invPurchaseConfirm() {
    const st = S.ui.invPurchase;
    if (!st || st.busy) return;
    const v = Number(String(st.sets).trim());
    if (!isFinite(v) || v <= 0) { st.planError = '套数不对：请输入这份 BOM 要做几套（大于 0 的数字）。'; invUpdatePurchaseDynamic(); return; }
    st.busy = true; st.error = '';
    renderInvPurchaseModal();
    try {
      const res = await apiPost('/api/inventory/purchase/confirm', { sets: st.sets, use_stock: st.use_stock });
      invCloseModalHard();
      S.inventory = res.inventory; updateInvBadge();
      S.ui.invTab = 'ledger';
      const extra = res.remaining_short > 0 ? ` · 台账仍有 ${res.remaining_short} 项欠料` : '';
      S.ui.invNotice = { tone: res.remaining_short > 0 ? 'warn' : 'ok', text: (res.message || '') + extra };
      if (S.view === 'inventory') renderInventory();
      toast(res.message || '已入库', 'success', 5000);
      if (res.remaining_short > 0) toast(`台账仍有 ${res.remaining_short} 项欠料，可在台账里查看补货`, 'warn', 4800);
    } catch (err) {
      if (!S.ui.invPurchase) return;
      st.busy = false; st.error = err.message || String(err);
      renderInvPurchaseModal();
    }
  }

  // ---------- 库存台账：编辑 / 删除 / 清空 / 历史 ----------
  function invOpenEdit(idx) {
    const it = (invLedger().items || [])[Number(idx)];
    if (!it) { toast('物料不在库存台账中，可能已被删除。', 'warn'); return; }
    S.ui.modal = { type: 'inv-edit' };
    S.ui.invEdit = { idx: Number(idx), item: it, stock: it.stock, moq: it.moq, step: it.step, busy: false, error: '' };
    renderInvEditModal();
  }
  function renderInvEditModal() {
    const root = $('#modalRoot');
    const st = S.ui.invEdit;
    if (!root || S.ui.modal?.type !== 'inv-edit' || !st) return;
    const it = st.item;
    const kind = it.kind || it.display_name || it.name || '';
    const metaBits = [];
    if (it.name && it.name !== kind) metaBits.push(`原名称 ${it.name}`);
    if (it.value && it.value !== it.name) metaBits.push(`数值 ${it.value}`);
    if (it.mfr) metaBits.push(it.mfr);
    if (it.spec) metaBits.push(it.spec);
    if (it.footprint) metaBits.push(it.footprint);
    const meta = metaBits.map(esc).join(' · ');
    const curStock = Number(it.stock) || 0;
    const sub = meta || '—';
    const body = `<div class="inv-edit-item">
        <div class="inv-edit-item-head"><strong>${esc(kind)}</strong><span class="inv-stock ${curStock < 0 ? 'neg' : (curStock === 0 ? 'zero' : 'ok')}">当前库存 ${fmtNum(curStock, 4)}</span></div>
        <div class="inv-edit-meta">${meta || '—'}</div>
      </div>
      <div class="form-grid inv-edit-grid">
        <div class="field"><label>库存数量 <small>可为负数（欠料）或小数</small></label><input class="input" id="invEditStock" type="number" step="any" value="${esc(String(st.stock))}" ${st.busy ? 'disabled' : ''}><div class="hint">手动盘点修正库存，变动会写入一条「手动调整」流水。</div></div>
        <div class="field"><label>起订量 <small>最少采购数量</small></label><input class="input" id="invEditMoq" type="number" min="1" step="1" value="${esc(String(st.moq))}" ${st.busy ? 'disabled' : ''}><div class="hint">${esc(it.rule_note || '按嘉立创常见规则自动估算')}</div></div>
        <div class="field"><label>递增量 <small>超过起订量后的加量步长</small></label><input class="input" id="invEditStep" type="number" min="1" step="1" value="${esc(String(st.step))}" ${st.busy ? 'disabled' : ''}><div class="hint">建议采购量 = 起订量 + k × 递增量（k ≥ 0），用于后续登记用料和采购入库估算。</div></div>
      </div>
      ${st.error ? `<div class="notice danger" style="margin-top:12px">${icon('alert')}<span>${esc(st.error)}</span></div>` : ''}`;
    const foot = `<button class="btn ghost" type="button" data-inv-dismiss ${st.busy ? 'disabled' : ''}>取消</button><button class="btn primary" type="button" data-action="inv-ledger-edit-save" ${st.busy ? 'disabled' : ''}>${st.busy ? '保存中…' : `${icon('check')}保存`}</button>`;
    root.innerHTML = invModalShell({ cls: 'inv-edit-modal', title: '调整库存 / 采购规则', iconName: 'edit', sub, body, foot, footNote: '只影响库存台账与后续的用料 / 采购估算，不会改动 BOM 清单', dismissible: !st.busy });
  }
  async function invEditSave() {
    const st = S.ui.invEdit;
    if (!st || st.busy) return;
    const stockStr = String(st.stock ?? '').trim();
    const moqStr = String(st.moq ?? '').trim();
    const stepStr = String(st.step ?? '').trim();
    if (stockStr === '' || !isFinite(Number(stockStr))) { st.error = '库存要填数字（可以是负数，表示欠料）。'; renderInvEditModal(); return; }
    for (const [val, label] of [[moqStr, '起订量'], [stepStr, '递增量']]) {
      if (val === '' || !/^\d+$/.test(val) || Number(val) < 1) { st.error = `${label}要填大于 0 的整数。`; renderInvEditModal(); return; }
    }
    st.busy = true; st.error = '';
    renderInvEditModal();
    try {
      const res = await apiPost('/api/inventory/ledger/update', { key: st.item.key, stock: stockStr, moq: moqStr, step: stepStr });
      invCloseModalHard();
      S.inventory = res.inventory; updateInvBadge();
      S.ui.invTab = 'ledger';
      S.ui.invNotice = { tone: 'ok', text: res.message || '已更新库存' };
      if (S.view === 'inventory') renderInventory();
      toast(S.ui.invNotice.text, res.changed ? 'success' : 'info', 3600);
    } catch (err) {
      if (!S.ui.invEdit) return;
      st.busy = false; st.error = err.message || String(err);
      renderInvEditModal();
    }
  }
  function invOpenHistory() {
    const hist = invLedger().history || [];
    if (!hist.length) { toast('还没有库存变动记录。', 'info'); return; }
    S.ui.modal = { type: 'inv-history' };
    S.ui.invHistory = { sel: 0 };
    renderInvHistoryModal();
  }
  function renderInvHistoryModal() {
    const root = $('#modalRoot');
    const st = S.ui.invHistory;
    if (!root || S.ui.modal?.type !== 'inv-history' || !st) return;
    const hist = [...(invLedger().history || [])].reverse();
    if (!hist.length) { invCloseModalHard(); return; }
    st.sel = clamp(Number(st.sel) || 0, 0, hist.length - 1);
    const cur = hist[st.sel] || {};
    const typeCls = (t) => ({ '核对登记': 'copper', '采购入库': 'green', '手动调整': 'blue', '删除物料': 'red' })[t] || 'gray';
    const listHtml = hist.map((h, i) => `<button type="button" class="inv-hist-row ${i === st.sel ? 'active' : ''}" data-inv-hist="${i}">
        <span class="inv-hist-time mono">${esc(String(h.time || ''))}</span>
        <span class="badge ${typeCls(h.type)}">${esc(String(h.type || '变动'))}</span>
        <span class="inv-hist-note" title="${esc(String(h.note || ''))}">${esc(String(h.note || ''))}</span>
        <span class="inv-hist-sets mono">${h.sets ? `${esc(String(h.sets))} 套` : ''}</span>
      </button>`).join('');
    const lines = Array.isArray(cur.lines) ? cur.lines : [];
    const linesHtml = lines.length ? lines.map((l) => {
      const bits = [];
      if (Number(l.used)) bits.push(`<span class="inv-hist-used">用 -${fmtNum(l.used, 4)}</span>`);
      if (Number(l.bought)) bits.push(`<span class="inv-hist-bought">采购 +${fmtNum(l.bought, 4)}</span>`);
      bits.push(`库存 <b class="mono">${fmtNum(l.before, 4)}</b> → <b class="mono">${fmtNum(l.after, 4)}</b>`);
      return `<div class="inv-hist-line"><div class="inv-hist-line-name">${esc([l.name, l.value, l.spec, l.footprint].filter(Boolean).join(' · ') || '（未命名）')}</div><div class="inv-hist-line-bits">${bits.join('<i>·</i>')}</div></div>`;
    }).join('') : `<div class="inv-hist-empty">${cur.type === '手动调整' ? '手动调整只记录变更摘要，逐项明细请看上方说明。' : '这条记录没有逐项明细。'}</div>`;
    const body = `<div class="inv-hist-list">${listHtml}</div>
      <div class="inv-hist-detail">
        <div class="inv-hist-detail-head"><strong>${esc(String(cur.type || '变动'))}</strong><span class="mono">${esc(String(cur.time || ''))}</span>${cur.sets ? `<span class="badge gray">${esc(String(cur.sets))} 套</span>` : ''}</div>
        ${cur.bom ? `<div class="inv-hist-bom">BOM / 来源：<span class="mono">${esc(String(cur.bom))}</span></div>` : ''}
        <div class="inv-hist-note-full">${esc(String(cur.note || ''))}</div>
        ${lines.length ? `<div class="inv-hist-lines">${linesHtml}</div>` : ''}
      </div>`;
    root.innerHTML = invModalShell({ cls: 'inv-history-modal', title: '库存变动记录', iconName: 'clock', sub: `共 ${hist.length} 条记录 · 点击左侧任意一条查看明细`, body, foot: `<button class="btn ghost" type="button" data-inv-dismiss>关闭</button>`, footNote: '最多保留最近 400 条变动记录 · 导出库存表时也会附带「变动流水」工作表' });
  }

  // ---------- 确认弹窗 ----------
  function invOpenConfirm(spec) {
    S.ui.modal = { type: 'inv-confirm' };
    S.ui.invConfirm = { busy: false, error: '', ...spec };
    renderInvConfirmModal();
  }
  function renderInvConfirmModal() {
    const root = $('#modalRoot');
    const st = S.ui.invConfirm;
    if (!root || S.ui.modal?.type !== 'inv-confirm' || !st) return;
    const body = `<div class="inv-confirm-text">${st.html || ''}</div>${st.error ? `<div class="notice danger" style="margin-top:12px">${icon('alert')}<span>${esc(st.error)}</span></div>` : ''}`;
    const foot = `<button class="btn ghost" type="button" data-inv-dismiss ${st.busy ? 'disabled' : ''}>取消</button><button class="btn ${st.danger ? 'danger' : 'primary'}" type="button" data-action="inv-confirm-yes" ${st.busy ? 'disabled' : ''}>${st.busy ? '处理中…' : esc(st.confirmText || '确定')}</button>`;
    root.innerHTML = invModalShell({ cls: 'inv-confirm-modal', title: st.title || '确认操作', iconName: st.danger ? 'alert' : 'info', body, foot, footNote: st.footNote || '', dismissible: !st.busy });
  }
  function invAskClearChecklist() {
    const c = invChecklist();
    if (!c.loaded && !c.source_name) { toast('当前还没有导入物料表。', 'info'); return; }
    invOpenConfirm({
      kind: 'clear_checklist', danger: true, title: '清空核对清单', confirmText: '清空清单',
      html: `确定要清空「<b>${esc(c.source_name || '当前清单')}</b>」这份清单吗？<br><br>· 当前清单会立刻清空，界面回到空白状态<br>· 这份 BOM 的核对进度文件会删除（下次重新导入需要重新打勾）<br>· <b>库存台账、库存数量与变动流水不受影响</b>`,
    });
  }
  function invAskClearLedger() {
    const l = invLedger();
    if (!l.items || !l.items.length) { toast('库存台账已经是空的。', 'info'); return; }
    invOpenConfirm({
      kind: 'clear_ledger', danger: true, title: '清空库存台账', confirmText: '清空台账',
      html: `确定清空库存台账里的全部 <b>${l.items.length}</b> 种物料吗？<br><br>· 所有物料的库存、起订量、递增量都会被清空<br>· 变动流水记录也会一起清空<br>· 此操作不可恢复，建议先点「导出库存表」做一份备份`,
    });
  }
  function invAskDeleteLedger(idx) {
    const it = (invLedger().items || [])[Number(idx)];
    if (!it) { toast('物料不在库存台账中。', 'warn'); return; }
    const label = [it.name, it.value, it.spec, it.footprint].filter(Boolean).join(' · ');
    invOpenConfirm({
      kind: 'delete_ledger', danger: true, idx: Number(idx), title: '从台账删除物料', confirmText: '删除物料',
      html: `确定从库存台账删除「<b>${esc(label)}</b>」吗？<br><br>· 它的库存记录（当前库存 <b>${fmtNum(it.stock, 4)}</b>）会被移除<br>· 之后核对清单不再匹配到这一项库存<br>· 变动流水里会保留一条「删除物料」记录`,
    });
  }
  async function invConfirmYes() {
    const st = S.ui.invConfirm;
    if (!st || st.busy) return;
    st.busy = true; st.error = '';
    renderInvConfirmModal();
    try {
      let res;
      if (st.kind === 'clear_checklist') res = await apiPost('/api/inventory/clear', {});
      else if (st.kind === 'clear_ledger') res = await apiPost('/api/inventory/ledger/clear', {});
      else if (st.kind === 'delete_ledger') {
        const it = (invLedger().items || [])[st.idx];
        if (!it) throw new Error('物料不在库存台账中，可能已被删除。');
        res = await apiPost('/api/inventory/ledger/delete', { key: it.key });
      } else throw new Error('未知操作');
      invCloseModalHard();
      S.inventory = res.inventory; updateInvBadge();
      const msg = res.notice || res.message || '操作完成';
      S.ui.invNotice = { tone: 'ok', text: msg };
      if (st.kind === 'clear_checklist') { S.ui.invTab = 'checklist'; S.ui.invQuery = ''; S.ui.invFilter = 'all'; S.ui.invSort = { field: '', asc: true }; }
      if (st.kind === 'delete_ledger' || st.kind === 'clear_ledger') S.ui.invTab = 'ledger';
      if (S.view === 'inventory') renderInventory();
      toast(msg, 'success', 4200);
    } catch (err) {
      if (!S.ui.invConfirm) return;
      st.busy = false; st.error = err.message || String(err);
      renderInvConfirmModal();
    }
  }

  // ---------- 立创核验 ----------
  function invOpenLcsc() {
    if (!invChecklist().loaded) { toast('请先导入物料表生成清单，再点「立创核验」。', 'warn'); return; }
    S.ui.modal = { type: 'inv-lcsc' };
    S.ui.invLcsc = { state: 'running', phase: 'auth', message: '正在连接立创商城…', done: false, rows: [], summary: '', stats: null, error: null, pollTimer: null };
    renderInvLcscModal();
    invLcscStart();
  }
  function invLcscApplyJob(job) {
    const st = S.ui.invLcsc;
    if (!st || !job) return;
    st.state = job.state || st.state;
    st.phase = job.phase || st.phase;
    if (job.message) st.message = job.message;
    st.done = !!job.done;
    st.rows = job.rows || [];
    st.summary = job.summary || '';
    st.stats = job.stats || null;
    st.error = job.error || null;
    if (job.inventory) { S.inventory = job.inventory; updateInvBadge(); }
  }
  async function invLcscStart() {
    try {
      const res = await apiPost('/api/inventory/lcsc/start', {});
      if (S.ui.modal?.type !== 'inv-lcsc' || !S.ui.invLcsc) return;
      if (res.job) invLcscApplyJob(res.job);
      renderInvLcscModal();
      if (S.ui.invLcsc && !S.ui.invLcsc.done) invLcscPoll();
      else if (S.ui.invLcsc && S.ui.invLcsc.done && S.ui.invLcsc.state === 'done') invLcscDoneToast(S.ui.invLcsc);
    } catch (err) {
      const st = S.ui.invLcsc;
      if (!st) return;
      st.state = 'error'; st.done = true; st.error = { kind: 'other', message: err.message || String(err) };
      st.message = '立创核验未完成：' + (err.message || String(err));
      renderInvLcscModal();
    }
  }
  function invLcscDoneToast(st) {
    if (!st || !st.summary) return;
    toast(st.summary, st.state === 'done' ? 'success' : 'warn', 5200);
  }
  function invLcscPoll() {
    const st = S.ui.invLcsc;
    if (!st) return;
    clearTimeout(st.pollTimer);
    st.pollTimer = setTimeout(async () => {
      if (!S.ui.invLcsc || S.ui.modal?.type !== 'inv-lcsc') return;
      try {
        const res = await apiGet('/api/inventory/lcsc/status');
        const cur = S.ui.invLcsc;
        if (!cur) return;
        invLcscApplyJob(res.job || {});
        renderInvLcscModal();
        if (cur.done) {
          if (S.view === 'inventory') renderInventory();
          invLcscDoneToast(cur);
        } else {
          invLcscPoll();
        }
      } catch (err) {
        const cur = S.ui.invLcsc;
        if (!cur) return;
        cur.state = 'error'; cur.done = true; cur.error = { kind: 'other', message: err.message || String(err) };
        cur.message = '立创核验未完成：' + (err.message || String(err));
        renderInvLcscModal();
      }
    }, 700);
  }
  function invLcscRetry() {
    const st = S.ui.invLcsc;
    if (!st) return;
    if (st.pollTimer) clearTimeout(st.pollTimer);
    S.ui.invLcsc = { state: 'running', phase: 'auth', message: '正在连接立创商城…', done: false, rows: [], summary: '', stats: null, error: null, pollTimer: null };
    renderInvLcscModal();
    invLcscStart();
  }
  function renderInvLcscModal() {
    const root = $('#modalRoot');
    const st = S.ui.invLcsc;
    if (!root || S.ui.modal?.type !== 'inv-lcsc' || !st) return;
    const sub = '到立创商城验证元器件型号（BOM 立创编号 / 规格型号），并用立创「器件类型」给清单命名。库存匹配键仍按 BOM 原名称，不会改台账。';
    let body = '', foot = '', footNote = '', dismissible = true;
    if (!st.done) {
      dismissible = false;
      body = `<div class="inv-lcsc-wait">
          <div class="inv-lcsc-spin"><span class="loader-ring"></span></div>
          <strong>${esc(st.message || '正在连接立创商城…')}</strong>
          <span>首次使用会自动打开浏览器，请登录立创商城并点击「同意授权」；授权完成后会自动继续核验，无需重复操作。</span>
          <small>${invChecklist().named ? `当前清单已有 ${invChecklist().named} 项立创命名，核验完成后会更新。` : '核验完成后，清单的「名称（器件类型）」列会替换为立创器件类型。'}</small>
        </div>`;
      footNote = '核验进行中，请保持页面打开…';
    } else if (st.state === 'error') {
      const errMsg = (st.error && st.error.message) || st.summary || st.message || '未知错误';
      body = `<div class="notice warn">${icon('alert')}<span>${esc(errMsg)}</span></div>
        <div class="inv-lcsc-err-hint">可以检查网络后重试；若浏览器没有自动打开授权页，请确认本机 39477 端口没有被其他程序占用。</div>`;
      foot = `<button class="btn ghost" type="button" data-inv-dismiss>关闭</button><button class="btn primary" type="button" data-action="inv-lcsc-retry">${icon('refresh')}重试</button>`;
      footNote = '未修改清单与库存台账';
    } else {
      const stats = st.stats || {};
      const rows = st.rows || [];
      const chips = `<div class="inv-lcsc-stats">
          <span class="badge green">已验证 ${stats.ok || 0}</span>
          ${stats.mismatch ? `<span class="badge amber">型号不符 ${stats.mismatch}</span>` : ''}
          ${stats.local ? `<span class="badge blue">本地命名 ${stats.local}</span>` : ''}
          ${stats.notfound ? `<span class="badge red">未找到 ${stats.notfound}</span>` : ''}
          <span class="badge gray">已命名 ${stats.named || 0} 项</span>
        </div>`;
      const tableRows = rows.map((r) => {
        const sm = INV_STATUS_META[r.status] || INV_STATUS_META.notfound;
        const link = r.url ? `<a class="card-link inv-lcsc-link" href="${esc(r.url)}" target="_blank" rel="noopener">${icon('external')}商品页</a>` : '<span class="faint">—</span>';
        return `<tr class="inv-lcsc-row-${esc(r.status || 'notfound')}">
          <td class="mono inv-col-no">${r.no}</td>
          <td><div class="inv-name-main">${esc(r.name || '')}</div></td>
          <td class="inv-cell-spec" title="${esc(r.spec || '')}">${esc(r.spec || '')}</td>
          <td><span class="badge ${sm.cls}" title="${esc(r.note || '')}">${sm.text}</span>${r.note ? `<div class="inv-name-sub inv-lcsc-note" title="${esc(r.note)}">${esc(r.note)}</div>` : ''}</td>
          <td><b class="inv-lcsc-type">${esc(r.type || '—')}</b></td>
          <td class="mono">${esc(r.code || '—')}</td>
          <td class="mono inv-cell-spec" title="${esc(r.model || '')}">${esc(r.model || '—')}</td>
          <td>${esc(r.brand || '—')}</td>
          <td>${esc(r.package || '—')}</td>
          <td class="mono">${r.moq ? esc(String(r.moq)) : '—'}</td>
          <td>${esc(r.stock || '—')}</td>
          <td>${link}</td>
        </tr>`;
      }).join('');
      body = `<div class="notice ok">${icon('check')}<span>${esc(st.summary || st.message || '立创核验完成')}</span></div>
        ${chips}
        <div class="inv-plan-table-wrap inv-lcsc-table-wrap"><table class="data-table inv-lcsc-table">
          <thead><tr><th class="inv-col-no">序号</th><th>BOM 原名称</th><th>规格型号 / 数值</th><th>核验结果</th><th>器件类型（新名称）</th><th>立创编号</th><th>立创型号</th><th>品牌</th><th>封装</th><th>起订量</th><th>库存状态</th><th>链接</th></tr></thead>
          <tbody>${tableRows}</tbody></table></div>`;
      foot = `<button class="btn ghost" type="button" data-inv-dismiss>关闭</button>`;
      footNote = '结果来自立创商城；型号不符 / 未找到的项不会编造器件类型，可点商品页复核';
    }
    root.innerHTML = invModalShell({ cls: 'inv-lcsc-modal', title: '立创核验', iconName: 'sparkles', sub, body, foot, footNote, dismissible });
  }

  // ========================================================================
  // 全局动作分发
  // ========================================================================
  async function handleAction(action, el) {
    switch (action) {
      case 'go-board': setView('board'); break;
      case 'go-connect': setView('connect'); break;
      case 'go-overview': setView('overview'); break;
      case 'go-review': setView('review'); break;
      case 'go-bom': setView('bom'); break;
      case 'go-inventory': setView('inventory'); break;
      case 'inv-import': invOpenImport(); break;
      case 'inv-import-sample': invImportSample(); break;
      case 'inv-import-change': { if (S.ui.invImport?.busy) break; S.ui.invImport = invNewImportState(); renderInvImportModal(); break; }
      case 'inv-import-apply': invImportApply(); break;
      case 'inv-toggle': { const no = Number(el.dataset.no); const it = (invChecklist().items || []).find((x) => x.no === no); if (it) invToggle(no, !it.checked); break; }
      case 'inv-copy-row': invCopyRow(Number(el.dataset.no)); break;
      case 'inv-check-stock': invCheckStock(); break;
      case 'inv-lcsc': invOpenLcsc(); break;
      case 'inv-lcsc-retry': invLcscRetry(); break;
      case 'inv-reload': invReloadFile(); break;
      case 'inv-clear': invAskClearChecklist(); break;
      case 'inv-export-checklist': invExportChecklist(el.dataset.fmt || 'xlsx'); break;
      case 'inv-export-ledger': invExportLedger(); break;
      case 'inv-usage-check': invUsageDecide('check'); break;
      case 'inv-usage-deduct': invUsageDecide('deduct'); break;
      case 'inv-purchase': invOpenPurchase(); break;
      case 'inv-purchase-confirm': invPurchaseConfirm(); break;
      case 'inv-ledger-edit': invOpenEdit(Number(el.dataset.idx)); break;
      case 'inv-ledger-delete': invAskDeleteLedger(Number(el.dataset.idx)); break;
      case 'inv-ledger-edit-save': invEditSave(); break;
      case 'inv-ledger-history': invOpenHistory(); break;
      case 'inv-ledger-clear': invAskClearLedger(); break;
      case 'inv-confirm-yes': invConfirmYes(); break;
      case 'inv-notice-close': S.ui.invNotice = null; if (S.view === 'inventory') renderInventory(); break;
      case 'sync-board': syncBoard({ from: 'button', goBoard: true }); break;
      case 'refresh-jlc': refreshJlc({ toastOnDone: true }); break;
      case 'open-projects': openProjectPicker(); break;
      case 'new-project': openNewProjectModal(); break;
      case 'open-settings-ai': openSettings('ai'); break;
      case 'refresh-balance': refreshBalance(true); break;
      case 'ai-review': goBoardThenChat(PROMPTS.review); break;
      case 'ai-prompt': goBoardThenChat(el.dataset.prompt || ''); break;
      case 'layers-all-on':
        Object.keys(S.ui.layers).forEach((k) => { S.ui.layers[k] = true; });
        S.ui.hiddenPours = {};
        renderBoardSide();
        if (S.viewer) S.viewer.draw();
        updateHudText();
        break;
      case 'constraint-save': saveConstraint(); break;
      case 'constraint-reset': resetConstraint(); break;
      case 'constraint-reload': loadConstraint(true); break;
      case 'constraint-ai': reviseConstraintWithAi(); break;
      case 'clear-focus': clearFocus(); break;
      case 'run-drc': runRealtimeDrc(el); break;
      case 'export-report': exportReport(el); break;
      case 'export-bom': exportBom(); break;
      case 'load-demo': loadDemo(); break;
      case 'jlc-launch': launchJlc(el); break;
      case 'open-project': openProjectByIndex(Number(el.dataset.index)); break;
      case 'open-local-project': openLocalProjectByIndex(Number(el.dataset.index)); break;
      case 'test-ai-current': testCurrentAi(); break;
      case 'open-settings-jlc': openSettings('jlc'); break;
      case 'mcp-start': connectJlc(); break;
      case 'mcp-stop': disconnectJlc(); break;
      case 'skill-toggle': toggleSkill(!(S.jlc?.easyeda_skill?.enabled !== false)); break;
      case 'skill-review': {
        const sk = S.jlc?.easyeda_skill || {};
        if (!sk.installed || sk.enabled === false) {
          toast('请先在 AI 副驾的「画板约束」里开启「是否启用这个技能」', 'error', 3200);
          break;
        }
        goBoardThenChat('请依据已启用的 EasyEDA 画板约束技能，对当前板图做一次审查：先说明你检索了哪些技能文档，再按技能约束逐条列出问题、板图证据、判断依据、风险等级和可执行修改建议；只依据板图数据与文档，不要编造 DRC 或制造规则。');
        break;
      }
      default: break;
    }
  }

  // ========================================================================
  // 视图切换
  // ========================================================================
  function setView(view, { save = true } = {}) {
    if (!VIEWS.includes(view)) view = 'overview';
    S.view = view;
    $$('.view').forEach((el) => el.classList.toggle('active', el.dataset.view === view));
    $$('.rail-item').forEach((el) => el.classList.toggle('active', el.dataset.view === view));
    if (save) {
      try {
        localStorage.setItem('pcb_copilot_view', view);
        history.replaceState(null, '', '#/' + view);
      } catch (e) { /* ignore */ }
    }
    if (view === 'overview') renderOverview();
    else if (view === 'review') renderReview();
    else if (view === 'bom') renderBom();
    else if (view === 'inventory') renderInventory(true);
    else if (view === 'connect') {
      renderConnect();
      refreshJlc().then(() => { if (S.view === 'connect') renderConnect(); }).catch(() => {});
    } else if (view === 'settings') {
      renderSettings();
      if (!constraintState().loaded) loadConstraint().catch(() => {});
    } else if (view === 'board') {
      renderBoardSide(); renderAiChrome(); updateCanvasChrome(); applyBoardMode();
      refreshProjectDocs().catch(() => {});
      requestAnimationFrame(() => {
        if (S.view !== 'board') return;
        if (S.viewer) S.viewer.onShow();
        if (S.schViewer) S.schViewer.onShow();
      });
    }
  }

  function renderAllViews() {
    if (!getSnap()) return;
    renderOverview();
    renderReview();
    renderBom();
    renderConnect();
    updateInvBadge();
    if (S.view === 'inventory' && !S.ui.modal) renderInventory();
  }

  // ========================================================================
  // 事件绑定 / 启动
  // ========================================================================
  function bindGlobalEvents() {
    // 侧轨导航
    $$('#railNav .rail-item').forEach((b) => b.addEventListener('click', () => setView(b.dataset.view)));
    $('#btnSettings')?.addEventListener('click', () => openSettings('ai'));
    $('#jlcPill')?.addEventListener('click', () => setView('connect'));
    $('#aiPill')?.addEventListener('click', () => openSettings('ai'));
    $('#projectSwitch')?.addEventListener('click', () => openProjectPicker());

    // 板图工具栏
    $('#btnSyncBoard')?.addEventListener('click', () => syncBoard({ from: 'toolbar', goBoard: true }));
    $('#btnZoomIn')?.addEventListener('click', () => S.viewer?.zoomBy(1.25));
    $('#btnZoomOut')?.addEventListener('click', () => S.viewer?.zoomBy(0.8));
    $('#btnZoomFit')?.addEventListener('click', () => S.viewer?.fit(true));

    // 原理图 / PCB 双文档工作区
    $('#viewModeSeg')?.addEventListener('click', (e) => {
      const btn = e.target.closest('button[data-mode]');
      if (!btn) return;
      setBoardMode(btn.dataset.mode);
    });
    $('#btnToggleSchematic')?.addEventListener('click', () => {
      S.ui.schCollapsed = !S.ui.schCollapsed;
      applyBoardMode();
    });
    $('#schDocSelect')?.addEventListener('change', (e) => {
      const id = String(e.target.value || '');
      if (id) loadSchematic(id);
    });
    $('#btnRefreshSch')?.addEventListener('click', () => {
      if (S.ui.schSheet) loadSchematic(S.ui.schSheet);
      else refreshProjectDocs({ forceSchematic: true });
    });
    $('#btnSchZoomIn')?.addEventListener('click', () => S.schViewer?.zoomBy(1.25));
    $('#btnSchZoomOut')?.addEventListener('click', () => S.schViewer?.zoomBy(0.8));
    $('#btnSchZoomFit')?.addEventListener('click', () => S.schViewer?.fit());
    $('#pcbDocSelect')?.addEventListener('change', (e) => {
      const id = String(e.target.value || '');
      if (id) selectPcbDoc(id);
    });

    // 板图侧栏：图层开关 / 网络点击 / 网络搜索
    const side = $('#boardSide');
    side?.addEventListener('click', (e) => {
      const lt = e.target.closest('[data-layer-toggle]');
      if (lt) {
        const k = lt.dataset.layerToggle;
        S.ui.layers[k] = !(S.ui.layers[k] !== false);
        renderBoardSide();
        if (S.viewer) S.viewer.draw();
        updateHudText();
        return;
      }
      const net = e.target.closest('[data-net]');
      if (net) toggleNet(net.dataset.net);
    });
    side?.addEventListener('input', (e) => {
      if (e.target && e.target.id === 'netSearch') {
        S.ui.netQuery = e.target.value;
        renderNetList();
      }
    });

    // 分析视图铺铜图例：单独排除 / 显示某一块铜区
    $('#pourLegend')?.addEventListener('click', (e) => {
      const el = e.target.closest('[data-pour-toggle]');
      if (!el || !el.dataset.pourToggle) return;
      const key = el.dataset.pourToggle;
      const layerKey = key.split(':')[0];
      S.ui.hiddenPours = S.ui.hiddenPours || {};
      const layerOff = S.ui.layers[layerKey] === false;
      const regionOff = !!S.ui.hiddenPours[key];
      let layerChanged = false;
      if (layerOff) { S.ui.layers[layerKey] = true; layerChanged = true; }
      if (layerOff || regionOff) delete S.ui.hiddenPours[key];
      else S.ui.hiddenPours[key] = true;
      if (layerChanged) renderBoardSide(); else renderPourLegend();
      if (S.viewer) S.viewer.draw();
      updateHudText();
    });

    // AI 副驾
    $('#aiOfflineBanner')?.addEventListener('click', () => openSettings('ai'));
    const input = $('#chatInput');
    input?.addEventListener('input', () => { autoGrowInput(input); syncComposer(); });
    input?.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
        e.preventDefault();
        if (S.ui.streaming) return;
        const v = input.value.trim();
        if (v) sendChat(v);
      }
    });
    $('#btnSend')?.addEventListener('click', () => {
      if (S.ui.streaming) { stopChat(); return; }
      const v = input ? input.value.trim() : '';
      if (v) sendChat(v);
    });
    const aiBox = $('#aiMessages');
    aiBox?.addEventListener('click', (e) => {
      const pb = e.target.closest('[data-prompt]');
      if (pb) { if (!S.ui.streaming) sendChat(pb.dataset.prompt || ''); return; }
      const th = e.target.closest('[data-think]');
      if (th) {
        const id = th.dataset.think;
        S.ui.thinkOpen[id] = !S.ui.thinkOpen[id];
        th.closest('.think-box')?.classList.toggle('open', !!S.ui.thinkOpen[id]);
      }
    });
    aiBox?.addEventListener('scroll', () => {
      if (!S.ui.streaming) return;
      const last = S.ui.chat[S.ui.chat.length - 1];
      if (last && last.role === 'assistant' && last.streaming) last._pin = isChatNearBottom();
    });

    // 全局点击代理
    document.addEventListener('click', (e) => {
      const actEl = e.target.closest('[data-action]');
      if (actEl) {
        if (actEl.disabled) return;
        e.preventDefault();
        handleAction(actEl.dataset.action, actEl);
        return;
      }
      // ---------- 库存工作区交互 ----------
      const invDismiss = e.target.closest('[data-inv-dismiss]');
      if (invDismiss) { if (!invDismiss.disabled) invCloseModal(); return; }
      const invBackdrop = e.target.closest('[data-inv-backdrop]');
      if (invBackdrop && e.target === invBackdrop) { invCloseModal(); return; }
      const invTabEl = e.target.closest('[data-inv-tab]');
      if (invTabEl) {
        S.ui.invTab = invTabEl.dataset.invTab === 'ledger' ? 'ledger' : 'checklist';
        S.ui.invNotice = null;
        renderInventory();
        return;
      }
      const invFilterEl = e.target.closest('[data-inv-filter]');
      if (invFilterEl) {
        S.ui.invFilter = invFilterEl.dataset.invFilter || 'all';
        renderInvChecklistTable();
        return;
      }
      const invSortEl = e.target.closest('[data-inv-sort]');
      if (invSortEl) {
        const field = invSortEl.dataset.invSort || '';
        if (S.ui.invSort.field === field) S.ui.invSort.asc = !S.ui.invSort.asc;
        else { S.ui.invSort.field = field; S.ui.invSort.asc = true; }
        renderInvChecklistTable();
        return;
      }
      const invHistEl = e.target.closest('[data-inv-hist]');
      if (invHistEl) {
        if (S.ui.invHistory) S.ui.invHistory.sel = Number(invHistEl.dataset.invHist) || 0;
        renderInvHistoryModal();
        return;
      }
      const invStepEl = e.target.closest('[data-inv-step]');
      if (invStepEl) {
        const target = $('#' + invStepEl.dataset.for);
        if (target && !target.disabled) {
          let v = Number(String(target.value).trim());
          if (!isFinite(v)) v = 0;
          v = Math.max(1, Math.round(v + Number(invStepEl.dataset.invStep || 0)));
          target.value = String(v);
          target.dispatchEvent(new Event('input', { bubbles: true }));
        }
        return;
      }
      if (e.target.closest('#invUsageAutoBuy')) {
        const st = S.ui.invUsage;
        if (st && !st.busy) {
          st.auto_buy = !st.auto_buy;
          const btn = $('#invUsageAutoBuy');
          if (btn) { btn.setAttribute('aria-checked', st.auto_buy ? 'true' : 'false'); btn.querySelector('.switch')?.classList.toggle('on', st.auto_buy); }
          st.loadingPlan = true; st.planError = '';
          invUpdateUsageDynamic();
          invUsageLoadPlan();
        }
        return;
      }
      if (e.target.closest('#invPurchaseUseStock')) {
        const st = S.ui.invPurchase;
        if (st && !st.busy) {
          st.use_stock = !st.use_stock;
          const btn = $('#invPurchaseUseStock');
          if (btn) { btn.setAttribute('aria-checked', st.use_stock ? 'true' : 'false'); btn.querySelector('.switch')?.classList.toggle('on', st.use_stock); }
          st.loadingPlan = true; st.planError = '';
          invUpdatePurchaseDynamic();
          invPurchaseLoadPlan();
        }
        return;
      }
      const chgConfirm = e.target.closest('[data-change-confirm]');
      if (chgConfirm) { doChangeAction('confirm', chgConfirm.dataset.changeConfirm); return; }
      const chgCancel = e.target.closest('[data-change-cancel]');
      if (chgCancel) { doChangeAction('cancel', chgCancel.dataset.changeCancel); return; }
      const chgUndo = e.target.closest('[data-change-undo]');
      if (chgUndo) { doChangeAction('undo', chgUndo.dataset.changeUndo); return; }
      const chgLocate = e.target.closest('[data-change-locate]');
      if (chgLocate) { locateChange(chgLocate.dataset.changeLocate); return; }
      const vio = e.target.closest('[data-vio-id]');
      if (vio) { focusViolationById(vio.dataset.vioId); return; }
      const fchip = e.target.closest('[data-bom-filter]');
      if (fchip) {
        S.ui.bomFilter = fchip.dataset.bomFilter;
        $$('[data-bom-filter]').forEach((b) => b.classList.toggle('active', b === fchip));
        renderBomTable();
        return;
      }
      const ref = e.target.closest('[data-select-des]');
      if (ref) {
        const des = ref.dataset.selectDes;
        if (S.view !== 'board') {
          setView('board');
          setTimeout(() => selectComponentByDes(des, { fly: true }), 160);
        } else {
          selectComponentByDes(des, { fly: true });
        }
        return;
      }
    });

    // 全局输入（BOM 搜索 + 库存搜索 / 数量 / 编辑）
    document.addEventListener('input', (e) => {
      const t = e.target;
      if (!t) return;
      if (t.id === 'bomSearch') {
        S.ui.bomQuery = t.value;
        renderBomTable();
      } else if (t.id === 'invSearch') {
        S.ui.invQuery = t.value;
        renderInvChecklistTable();
      } else if (t.id === 'invLedgerSearch') {
        S.ui.invLedgerQuery = t.value;
        renderInvLedgerTable();
      } else if (t.id === 'invUsageSets') {
        const st = S.ui.invUsage;
        if (st && !st.busy) { st.sets = t.value; st.planError = ''; invSchedulePlan('usage'); }
      } else if (t.id === 'invPurchaseSets') {
        const st = S.ui.invPurchase;
        if (st && !st.busy) { st.sets = t.value; st.planError = ''; invSchedulePlan('purchase'); }
      } else if (t.id === 'invEditStock' && S.ui.invEdit) {
        S.ui.invEdit.stock = t.value;
      } else if (t.id === 'invEditMoq' && S.ui.invEdit) {
        S.ui.invEdit.moq = t.value;
      } else if (t.id === 'invEditStep' && S.ui.invEdit) {
        S.ui.invEdit.step = t.value;
      } else if (t.id === 'constraintEditor') {
        const st = constraintState();
        st.text = t.value;
        updateConstraintMeta();
      } else if (t.id === 'constraintAiInput') {
        const st = constraintState();
        st.aiInstruction = t.value;
      }
    });

    // 全局 change（库存：文件选择 / 工作表 / 表头行 / 列映射）
    document.addEventListener('change', (e) => {
      const t = e.target;
      if (!t) return;
      if (t.id === 'invFileInput') {
        const f = t.files && t.files[0];
        if (f) invLoadFile(f);
        return;
      }
      const st = S.ui.invImport;
      if (!st || S.ui.modal?.type !== 'inv-import') return;
      if (t.id === 'invSheetSelect') {
        st.sheet = t.value;
        invRefreshImportPreview({ upload_id: st.upload_id, sheet: st.sheet, header_row: st.header_row });
      } else if (t.id === 'invHeaderRow') {
        let v = Math.round(Number(t.value));
        if (!isFinite(v)) v = 1;
        v = clamp(v, 1, Math.max(1, Number(st.nrows) || 1));
        st.header_row = v - 1;
        invRefreshImportPreview({ upload_id: st.upload_id, sheet: st.sheet, header_row: st.header_row });
      } else if (t.dataset && t.dataset.invMap) {
        const f = t.dataset.invMap;
        st.mapping[f] = t.value === '' ? null : Number(t.value);
        invUpdateImportMeta();
      }
    });

    // 双击：核对清单行打勾 / 台账行编辑
    document.addEventListener('dblclick', (e) => {
      if (e.target.closest('button, a, input, select')) return;
      const lnRow = e.target.closest('#invTableWrap tr[data-inv-row]');
      if (lnRow) {
        const no = Number(lnRow.dataset.invRow);
        const it = (invChecklist().items || []).find((x) => x.no === no);
        if (it && !S.ui.invBusy.toggle) invToggle(no, !it.checked);
        return;
      }
      const lgRow = e.target.closest('#invLedgerTableWrap tr[data-inv-ledger-row]');
      if (lgRow) invOpenEdit(Number(lgRow.dataset.invLedgerRow));
    });

    // 拖拽物料表到库存页或导入弹窗
    document.addEventListener('dragover', (e) => {
      const hasFiles = e.dataTransfer && Array.from(e.dataTransfer.types || []).includes('Files');
      if (!hasFiles) return;
      const openImport = S.ui.modal?.type === 'inv-import' && S.ui.invImport?.step === 'pick';
      const onInv = S.view === 'inventory' && !S.ui.modal;
      if (!openImport && !onInv) return;
      e.preventDefault();
      e.dataTransfer.dropEffect = 'copy';
      const drop = $('#invDropArea') || $('#invDropZone');
      if (drop) drop.classList.add('over');
    });
    document.addEventListener('dragleave', (e) => {
      const drop = $('#invDropArea') || $('#invDropZone');
      if (drop && !drop.contains(e.relatedTarget)) drop.classList.remove('over');
    });
    document.addEventListener('drop', (e) => {
      const hasFiles = e.dataTransfer && Array.from(e.dataTransfer.types || []).includes('Files');
      if (!hasFiles) return;
      const openImport = S.ui.modal?.type === 'inv-import' && S.ui.invImport?.step === 'pick';
      const onInv = S.view === 'inventory' && !S.ui.modal;
      if (!openImport && !onInv) return;
      e.preventDefault();
      const drop = $('#invDropArea') || $('#invDropZone');
      if (drop) drop.classList.remove('over');
      const files = e.dataTransfer.files;
      if (files && files.length) invLoadFile(files[0]);
    });

    // 键盘：Esc 关闭弹窗
    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape' && S.ui.modal) {
        if (S.ui.modal.type === 'settings') { if (!S.ui.sd?.saving) closeModal(); }
        else if (S.ui.modal.type === 'projects') { if (!S.ui.projectOpening) closeModal(); }
        else if ((S.ui.modal.type || '').startsWith('inv-')) invCloseModal();
        else closeModal();
      }
    });

    window.addEventListener('hashchange', () => {
      const h = (location.hash || '').replace(/^#\/?/, '');
      if (VIEWS.includes(h) && h !== S.view) setView(h);
    });
  }

  function bootError(err) {
    VIEWS.forEach((v) => $(`#view-${v}`)?.classList.toggle('active', v === 'overview'));
    const root = $('#overviewContent');
    if (root) {
      root.innerHTML = `<div class="page-inner"><div class="empty-panel" style="margin-top:70px;padding:46px 28px">
        <svg class="ic" style="width:34px;height:34px;color:var(--red)"><use href="#i-alert"/></svg>
        <strong style="font-size:15px">本地工作台连接失败</strong>
        <span>${esc(err && err.message ? err.message : String(err))}<br>请确认 PCB Copilot 后端（app.py）仍在运行，然后重新加载页面。</span>
        <button class="btn primary" type="button" onclick="location.reload()">重新加载</button>
      </div></div>`;
    }
  }

  async function boot() {
    bindGlobalEvents();
    S.viewer = new BoardViewer($('#pcbCanvas'), $('#canvasWrap'));
    S.viewer.onSelect = (des) => handleCanvasSelect(des);
    S.viewer.onViolation = (v, idx) => handleCanvasViolation(v, idx);
    S.viewer.onHover = (hover, pt) => handleCanvasHover(hover, pt);
    S.viewer.onViewChange = () => updateHudText();
    S.schViewer = new SchematicViewer($('#schCanvas'), $('#schWrap'));
    applyBoardMode();
    try {
      const data = await apiGet('/api/bootstrap');
      if (!data || !data.ok) throw new Error((data && data.error && data.error.message) || '初始化失败');
      S.app = data.app;
      S.settings = data.settings;
      S.providers = data.settings.providers || [];
      S.board.snapshot = data.board.snapshot;
      S.board.state = data.board.state || {};
      ensureNetColors(S.board.snapshot);
      S.jlc = { ...S.jlc, ...(data.jlc || {}) };
      if (!S.jlc.recent_projects) S.jlc.recent_projects = [];
      if (S.jlc.allow_ai_writes === undefined) S.jlc.allow_ai_writes = true;
      setChanges(data.changes || []);
      if (data.inventory) S.inventory = data.inventory;
      const aiBoxEl = $('#aiMessages');
      if (aiBoxEl) aiBoxEl.innerHTML = '<div id="chatList"></div>';
      S.viewer.state = S.board.state;
      S.viewer.setSnapshot(S.board.snapshot, { fit: false });
      const initHistory = data.ai_history && typeof data.ai_history === 'object' ? data.ai_history : null;
      const initChatKey = (initHistory && initHistory.project_key) || chatProjectKeyNow();
      S.ui.chatProjectKey = initChatKey;
      S.ui.chatLoadSeq += 1;
      if (initHistory && Array.isArray(initHistory.messages)) renderChatHistory(initHistory.messages, initChatKey);
      renderAllViews();
      updateTopbar();
      renderAiChrome();
      const hashView = (location.hash || '').replace(/^#\/?/, '');
      let initView = 'overview';
      if (VIEWS.includes(hashView)) initView = hashView;
      else {
        try { const v = localStorage.getItem('pcb_copilot_view'); if (VIEWS.includes(v)) initView = v; } catch (e) { /* ignore */ }
        if (initView === 'overview') { const sv = S.settings?.ui?.active_view; if (VIEWS.includes(sv)) initView = sv; }
      }
      // 首次进入：如果 URL 没有 hash 且没有历史记忆，优先总览；其余情况沿用记忆
      setView(initView, { save: false });
      refreshBalance();
      setInterval(() => { refreshBalance(); }, 300000);
      refreshJlc().catch(() => {});
      setInterval(() => { if (S.view === 'connect' && !S.ui.syncing && !S.ui.modal) refreshJlc().catch(() => {}); }, 15000);
    } catch (err) {
      bootError(err);
    }
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
  else boot();
})();