'use strict';

// Main-process writes do not lose permission when an image takes time to fetch.
// The caller scopes IPC to PineNote's own main frame; no clipboard reads are exposed.
function write(clipboard, nativeImage, value) {
  if (!value || typeof value !== 'object') throw Error('Nothing to copy');
  const out = {};
  for (const key of ['text', 'html']) if (value[key] != null) {
    if (typeof value[key] !== 'string' || value[key].length > 64 * 1024 * 1024) throw Error('Clipboard text is too large');
    out[key] = value[key];
  }
  if (value.png != null) {
    if (typeof value.png !== 'string' || value.png.length > 192 * 1024 * 1024 || !/^data:image\/png;base64,/i.test(value.png)) throw Error('A PNG image is required');
    out.image = nativeImage.createFromDataURL(value.png);
    if (out.image.isEmpty()) throw Error('The image could not be decoded');
  }
  if (!Object.keys(out).length) throw Error('Nothing to copy');
  clipboard.write(out);
  return true;
}

module.exports = {write};
