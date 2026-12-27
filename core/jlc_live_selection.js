// 读取嘉立创 EDA 专业版当前活动文档与 PCB 选中对象（只读）。
// 重要：不调用 openDocument / 不切换用户当前标签页，只读取当前焦点 PCB 的选中图元。
const safeCall = async (fn, fallback) => {
  try {
    const v = await fn();
    return v === undefined || v === null ? fallback : v;
  } catch (e) {
    return fallback;
  }
};

let doc = await safeCall(() => eda.dmt_SelectControl.getCurrentDocumentInfo(), undefined);
let docType = doc && doc.documentType !== undefined && doc.documentType !== null ? Number(doc.documentType) : null;

// EDMT_EditorDocumentType.PCB = 3
if (docType !== null && docType !== 3) {
  return {
    available: false,
    reason: 'active_document_not_pcb',
    active_document_type: docType,
    active_document_uuid: (doc && doc.uuid) || '',
    pcb_uuid: '',
    pcb_name: '',
    primitives: [],
  };
}

let pcb = await safeCall(() => eda.dmt_Pcb.getCurrentPcbInfo(), null);
if (!pcb && docType === null) {
  // 旧版本若不支持 getCurrentDocumentInfo，仍尝试从 PCB 焦点信息与选择控制读取
  pcb = await safeCall(() => eda.dmt_Pcb.getCurrentPcbInfo(), null);
}

const rawItems = await safeCall(() => eda.pcb_SelectControl.getAllSelectedPrimitives(), []);
const primitives = (Array.isArray(rawItems) ? rawItems : []).map((o) => {
  if (!o || typeof o !== 'object') return null;
  const out = {};
  for (const k of ['primitiveType', 'primitiveId', 'designator', 'padNumber', 'number', 'net', 'layer', 'rotation', 'shape']) {
    const v = o[k];
    if (v !== undefined && v !== null && typeof v !== 'object') out[k] = v;
  }
  for (const k of ['x', 'y', 'x1', 'y1', 'x2', 'y2', 'startX', 'startY', 'endX', 'endY', 'cx', 'cy', 'width', 'lineWidth', 'diameter', 'holeDiameter', 'hole', 'innerDiameter', 'outerDiameter']) {
    const v = o[k];
    if (typeof v === 'number' && Number.isFinite(v)) out[k] = v;
  }
  if (Array.isArray(o.pads)) out.pad_count = o.pads.length;
  if (Array.isArray(o.pins)) out.pin_count = o.pins.length;
  if (!out.primitiveType) out.primitiveType = 'Unknown';
  return out;
}).filter(Boolean);

const activeUuid = (pcb && (pcb.uuid || pcb.pcbUuid || pcb.id)) || '';
const snapPcbUuid = '';
return {
  available: true,
  reason: '',
  active_document_type: docType,
  active_document_uuid: (doc && doc.uuid) || '',
  pcb_uuid: String(activeUuid || snapPcbUuid || ''),
  pcb_name: (pcb && (pcb.name || pcb.title || pcb.pcbName)) || '',
  primitives,
};