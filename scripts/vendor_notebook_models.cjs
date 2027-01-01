// Vendor only the modules used by PineNote, from an unpacked official npm package.
// npm pack three@0.188.0 --pack-destination runtime --cache runtime/npm-cache
// tar -xf runtime/three-0.188.0.tgz -C runtime/three188
// node scripts/vendor_notebook_models.cjs runtime/three188/package
const fs = require('node:fs');
const path = require('node:path');
const source = path.resolve(process.argv[2] || 'runtime/three188/package');
const dest = path.resolve(__dirname, '../pinespeak/static/models/vendor');
const manifest = JSON.parse(fs.readFileSync(path.join(source, 'package.json'), 'utf8'));
if (manifest.name !== 'three' || manifest.version !== '0.188.0') throw Error('Expected official three@0.188.0');
const copied = new Set();
function copy(name) {
  name = name.replaceAll('\\', '/');
  if (copied.has(name)) return;
  if (name.startsWith('../') || path.isAbsolute(name)) throw Error('Unsafe dependency');
  copied.add(name);
  const target = path.join(dest, name);
  fs.mkdirSync(path.dirname(target), {recursive:true});
  if (!name.endsWith('.js')) return fs.copyFileSync(path.join(source, name), target);
  let text = fs.readFileSync(path.join(source, name), 'utf8');
  text = text.replace(/from (['"])three\1/g, () => {
    const relative = path.relative(path.dirname(name), 'build/three.module.js').replaceAll('\\', '/');
    copy('build/three.module.js');
    return "from '" + relative + "'";
  });
  for (const match of text.matchAll(/(?:from\s*|import\s*)['"](\.\.?\/[^'"]+)['"]/g)) {
    copy(path.posix.normalize(path.posix.join(path.posix.dirname(name), match[1])));
  }
  fs.writeFileSync(target, text);
}
for (const name of ['OrbitControls', 'OBJLoader', 'MTLLoader', 'GLTFLoader', 'FBXLoader', 'STLLoader', 'PLYLoader', 'TGALoader', 'DRACOLoader', 'KTX2Loader', 'ColladaLoader', 'TDSLoader']) {
  copy(`examples/jsm/${name.endsWith('Controls')?'controls':'loaders'}/${name}.js`);
}
copy('examples/jsm/libs/meshopt_decoder.module.js');
for (const name of ['draco/gltf/draco_decoder.js','draco/gltf/draco_decoder.wasm','draco/gltf/draco_wasm_wrapper.js','draco/README.md','basis/basis_transcoder.js','basis/basis_transcoder.wasm','basis/README.md']) copy('examples/jsm/libs/'+name);
copy('LICENSE');
fs.writeFileSync(path.join(dest, 'README.md'), `# Three.js ${manifest.version}\n\nVendored from the official npm package https://www.npmjs.com/package/three/v/${manifest.version}.\n\nOnly required modules and their dependencies are included. Bare imports of 'three' are rewritten to relative imports; other source is unchanged.\n\nPackage integrity: sha512-GaivmqgAanchd5Jcw3qV2BY6HwWjkJsYDIuG7MHFNAiVFqrJJjgUtZR+wfCNNIfoWb7pFGcI5nywzfeyvCamYg==\n\nRun 'node scripts/vendor_notebook_models.cjs <unpacked-package>' to reproduce. Three.js is MIT licensed; see LICENSE. Draco and Basis decoder notices are retained in their source and README files.\n`);
console.log(`Vendored ${copied.size} files from three@${manifest.version}`);
