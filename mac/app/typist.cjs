'use strict';
// Types into the window in front, by pasting. macOS asks once whether PineNote may do that (Accessibility).
const {execFile} = require('node:child_process');
const run = code => new Promise((done, fail) => execFile('/usr/bin/osascript', ['-l', 'JavaScript', '-e', code], {timeout: 5000}, (e, out) => e ? fail(e) : done(out.trim())));
// Command and V, as the keyboard would send them.
const paste = () => run(`ObjC.import('CoreGraphics');for (const down of [true, false]) { const e = $.CGEventCreateKeyboardEvent($(), 9, down); $.CGEventSetFlags(e, $.kCGEventFlagMaskCommand); $.CGEventPost($.kCGHIDEventTap, e); } 'ok'`);
const front = () => run(`ObjC.import('AppKit');ObjC.unwrap($.NSWorkspace.sharedWorkspace.frontmostApplication.localizedName)`);
module.exports = {paste, front};
