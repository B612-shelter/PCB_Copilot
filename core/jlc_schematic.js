// 在嘉立创 EDA 专业版编辑器内执行：读取指定原理图图页的图元（只读，兼容 BETA 接口）。
const PAGE_UUID = __PAGE_UUID__;

const safe = async (fn, fallback) => {
  try {
    const v = await fn();
    return v === undefined ? fallback : v;
  } catch (e) {
    return fallback;
  }
};
const call = (obj, name, fallback = undefined) => {
  try {
    if (obj && typeof obj[name] === 'function') {
      const v = obj[name]();
      return v === undefined ? fallback : v;
    }
  } catch (e) {}
  return fallback;
};
const state = (obj, name, fallback = undefined) => {
  if (!obj) return fallback;
  const fn = 'getState_' + name;
  if (typeof obj[fn] === 'function') {
    try {
      const v = obj[fn]();
      if (v !== undefined && v !== null) return v;
    } catch (e) {}
  }
  const direct = obj[name];
  if (direct !== undefined && direct !== null) return direct;
  const lower = name.charAt(0).toLowerCase() + name.slice(1);
  if (obj[lower] !== undefined && obj[lower] !== null) return obj[lower];
  return fallback;
};

if (!PAGE_UUID) {
  throw new Error('缺少原理图图页 UUID');
}
const tabId = await safe(() => eda.dmt_EditorControl.openDocument(PAGE_UUID), null);
if (!tabId) {
  throw new Error('无法在编辑器中打开原理图图页。');
}
await safe(() => eda.dmt_EditorControl.waitForDocumentReady(tabId, 20000), undefined);

const getAll = async (api, ...args) => {
  return await safe(() => api.getAll(...args), []);
};

const compsRaw = await getAll(eda.sch_PrimitiveComponent, undefined, false);
const wiresRaw = await getAll(eda.sch_PrimitiveWire);
const textsRaw = await getAll(eda.sch_PrimitiveText);
const rectsRaw = await getAll(eda.sch_PrimitiveRectangle);
const circlesRaw = await getAll(eda.sch_PrimitiveCircle);
const polysRaw = await getAll(eda.sch_PrimitivePolygon);
const arcsRaw = await getAll(eda.sch_PrimitiveArc);

const num = (v, d = 0) => (typeof v === 'number' && Number.isFinite(v) ? v : (Number.isFinite(Number(v)) ? Number(v) : d));

const wires = [];
const flattenNums = (v, out = []) => {
  if (Array.isArray(v)) {
    for (const item of v) flattenNums(item, out);
  } else if (typeof v === 'number' || (typeof v === 'string' && v.trim() !== '' && Number.isFinite(Number(v)))) {
    out.push(num(v));
  }
  return out;
};
for (const w of wiresRaw || []) {
  let line = state(w, 'Line', null);
  if (typeof line === 'string') {
    try { line = JSON.parse(line); } catch (e) { line = null; }
  }
  // 嘉立创原理图导线 Line 是扁平坐标数组 [x1,y1,x2,y2,...]（也可能是分段嵌套）
  const flat = flattenNums(line, []);
  const net = String(state(w, 'Net', '') || '');
  wires.push({ points: flat, net });
}

const components = [];
for (const c of compsRaw || []) {
  const cid = String(state(c, 'PrimitiveId', '') || '');
  const cx = num(state(c, 'X', 0));
  const cy = num(state(c, 'Y', 0));
  const comp = {
    id: cid,
    designator: String(state(c, 'Designator', '') || ''),
    name: String(state(c, 'Name', '') || ''),
    value: String(state(c, 'Value', '') || ''),
    x: cx,
    y: cy,
    rotation: num(state(c, 'Rotation', 0)),
    mirror: !!state(c, 'Mirror', false),
    pins: [],
  };
  const pins = await safe(() => eda.sch_PrimitiveComponent.getAllPinsByPrimitiveId(cid), []);
  for (const p of pins || []) {
    const px = state(p, 'X', undefined);
    const py = state(p, 'Y', undefined);
    if (px === undefined || py === undefined) continue;
    comp.pins.push({
      x: num(px), y: num(py),
      rotation: num(state(p, 'Rotation', 0)),
      length: num(state(p, 'PinLength', 8)),
      number: String(state(p, 'PinNumber', '') || ''),
      name: String(state(p, 'PinName', '') || ''),
    });
  }
  components.push(comp);
}

const texts = [];
for (const t of textsRaw || []) {
  const content = String(state(t, 'Content', '') || '').trim();
  if (!content) continue;
  const rotation = num(state(t, 'Rotation', 0));
  texts.push({
    x: num(state(t, 'X', 0)), y: num(state(t, 'Y', 0)),
    text: content, size: num(state(t, 'FontSize', 8), 8),
    rotation: rotation > 6.29 ? rotation * 180 / Math.PI : rotation,
    color: String(state(t, 'TextColor', '#cbd5e1') || '#cbd5e1'),
    kind: 'text',
  });
}

const shapes = [];
for (const r of rectsRaw || []) {
  const x = num(state(r, 'TopLeftX', 0));
  const y = num(state(r, 'TopLeftY', 0));
  const w = num(state(r, 'Width', 0));
  const h = num(state(r, 'Height', 0));
  if (w || h) shapes.push({ type: 'rect', x1: x, y1: y, x2: x + w, y2: y + h, stroke: '#9fb0c7', width: 1.4, fill: null });
}
for (const c of circlesRaw || []) {
  shapes.push({ type: 'circle', cx: num(state(c, 'CenterX', 0)), cy: num(state(c, 'CenterY', 0)), r: Math.abs(num(state(c, 'Radius', 0))), stroke: '#9fb0c7', width: 1.4, fill: null });
}
for (const p of polysRaw || []) {
  let line = state(p, 'Line', []);
  if (typeof line === 'string') { try { line = JSON.parse(line); } catch (e) { line = []; } }
  const pts = [];
  if (Array.isArray(line)) {
    for (const q of line) {
      if (Array.isArray(q) && q.length >= 2 && typeof q[0] === 'number') pts.push([num(q[0]), num(q[1])]);
      else if (Array.isArray(q) && q.length >= 2 && Array.isArray(q[0])) pts.push([num(q[0][0]), num(q[0][1])]);
    }
  }
  if (pts.length >= 2) shapes.push({ type: 'poly', points: pts, closed: false, stroke: '#9fb0c7', width: 1.4, fill: null });
}

return {
  available: true,
  tab_id: tabId,
  wires,
  components,
  texts,
  shapes,
  note: '',
};