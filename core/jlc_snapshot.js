// 在嘉立创 EDA 专业版编辑器内执行：读取当前 PCB 的结构化快照。
// 返回原始 JLC 坐标系数据，由本地后端转换为屏幕坐标系（y 向下）。
// 注意：`eda` 由嘉立创 EDA 的 invoke 沙箱注入，不要用 globalThis.eda 覆盖。

const safe = async (fn, fallback) => {
  try {
    const v = await fn();
    return v === undefined ? fallback : v;
  } catch (e) {
    return fallback;
  }
};

const PREFERRED_PCB_UUID = "";

let project = await safe(() => eda.dmt_Project.getCurrentProjectInfo(), null);
let pcb = await safe(() => eda.dmt_Pcb.getCurrentPcbInfo(), null);
if (!pcb) {
  const list = await safe(() => eda.dmt_Pcb.getAllPcbsInfo(), []);
  pcb = (list || [])[0] || null;
}
if (PREFERRED_PCB_UUID) {
  const allPcbs = await safe(() => eda.dmt_Pcb.getAllPcbsInfo(), []);
  const chosen = (allPcbs || []).find((x) => String(x && x.uuid || '') === PREFERRED_PCB_UUID);
  if (chosen) pcb = chosen;
}
if (!pcb) {
  throw new Error('当前工程里没有找到 PCB 文档，请先在嘉立创 EDA 中打开或创建一块 PCB。');
}

const tabId = await eda.dmt_EditorControl.openDocument(pcb.uuid);
if (!tabId) {
  throw new Error('无法在编辑器中打开 PCB 文档。');
}
await eda.dmt_EditorControl.waitForDocumentReady(tabId, 20000);
const currentPcb = await safe(() => eda.dmt_Pcb.getCurrentPcbInfo(), null);
if (currentPcb) pcb = currentPcb;

const layers = await safe(() => eda.pcb_Layer.getAllLayers(), []);
const comps = await safe(() => eda.pcb_PrimitiveComponent.getAll(), []);
const pads = await safe(() => eda.pcb_PrimitivePad.getAll(), []);
const lines = await safe(() => eda.pcb_PrimitiveLine.getAll(), []);
const vias = await safe(() => eda.pcb_PrimitiveVia.getAll(), []);
const polys = await safe(() => eda.pcb_PrimitivePolyline.getAll(), []);
const pours = await safe(() => eda.pcb_PrimitivePour.getAll(), []);
const poured = await safe(() => eda.pcb_PrimitivePoured.getAll(), []);
// 实心填充铜皮（如接线端子 P1 的 +3.3V 铜皮）：不属于覆铜边框 Pour，必须单独采集
const fills = await safe(() => eda.pcb_PrimitiveFill.getAll(), []);
const arcs = await safe(() => eda.pcb_PrimitiveArc.getAll(), []);
const nets = await safe(() => eda.pcb_Net.getAllNets(), []);
const drc = await safe(() => eda.pcb_Drc.getDrcResult(), null);

// 新建的空白工程也可能还没有任何器件/走线：不再抛错，返回空数组让工作台显示空白板图。
const emptyBoard = !comps.length && !pads.length && !lines.length && !vias.length;

const MAX_TRACKS = 15000;

const fpName = (c) => {
  if (!c.footprint) return c.footprintName || '';
  if (typeof c.footprint === 'string') return c.footprint;
  return c.footprint.title || c.footprint.name || c.footprint.displayName || c.footprint.uuid || '';
};

// 器件真实封装包围盒（含丝印 / 焊盘等），用于分析视图按真实外形绘制连接器、芯片等器件主体。
// 嘉立创编辑器里的 bbox 已按当前旋转 / 所在层计算好，直接交给本地后端转换坐标。
const compBboxes = await Promise.all((comps || []).map((c) => safe(
  () => eda.pcb_Primitive.getPrimitivesBBox([c.primitiveId]),
  null,
)));

const outComponents = comps.map((c, i) => ({
  id: c.primitiveId,
  layer: c.layer,
  x: c.x,
  y: c.y,
  rotation: c.rotation ?? 0,
  designator: c.designator || '',
  name: c.name || '',
  footprint: fpName(c),
  footprintUuid: (c.footprint && c.footprint.uuid) || c.footprintUuid || '',
  bbox: compBboxes[i] || null,
  manufacturer: c.manufacturer || '',
  manufacturerId: c.manufacturerId || '',
  supplier: c.supplier || '',
  supplierId: c.supplierId || '',
  addIntoBom: c.addIntoBom !== false,
  otherProperty: c.otherProperty || {},
}));

