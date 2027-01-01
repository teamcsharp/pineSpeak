'use strict';
// Type-check the staged companion files against their real project without
// modifying that project or emitting build/cache files there.
const fs = require('node:fs');
const path = require('node:path');
const repo = process.env.VIDBOX_SOURCE || 'C:/_tools/vidBox/source';
const ts = require(path.join(repo, 'node_modules/typescript'));
const stage = path.resolve(process.env.CAPTURE_VISIBILITY_STAGE || 'runtime/capture-visibility');
process.chdir(repo);
const manifest = JSON.parse(fs.readFileSync(path.join(stage, 'manifest.json'), 'utf8'));
const normalize = filename => path.resolve(filename).replace(/\\/g, '/').toLowerCase();
const files = new Map(manifest.filter(item => item.target.endsWith('.ts')).map(item => [normalize(item.target), item.staged]));
const config = ts.readConfigFile(path.join(repo, 'tsconfig.electron.json'), ts.sys.readFile);
if (config.error) throw Error(ts.flattenDiagnosticMessageText(config.error.messageText, '\n'));
const parsed = ts.parseJsonConfigFileContent(config.config, ts.sys, repo);
const options = {...parsed.options, noEmit:true, incremental:false, composite:false};
const host = ts.createCompilerHost(options);
const read = host.readFile.bind(host), exists = host.fileExists.bind(host);
host.readFile = filename => read(files.get(normalize(filename)) || filename);
host.fileExists = filename => files.has(normalize(filename)) || exists(filename);
const roots = [...new Set([...parsed.fileNames, ...manifest.filter(item => item.target.endsWith('.ts')).map(item => item.target)])];
const program = ts.createProgram(roots, options, host);
const diagnostics = ts.getPreEmitDiagnostics(program);
if (diagnostics.length) {
  console.error(ts.formatDiagnosticsWithColorAndContext(diagnostics, {getCanonicalFileName:x=>x,getCurrentDirectory:()=>repo,getNewLine:()=> '\n'}));
  process.exitCode = 1;
} else console.log('Staged capture-visibility changes pass vidBox Electron type checking.');
