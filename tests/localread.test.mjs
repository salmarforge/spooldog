// Files opened from the device, without the server: node --test tests/localread.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import { readModel } from '../app/static/js/viewer/local-worker.js';

const text = (s) => new TextEncoder().encode(s);

// A zip with stored entries; zip64 writes every size and place in the extra field, as some CAD programs do.
function zip(files, zip64) {
  const parts = [];
  const central = [];
  let at = 0;
  for (const [name, body] of Object.entries(files)) {
    const n = text(name), b = text(body);
    const local = new DataView(new ArrayBuffer(30));
    local.setUint32(0, 0x04034b50, true);
    local.setUint16(26, n.length, true);
    const extra = new DataView(new ArrayBuffer(zip64 ? 28 : 0));
    const head = new DataView(new ArrayBuffer(46));
    head.setUint32(0, 0x02014b50, true);
    head.setUint16(28, n.length, true);
    head.setUint16(30, extra.byteLength, true);
    [[20, b.length], [24, b.length], [42, at]].forEach(([o, v]) => head.setUint32(o, zip64 ? 0xffffffff : v, true));
    if (zip64) {
      extra.setUint16(0, 1, true);
      extra.setUint16(2, 24, true);
      [b.length, b.length, at].forEach((v, i) => extra.setBigUint64(4 + i * 8, BigInt(v), true));
    }
    parts.push(new Uint8Array(local.buffer), n, b);
    at += 30 + n.length + b.length;
    central.push(new Uint8Array(head.buffer), n, new Uint8Array(extra.buffer));
  }
  const end = new DataView(new ArrayBuffer(22));
  end.setUint32(0, 0x06054b50, true);
  end.setUint16(10, Object.keys(files).length, true);
  end.setUint32(16, at, true);
  return new Blob([...parts, ...central, end.buffer]).arrayBuffer();
}

const mesh = '<mesh><vertices><vertex x="0" y="0" z="0"/><vertex x="9" y="0" z="0"/><vertex x="0" y="9" z="0"/></vertices>'
  + '<triangles><triangle v1="0" v2="1" v3="2"/></triangles></mesh>';
const model = `<model unit="millimeter"><resources><object id="1">${mesh}</object><object id="2">${mesh}</object>`
  + '<object id="3"><components><component objectid="1"/><component objectid="2"/></components></object></resources>'
  + '<build><item objectid="3"/></build></model>';

test('a 3MF opens, also when its zip uses zip64 for everything', async () => {
  for (const zip64 of [false, true]) {
    assert.equal((await readModel(await zip({ '3D/3dmodel.model': model }, zip64), 'a.3mf')).n, 2);
  }
});

test('modifiers and support shapes of a project are not shown as the model', async () => {
  const settings = '<config><object id="3"><metadata key="name" value="x"/><part id="1" subtype="normal_part"/>'
    + '<part id="2" subtype="modifier_part"/></object></config>';
  const buf = await zip({ '3D/3dmodel.model': model, 'Metadata/model_settings.config': settings });
  assert.equal((await readModel(buf, 'a.3mf')).n, 1);
});

test('an STL with a wrong count in its header opens by its size', async () => {
  for (const [count, faces] of [[2, 2], [0, 2], [99, 2]]) {
    const dv = new DataView(new ArrayBuffer(84 + faces * 50));
    dv.setUint32(80, count, true);
    dv.setFloat32(84 + 24, 9, true);
    assert.equal((await readModel(dv.buffer, 'a.stl')).n, 2);
  }
  const dv = new DataView(new ArrayBuffer(84 + 3 * 50));
  dv.setUint32(80, 3, true);
  dv.setFloat32(84 + 12, NaN, true);
  assert.equal((await readModel(dv.buffer, 'a.stl')).n, 2);      // a broken face is left out
  await assert.rejects(readModel(new ArrayBuffer(90), 'a.stl'), /damaged/);
});
