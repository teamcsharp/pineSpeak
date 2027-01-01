import assert from 'node:assert/strict';
import {test} from 'node:test';
import {resourcePath, resourceResolver} from '../pinespeak/static/models/viewer.js';

globalThis.location={origin:'https://pinenote.test'};

test('model paths stay inside the attachment resource manifest',()=>{
  assert.equal(resourcePath('shape/textures/../paint.png'),'shape/paint.png');
  assert.equal(resourcePath('shape\\paint.png'),'shape/paint.png');
  for(const value of ['https://example.com/texture.png','//example.com/x','file:///C:/x','C:\\private\\secret.png','/private/secret.png','../secret','shape/../../secret','%2e%2e/secret','data:text/html,x'])assert.equal(resourcePath(value),null,value);
});

test('relative resources resolve only to the supplied attachment blobs',()=>{
  const resources=[{id:'one',path:'shape/textures/paint.png'},{id:'two',path:'shape/mesh.bin'},{id:'a',path:'a/same.png'},{id:'b',path:'b/same.png'}];
  const urls=new Map(resources.map(r=>[r.id,'blob:https://pinenote.test/'+r.id]));
  const resolve=resourceResolver(resources,urls,'shape/');
  assert.equal(resolve('textures/paint.png'),urls.get('one'));
  assert.equal(resolve('shape/textures/paint.png'),urls.get('one'));
  assert.equal(resolve('paint.png'),urls.get('one'));
  assert.equal(resolve('mesh.bin'),urls.get('two'));
  for(const value of ['missing.png','same.png','https://example.com/paint.png','file:///C:/paint.png','../secret','data:image/svg+xml;base64,PHN2Zz4=','blob:https://other.test/file'])assert.throws(()=>resolve(value),/External|Missing/,value);
  assert.equal(resolve('data:image/png;base64,AAAA'),'data:image/png;base64,AAAA');
});
