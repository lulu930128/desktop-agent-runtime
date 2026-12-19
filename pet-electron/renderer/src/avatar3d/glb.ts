// Accept only self-contained binary glTF. Do this before a loader can issue a
// request, expand a sparse accessor, or allocate an oversized texture.
const MAX_FILE = 96 * 1024 * 1024;
function requireCondition(ok: unknown): asserts ok {
  if (!ok) throw new Error("invalid-avatar");
}

function inRange(value: unknown, limit: number): value is number {
  return Number.isSafeInteger(value) && Number(value) >= 0 && Number(value) < limit;
}

type ImageSize = { width: number; height: number };

function dimensions(bytes: DataView, mime: string): ImageSize {
  if (mime === "image/png" && bytes.getUint32(0) === 0x89504e47 &&
      bytes.getUint32(4) === 0x0d0a1a0a && bytes.getUint32(12) === 0x49484452) {
    return { width: bytes.getUint32(16), height: bytes.getUint32(20) };
  }
  if (mime === "image/jpeg" && bytes.getUint16(0) === 0xffd8) {
    let cursor = 2;
    while (cursor + 9 <= bytes.byteLength && bytes.getUint8(cursor) === 0xff) {
      const marker = bytes.getUint8(cursor + 1);
      if (marker === 0xff) { cursor++; continue; }
      if (marker >= 0xc0 && marker <= 0xcf && ![0xc4, 0xc8, 0xcc].includes(marker)) {
        return { width: bytes.getUint16(cursor + 7), height: bytes.getUint16(cursor + 5) };
      }
      const size = bytes.getUint16(cursor + 2);
      requireCondition(size >= 2);
      cursor += 2 + size;
    }
  }
  if (mime === "image/webp" && bytes.getUint32(0) === 0x52494646 && bytes.getUint32(8) === 0x57454250) {
    const kind = bytes.getUint32(12);
    if (kind === 0x56503858) { // VP8X
      const read24 = (at: number) => bytes.getUint16(at, true) + 65536 * bytes.getUint8(at + 2);
      return { width: read24(24) + 1, height: read24(27) + 1 };
    }
    if (kind === 0x5650384c) { // VP8L
      const pair = bytes.getUint32(21, true);
      return { width: (pair & 16383) + 1, height: ((pair >>> 14) & 16383) + 1 };
    }
    if (kind === 0x56503820) {
      return { width: bytes.getUint16(26, true) & 16383, height: bytes.getUint16(28, true) & 16383 };
    }
  }
  throw new Error("unsupported-avatar-image");
}

export function inspectGlb(data: ArrayBuffer, kind: "glb" | "vrm") {
  const view = new DataView(data);
  requireCondition(data.byteLength >= 28 && data.byteLength <= MAX_FILE &&
    view.getUint32(0, true) === 0x46546c67 && view.getUint32(4, true) === 2 &&
    view.getUint32(8, true) === data.byteLength && view.getUint32(16, true) === 0x4e4f534a);
  const jsonSize = view.getUint32(12, true);
  const offset = 28 + jsonSize;
  requireCondition(jsonSize % 4 === 0 && jsonSize <= 12 * 1024 * 1024 && offset <= data.byteLength &&
    view.getUint32(offset - 4, true) === 0x004e4942 &&
    view.getUint32(offset - 8, true) === data.byteLength - offset);
  const doc = JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(new Uint8Array(data, 20, jsonSize)),
    (key, value) => {
      // Prevent accidental host or network references through loader extensions.
      requireCondition(key !== "uri" && key !== "__proto__" && key !== "constructor" && key !== "prototype");
      return value;
    });
  const vrm = Boolean(doc.extensions?.VRM || doc.extensions?.VRMC_vrm);
  requireCondition(doc.asset?.version === "2.0" && (kind !== "vrm" || vrm));
  requireCondition(Array.isArray(doc.buffers) && doc.buffers.length === 1);
  const length = doc.buffers[0].byteLength;
  requireCondition(inRange(length, data.byteLength - offset + 1) && data.byteLength - offset - length < 4);
  requireCondition(Array.isArray(doc.bufferViews) && doc.bufferViews.length <= 65536);
  for (const section of doc.bufferViews) {
    const start = section.byteOffset ?? 0;
    requireCondition(section.buffer === 0 && inRange(start, length) &&
      inRange(section.byteLength, length + 1 - start) && !section.extensions?.EXT_meshopt_compression);
  }
  let pixels = 0;
  for (const image of doc.images ?? []) {
    requireCondition(inRange(image.bufferView, doc.bufferViews.length));
    const section = doc.bufferViews[image.bufferView];
    const imageData = new DataView(data, offset + (section.byteOffset ?? 0), section.byteLength);
    const size = dimensions(imageData, image.mimeType);
    pixels += size.width * size.height;
    requireCondition(size.width > 0 && size.height > 0 && Math.max(size.width, size.height) <= 8192 &&
      pixels <= 128 * 1024 * 1024);
  }
  let expanded = 0;
  const stride: Record<string, number> = { SCALAR: 1, VEC2: 2, VEC3: 3, VEC4: 4, MAT2: 4, MAT3: 9, MAT4: 16 };
  requireCondition(Array.isArray(doc.accessors));
  for (const accessor of doc.accessors) {
    requireCondition(inRange(accessor.count, 8 * 1024 * 1024) && Object.prototype.hasOwnProperty.call(stride, accessor.type));
    expanded += accessor.count * stride[accessor.type];
    requireCondition(expanded <= 64 * 1024 * 1024);
  }
  requireCondition(Array.isArray(doc.meshes) && doc.meshes.length && Array.isArray(doc.nodes) &&
    doc.nodes.length <= 16384 && Array.isArray(doc.scenes) && doc.scenes.length > 0);
  // A scene is a forest. Reject cycles, repeated parentage and excessive depth.
  const parents = new Map<number, number>();
  doc.nodes.forEach((node, index) => {
    requireCondition(!node.extensions?.EXT_mesh_gpu_instancing);
    for (const child of node.children ?? []) {
      requireCondition(inRange(child, doc.nodes.length) && !parents.has(child));
      parents.set(child, index);
    }
  });
  for (let index = 0; index < doc.nodes.length; index++) {
    let current = index, depth = 0;
    while (parents.has(current)) {
      requireCondition(++depth <= 256);
      current = parents.get(current)!;
    }
  }
  return { vrm };
}