const outPads = pads.map((p) => ({
  id: p.primitiveId,
  layer: p.layer,
  number: p.padNumber ?? p.number ?? '',
  x: p.x,
  y: p.y,
  rotation: p.rotation ?? 0,
  shape: p.pad ?? p.shape ?? null,
  net: p.net ?? '',
  hole: p.hole ?? null,
}));

const outTracks = lines.slice(0, MAX_TRACKS).map((l) => ({
  id: l.primitiveId,
  net: l.net ?? '',
  layer: l.layer,
  x1: l.x1 ?? l.startX ?? 0,
  y1: l.y1 ?? l.startY ?? 0,
  x2: l.x2 ?? l.endX ?? 0,
  y2: l.y2 ?? l.endY ?? 0,
  width: l.width ?? l.lineWidth ?? 10,
}));

const outVias = vias.map((v) => ({
  id: v.primitiveId,
  net: v.net ?? '',
  x: v.x,
  y: v.y,
  diameter: v.diameter ?? 24,
  hole: v.holeDiameter ?? 12,
}));

const outPolys = polys
  .filter((p) => p.layer === 11)
  .map((p) => ({ id: p.primitiveId, layer: p.layer, polygon: p.polygon || null }));

const outNets = nets.map((n) => ({
  name: n.net ?? n.name ?? '',
  color: n.color || null,
  length: Number.isFinite(n.length) ? n.length : null,
}));

// 铺铜：Pour 是铺铜边框（分铜区），Poured 是实际填充结果（可能拆成多块，并带避让孔洞）。
// 原样传回复合多边形，由本地后端统一解析 / 转为屏幕坐标。
const outPours = (pours || []).map((p) => ({
  id: p.primitiveId,
  net: p.net ?? '',
  layer: p.layer,
  name: p.pourName ?? '',
  priority: p.pourPriority ?? 0,
  fill_method: p.pourFillMethod ?? '',
  line_width: p.lineWidth ?? 0,
  preserve_silos: !!p.preserveSilos,
  complex_polygon: p.complexPolygon ?? null,
}));

const outPoured = (poured || []).map((p) => ({
  id: p.primitiveId,
  pour_id: p.pourPrimitiveId ?? '',
  layer: p.layer,
  fills: (p.pourFills || []).map((f) => ({
    id: f.id ?? '',
    fill: f.fill !== false,
    line_width: f.lineWidth ?? 0,
    path: f.path ?? null,
  })),
}));

// 实心填充铜皮原始数据：complexPolygon 与覆铜边框同量纲，由后端统一转换坐标 / 计算面积
const outFills = (fills || []).map((f) => ({
  id: f.primitiveId,
  layer: f.layer,
  net: f.net ?? '',
  fill_mode: f.fillMode ?? null,
  line_width: f.lineWidth ?? 0,
  complex_polygon: f.complexPolygon ?? null,
}));

const simplifyLayer = (l) => ({
  id: l.id ?? l.layerId,
  name: l.name || '',
  title: l.title || '',
  type: l.type || '',
  layerType: l.layerType || '',
  color: l.color || '',
  visible: l.visible ?? true,
  layerStatus: l.layerStatus ?? null,
});

return {
  empty: emptyBoard,
  project: {
    uuid: project ? (project.uuid || '') : '',
    name: project ? (project.friendlyName || project.name || project.title || '未命名工程') : '未命名工程',
    description: project ? (project.description || '') : '',
  },
  pcb: {
    uuid: pcb.uuid || '',
    name: pcb.name || '',
    board: pcb.parentBoardName || pcb.boardName || '',
  },
  layers: (layers || []).map(simplifyLayer),
  components: outComponents,
  pads: outPads,
  tracks: outTracks,
  tracks_total: lines.length,
  vias: outVias,
  polylines: outPolys,
  pours: outPours,
  poured: outPoured,
  fills: outFills,
  poured_count: (poured || []).length,
  fills_count: (fills || []).length,
  arc_count: (arcs || []).length,
  nets: outNets,
  drc: drc || null,
  tab_id: tabId,
};