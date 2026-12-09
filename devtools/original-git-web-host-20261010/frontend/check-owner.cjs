// Type-check the same overlay Vite consumes, keeping the pinned originals intact.
const path = require("node:path");
const ts = require("../../../pet-electron/node_modules/typescript");
const {loadPanel} = require("./work-panel-history.cjs");
const config = ts.readConfigFile(path.join(__dirname,"tsconfig.json"),ts.sys.readFile);
const parsed = ts.parseJsonConfigFileContent(config.config,ts.sys,__dirname,{noEmit:true});
const host = ts.createCompilerHost(parsed.options);
const read = host.readFile;
host.readFile = file => loadPanel(file) ?? read(file);
const program = ts.createProgram(parsed.fileNames,parsed.options,host);
const errors = [...parsed.errors,...ts.getPreEmitDiagnostics(program)];
console.log(ts.formatDiagnostics(errors,host));
process.exitCode = errors.length ? 1 : 0;
