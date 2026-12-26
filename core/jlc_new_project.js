// 在嘉立创 EDA 专业版编辑器内执行：新建同名工程、打开它，并等待默认 Board1/Schematic1/PCB1 生成。
// 只创建空白工程；若编辑器没有自动生成 Board1，才显式调用 dmt_Board.createBoard()。
const PROJECT_NAME = __PROJECT_NAME__;
const PROJECT_DESC = __PROJECT_DESC__;

const safe = async (fn, fallback) => {
  try {
    const v = await fn();
    return v === undefined ? fallback : v;
  } catch (e) {
    return fallback;
  }
};
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// 切换工程前尽量保存当前打开的文档（部分接口是 BETA，失败忽略）
try { if (eda.pcb_Document && typeof eda.pcb_Document.save === 'function') await eda.pcb_Document.save(); } catch (e) {}
try { if (eda.sch_Document && typeof eda.sch_Document.save === 'function') await eda.sch_Document.save(); } catch (e) {}

const out = { ok: false, project_uuid: '', opened: false, ready: false, explicit_board: false, board: null, boards: [] };
const prev = await safe(() => eda.dmt_Project.getCurrentProjectInfo(), null);
if (prev && prev.uuid) out.previous = { uuid: prev.uuid, name: prev.friendlyName || prev.name || '' };

let uuid = '';
try {
  uuid = await eda.dmt_Project.createProject(PROJECT_NAME, undefined, undefined, undefined, PROJECT_DESC || undefined);
} catch (e) {
  throw new Error('嘉立创新建工程失败：' + (e && e.message ? e.message : String(e)));
}
if (!uuid || typeof uuid !== 'string') {
  throw new Error('嘉立创未返回新工程 UUID（新建工程接口可能受限）。');
}
out.project_uuid = uuid;

const opened = await safe(() => eda.dmt_Project.openProject(uuid), false);
if (!opened) {
  out.error = '嘉立创工程已创建，但自动打开失败（可能当前工程有未保存修改或编辑器忙）。';
  return out;
}
out.opened = true;
out.ready = !!(await safe(() => eda.dmt_Project.waitForReady(uuid, 30000), false));

// 新建工程后嘉立创会在后台异步生成默认 Board1 / Schematic1 / PCB1，先等它出现，避免重复 createBoard()
let boards = [];
for (let i = 0; i < 18; i++) {
  await sleep(500);
  boards = await safe(() => eda.dmt_Board.getAllBoardsInfo(), []) || [];
  if (Array.isArray(boards) && boards.length > 0) break;
}
if (!Array.isArray(boards) || boards.length === 0) {
  out.explicit_board = true;
  await safe(() => eda.dmt_Board.createBoard(), null);
  await sleep(1600);
  boards = await safe(() => eda.dmt_Board.getAllBoardsInfo(), []) || [];
}

const info = await safe(() => eda.dmt_Project.getCurrentProjectInfo(), null);
out.project = info && info.uuid
  ? { uuid: info.uuid, friendlyName: info.friendlyName || '', name: info.name || '' }
  : { uuid, friendlyName: PROJECT_NAME, name: PROJECT_NAME };
out.boards = (Array.isArray(boards) ? boards : []).map((b) => ({
  name: b.name || '',
  uuid: b.uuid || '',
  schematic: b.schematic ? {
    uuid: b.schematic.uuid || '',
    name: b.schematic.name || '',
    page_uuid: (b.schematic.page && b.schematic.page[0] && b.schematic.page[0].uuid) || '',
  } : null,
  pcb: b.pcb ? { uuid: b.pcb.uuid || '', name: b.pcb.name || '' } : null,
}));
const b0 = out.boards[0] || null;
if (b0) {
  out.board = {
    name: b0.name,
    pcb_uuid: (b0.pcb && b0.pcb.uuid) || '',
    pcb_name: (b0.pcb && b0.pcb.name) || '',
    schematic_uuid: (b0.schematic && b0.schematic.uuid) || '',
    schematic_name: (b0.schematic && b0.schematic.name) || '',
    page_uuid: (b0.schematic && b0.schematic.page_uuid) || '',
  };
  if (out.board.page_uuid) {
    await safe(() => eda.dmt_EditorControl.openDocument(out.board.page_uuid), null);
    await sleep(500);
  }
}

// 导出空白工程备份（.epro2），供本地工程目录留存；失败不影响新建工程
const pf = await safe(() => eda.sys_FileManager.getProjectFile(), null);
const MAX_EXPORT_BYTES = 16 * 1024 * 1024;
if (pf && typeof pf.arrayBuffer === 'function' && Number(pf.size || 0) > 0 && Number(pf.size || 0) <= MAX_EXPORT_BYTES) {
  try {
    const buf = await pf.arrayBuffer();
    const bytes = new Uint8Array(buf);
    const chunks = [];
    const CHUNK = 0x7FE0; // 32736 bytes = 3 * 10912：按 3 字节整数倍分块，拼接后的 base64 不会在块边界错位
    for (let i = 0; i < bytes.length; i += CHUNK) {
      let s = '';
      const end = Math.min(bytes.length, i + CHUNK);
      for (let j = i; j < end; j++) s += String.fromCharCode(bytes[j]);
      chunks.push(btoa(s));
    }
    out.export_file = { name: String(pf.name || ''), size: bytes.length, base64: chunks.join('') };
  } catch (e) {
    out.export_file = null;
  }
}

out.ok = true;
return out;