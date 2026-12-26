// 在嘉立创 EDA 专业版编辑器内执行：读取当前工程的全部 PCB / 原理图 / 图页清单（只读）。
const safe = async (fn, fallback) => {
  try {
    const v = await fn();
    return v === undefined ? fallback : v;
  } catch (e) {
    return fallback;
  }
};

const project = await safe(() => eda.dmt_Project.getCurrentProjectInfo(), null);
const pcbsRaw = await safe(() => eda.dmt_Pcb.getAllPcbsInfo(), []);
const schematicsRaw = await safe(() => eda.dmt_Schematic.getAllSchematicsInfo(), []);
const pagesRaw = await safe(() => eda.dmt_Schematic.getAllSchematicPagesInfo(), []);

const pick = (o, keys, fallback = '') => {
  if (!o) return fallback;
  for (const k of keys) {
    if (o[k] !== undefined && o[k] !== null && o[k] !== '') return o[k];
  }
  return fallback;
};

const pcbs = (pcbsRaw || []).map((p) => ({
  uuid: String(pick(p, ['uuid', 'id'], '')),
  name: String(pick(p, ['name', 'title'], 'PCB')),
  title: String(pick(p, ['name', 'title'], 'PCB')),
  board: String(pick(p, ['parentBoardName', 'boardName', 'board', 'parentName'], '')),
}));

const pages = (pagesRaw || []).map((p) => ({
  uuid: String(pick(p, ['uuid', 'id'], '')),
  title: String(pick(p, ['name', 'title', 'displayName'], '图页')),
  name: String(pick(p, ['name', 'title', 'displayName'], '图页')),
  schematic_uuid: String(pick(p, ['schematicUuid', 'schematic_uuid', 'parentSchematicUuid', 'parentUuid'], '')),
  schematic_name: String(pick(p, ['schematicName', 'schematic_name', 'parentSchematicName'], '')),
  index: Number(pick(p, ['zIndex', 'index', 'sort', 'order'], 0)) || 0,
}));

const schematics = (schematicsRaw || []).map((s) => ({
  uuid: String(pick(s, ['uuid', 'id'], '')),
  name: String(pick(s, ['name', 'title', 'displayName'], '原理图')),
  board: String(pick(s, ['parentBoardName', 'boardName', 'board'], '')),
}));

return {
  project: {
    uuid: project ? String(project.uuid || '') : '',
    name: project ? String(project.friendlyName || project.name || project.title || '未命名工程') : '未命名工程',
  },
  pcbs,
  schematics,
  pages,
};