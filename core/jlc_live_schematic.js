// 在嘉立创 EDA 专业版编辑器内执行（只读）：读取当前原理图图页 DOCHEAD 源码 + 工程导出 .epro2
// 页面源码给出当前编辑的真实坐标/属性/文字；工程导出给出完整 SYMBOL / DEVICE / FOOTPRINT 图形库。
const PAGE_UUID = __PAGE_UUID__;

const safe = async (fn, fallback) => {
  try {
    const v = await fn();
    return v === undefined ? fallback : v;
  } catch (e) {
    return fallback;
  }
};

if (!PAGE_UUID) {
  throw new Error('缺少原理图图页 UUID');
}
const tabId = await safe(() => eda.dmt_EditorControl.openDocument(PAGE_UUID), null);
if (!tabId) {
  throw new Error('无法在编辑器中打开原理图图页。');
}
await safe(() => eda.dmt_EditorControl.waitForDocumentReady(tabId, 20000), undefined);
// 等编辑器把当前图页源码与工程导出数据刷新到稳定状态
await new Promise((r) => setTimeout(r, 220));

const source = await safe(() => eda.sys_FileManager.getDocumentSource(), '');
if (!source || typeof source !== 'string') {
  throw new Error('嘉立创未返回当前原理图页面源码（可能界面还未打开这张图页）。');
}

let exportFile = null;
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
    exportFile = {
      name: String(pf.name || ''),
      size: bytes.length,
      base64: chunks.join(''),
    };
  } catch (e) {
    exportFile = null;
  }
}

return {
  available: true,
  tab_id: tabId,
  source,
  project_file: exportFile,
  note: exportFile ? '' : '当前工程导出不可用（文件过大或接口失败），已降级为图元抓取。',
};