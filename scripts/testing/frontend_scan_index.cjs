const assert = require('node:assert/strict'), fs = require('node:fs'), path = require('node:path');
const root = path.resolve(__dirname, '../..'), ts = require(path.join(root, 'frontend/node_modules/typescript'));
const out = {};
new Function('exports', ts.transpileModule(fs.readFileSync(path.join(root, 'frontend/state/scanIndex.ts'), 'utf8'),
  {compilerOptions: {module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022}}).outputText)(out);
const {decodeScanIndex} = out;

const records = [
  {id: 1, sku: 'KIT', qr_code: 'qr-1', barcode: 'rfid-1', quantity: 0, is_temporary: false,
   sub_assets: [{id: 2, serial_number: 'SER-2'}], led_case: null, deployment_history: []},
  {id: 2, sku: 'PANEL', serial_number: 'SER-2', subrental_company_name: 'Supplier', quantity: 1,
   led_panel_origin: {case_asset_id: 3, slot: 1}, deployment_history: [{name: 'Event', date: null}]},
  {id: 3, sku: 'CASE', led_case: {panel_ids: [2]}, description: '', parent_asset: null},
];
const shapes = records.map(Object.keys), rows = records.map((r, i) => [i, ...Object.values(r)]);
const packed = {format: 'tt-scan-index-v1', count: records.length, shapes, rows};
assert.deepEqual(decodeScanIndex(packed), records);
assert.deepEqual(decodeScanIndex(records), records);
assert.deepEqual(decodeScanIndex({results: records}), records);
assert.deepEqual(decodeScanIndex({format: packed.format, count: 0, shapes: [], rows: []}), []);
assert.deepEqual(decodeScanIndex([]), []);
assert.equal(Object.hasOwn(decodeScanIndex(packed)[0], 'subrental_company_name'), false);
for (const bad of [
  undefined, {}, {results: null}, [{}], {format: 'wrong', results: records},
  {...packed, count: 2}, {...packed, rows: [[99], rows[1], rows[2]]},
  {...packed, rows: [[0], rows[1], rows[2]]},
  {...packed, rows: [[0, null, ...rows[0].slice(2)], rows[1], rows[2]]},
  {...packed, shapes: [['id', 'id'], shapes[1], shapes[2]]},
  {...packed, shapes: [['id', '__proto__'], shapes[1], shapes[2]]},
]) assert.throws(() => decodeScanIndex(bad), /Invalid inventory scan index/);

const scan = {};
new Function('exports', ts.transpileModule(fs.readFileSync(path.join(root, 'frontend/state/scanIdentity.ts'), 'utf8'),
  {compilerOptions: {module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022}}).outputText)(scan);
const map = rows => rows.map(a => ({...a, id: String(a.id), qrCode: a.qr_code, serialNumber: a.serial_number}));
for (const value of ['QR: qr-1', 'rfid-1', 'SERIAL: SER-2', 'CASE', 'unknown']) {
  assert.deepEqual(scan.resolveScan(value, map(decodeScanIndex(packed))), scan.resolveScan(value, map(records)));
}
console.log('Scan index: lossless nested and optional fields, legacy rollout compatibility, empty index, and malformed payload rejection passed.');
