// Keep the full asset records: scanners, dispatch and offline work share them.
// The versioned wire representation shares field names across rows only.
const FORMAT = 'tt-scan-index-v1';
type AssetRecord = Record<string, any>;

function isRecord(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

function validAsset(value: unknown): value is AssetRecord {
  return isRecord(value) &&
    (typeof value.id === 'number' && Number.isSafeInteger(value.id) && value.id > 0 ||
     typeof value.id === 'string' && value.id.length > 0);
}

export function decodeScanIndex(payload: unknown): AssetRecord[] {
  const invalid = () => new Error('Invalid inventory scan index');
  // A new frontend can still scan against the previous backend during rollout.
  const legacy = Array.isArray(payload) ? payload :
    isRecord(payload) && !('format' in payload) && Array.isArray(payload.results) ? payload.results : null;
  if (legacy) {
    if (!legacy.every(validAsset)) throw invalid();
    return legacy;
  }
  if (!isRecord(payload) || payload.format !== FORMAT ||
      !Array.isArray(payload.shapes) || !Array.isArray(payload.rows) ||
      payload.count !== payload.rows.length) throw invalid();

  const shapes: string[][] = payload.shapes.map(shape => {
    if (!Array.isArray(shape) || !shape.every(key => typeof key === 'string' &&
        key !== '__proto__' && key !== 'constructor' && key !== 'prototype') ||
        new Set(shape).size !== shape.length || !shape.includes('id')) throw invalid();
    return shape;
  });
  return payload.rows.map(row => {
    if (!Array.isArray(row) || !Number.isSafeInteger(row[0]) || row[0] < 0 ||
        row[0] >= shapes.length) throw invalid();
    const keys = shapes[row[0]];
    if (row.length !== keys.length + 1) throw invalid();
    const asset = Object.fromEntries(keys.map((key, i) => [key, row[i + 1]]));
    if (!validAsset(asset)) throw invalid();
    return asset;
  });
}
