// Synthetic, texture-optional octahedron with three morphs. No user model.
const zlib = require("node:zlib");

function png() {
  const chunk = (key, value) => {
    const out = Buffer.alloc(value.length + 12);
    out.writeUInt32BE(value.length);
    out.write(key, 4);
    value.copy(out, 8);
    // Chromium's embedded Node can predate zlib.crc32.
    let crc = 0xffffffff;
    for (const byte of out.subarray(4, -4)) {
      crc ^= byte;
      for (let bit = 0; bit < 8; bit++) crc = (crc >>> 1) ^ ((crc & 1) ? 0xedb88320 : 0);
    }
    out.writeUInt32BE((crc ^ 0xffffffff) >>> 0, out.length - 4);
    return out;
  };
  const header = Buffer.alloc(13);
  header.writeUInt32BE(1, 0);
  header.writeUInt32BE(1, 4);
  header[8] = 8;
  header[9] = 6;
  return Buffer.concat([
    Buffer.from("89504e470d0a1a0a", "hex"), chunk("IHDR", header),
    chunk("IDAT", zlib.deflateSync(Buffer.from([0, 100, 240, 220, 255]))), chunk("IEND", Buffer.alloc(0))
  ]);
}

function model({ vrm, texture = false, edit = () => {} } = {}) {
  const doc = {
    asset: { version: "2.0" }, scene: 0, scenes: [{ nodes: [0] }], nodes: [{ mesh: 0 }],
    buffers: [], bufferViews: [], accessors: [], meshes: [], extensionsUsed: ["KHR_materials_unlit"],
    materials: [{ doubleSided: true, pbrMetallicRoughness: { baseColorFactor: [.3, .6, .95, 1] },
      extensions: { KHR_materials_unlit: {} } }]
  };
  const parts = [];
  let cursor = 0;
  function view(bytes) {
    const id = doc.bufferViews.length;
    doc.bufferViews.push({ buffer: 0, byteOffset: cursor, byteLength: bytes.length });
    parts.push(bytes);
    cursor += bytes.length;
    if (cursor % 4) {
      parts.push(Buffer.alloc(4 - cursor % 4));
      cursor += 4 - cursor % 4;
    }
    return id;
  }
  function data(type, array, metadata = {}) {
    const values = new Float32Array(array);
    const id = doc.accessors.length;
    const stride = { SCALAR: 1, VEC2: 2, VEC3: 3, VEC4: 4 }[type];
    doc.accessors.push({ bufferView: view(Buffer.from(values.buffer)), type, componentType: 5126,
      count: values.length / stride, ...metadata });
    return id;
  }
  const ring = [[-.6, 0, 0], [0, 0, .6], [.6, 0, 0], [0, 0, -.6]];
  const points = [];
  for (let i = 0; i < 4; i++) {
    const a = ring[i], b = ring[(i + 1) % 4];
    points.push([0, .8, 0], a, b, [0, -.8, 0], b, a);
  }
  const positions = data("VEC3", points.flat(), { min: [-.6, -.8, -.6], max: [.6, .8, .6] });
  const attrs = { POSITION: positions };
  const morphs = [0, 1, 2].map(index => {
    const deltas = points.flatMap(([x, y]) =>
      index === 0 ? [0, y < 0 ? -.12 : 0, 0] : index === 1 ? [0, y > 0 ? -.28 : 0, 0] : [x * .17, 0, 0]);
    return { POSITION: data("VEC3", deltas, { min: [-.2, -.3, 0], max: [.2, .1, 0] }) };
  });
  doc.meshes.push({ primitives: [{ attributes: attrs, material: 0, targets: morphs }],
    weights: [0, 0, 0], extras: { targetNames: ["jawOpen", "eyeBlinkLeft", "happy"] } });
  if (texture) {
    attrs.TEXCOORD_0 = data("VEC2", points.flatMap(([x, y]) => [x * .5 + .5, y * .5 + .5]));
    doc.images = [{ mimeType: "image/png", bufferView: view(png()) }];
    doc.textures = [{ source: 0 }];
    doc.materials[0].pbrMetallicRoughness.baseColorTexture = { index: 0 };
  }
  if (vrm !== undefined) {
    const bones = {};
    function bone(name, parent, x, y, z = 0) {
      const node = doc.nodes.length;
      bones[name] = { node };
      doc.nodes.push({ name, translation: [x, y, z] });
      if (parent) (doc.nodes[bones[parent].node].children ??= []).push(node);
      else doc.scenes[0].nodes.push(node);
    }
    bone("hips", null, 0, 0);
    bone("spine", "hips", 0, .23);
    bone("head", "spine", 0, .39);
    for (const [side, sign] of [["left", 1], ["right", -1]]) {
      bone(side + "UpperLeg", "hips", .1 * sign, -.08);
      bone(side + "LowerLeg", side + "UpperLeg", 0, -.3);
      bone(side + "Foot", side + "LowerLeg", 0, -.3, .06);
      bone(side + "UpperArm", "spine", .2 * sign, .24);
      bone(side + "LowerArm", side + "UpperArm", .24 * sign, 0);
      bone(side + "Hand", side + "LowerArm", .2 * sign, 0);
    }
    if (vrm === 1) {
      doc.extensionsUsed.push("VRMC_vrm");
      const preset = Object.fromEntries(["aa", "blink", "happy"].map((key, index) =>
        [key, { morphTargetBinds: [{ node: 0, index, weight: 1 }] }]));
      doc.extensions = { VRMC_vrm: {
        specVersion: "1.0", meta: { name: "synthetic", authors: ["test"], licenseUrl: "https://vrm.dev/licenses/1.0/" },
        humanoid: { humanBones: bones }, expressions: { preset }
      } };
    } else {
      doc.extensionsUsed.push("VRM");
      doc.extensions = { VRM: {
        specVersion: "0.0", meta: { title: "synthetic", author: "test", licenseName: "Other" },
        humanoid: { humanBones: Object.entries(bones).map(([bone, { node }]) => ({ bone, node })) },
        blendShapeMaster: { blendShapeGroups: ["a", "blink", "joy"].map((presetName, index) =>
          ({ presetName, name: presetName, binds: [{ mesh: 0, index, weight: 100 }] })) }
      } };
    }
  } else {
    const input = data("SCALAR", [0, .5, 1], { min: [0], max: [1] });
    const animation = (name, x) => ({
      name, samplers: [{ input, output: data("VEC3", [0, 0, 0, x, .05, 0, 0, 0, 0]) }],
      channels: [{ sampler: 0, target: { node: 0, path: "translation" } }]
    });
    doc.animations = [animation("Idle", 0), animation("Wave", .23)];
  }
  doc.buffers.push({ byteLength: cursor });
  edit(doc);
  const json = Buffer.from(JSON.stringify(doc));
  const padding = Buffer.alloc((4 - json.length % 4) % 4, 32);
  const header = Buffer.alloc(20);
  header.write("glTF");
  header.writeUInt32LE(2, 4);
  header.writeUInt32LE(28 + json.length + padding.length + cursor, 8);
  header.writeUInt32LE(json.length + padding.length, 12);
  header.write("JSON", 16);
  const bin = Buffer.alloc(8);
  bin.writeUInt32LE(cursor);
  bin.writeUInt32LE(0x004e4942, 4);
  return Buffer.concat([header, json, padding, bin, ...parts]);
}
module.exports = { model };
