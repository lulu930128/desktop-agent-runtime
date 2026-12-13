// Same byte framing as kuro_launcher.runtime_revision._group. Hash once at
// main-process startup. A status request never re-opens models or reads state.
const { createHash } = require("node:crypto");
const fs = require("node:fs");
const path = require("node:path");

function files(root, relative, extensions, entries) {
  const folder = path.join(root, relative);
  if (!fs.existsSync(folder)) return;
  for (const item of fs.readdirSync(folder, { withFileTypes: true })) {
    const name = relative + "/" + item.name;
    if (item.isDirectory()) files(root, name, extensions, entries);
    else if (extensions.includes(path.extname(item.name).toLowerCase())) entries.push(name);
  }
}

function group(root, base, dirs) {
  try {
    const entries = fs.existsSync(path.join(root, base)) ? [base] : [];
    for (const [folder, extensions] of dirs) files(root, folder, extensions, entries);
    const digest = createHash("sha256");
    entries.sort((a, b) => Buffer.compare(Buffer.from(a), Buffer.from(b)));
    for (const name of entries) {
      const value = createHash("sha256").update(fs.readFileSync(path.join(root, name))).digest("hex");
      digest.update(name + "\0" + value + "\n");
    }
    return digest.digest("hex").slice(0, 16);
  } catch {
    return null;
  }
}

function bootInputs(root) {
  return {
    pet: group(root, "pet-electron/package.json", [
      ["pet-electron/src", [".js", ".ico"]],
      ["pet-electron/renderer-dist", [".js", ".css", ".html", ".vert", ".frag"]]
    ]),
    presentation: group(root, "Open-LLM-VTuber/model_dict.json", [
      ["Open-LLM-VTuber/live2d-models", [".json", ".moc3", ".png", ".jpg", ".webp"]]
    ])
  };
}

module.exports = { bootInputs };
