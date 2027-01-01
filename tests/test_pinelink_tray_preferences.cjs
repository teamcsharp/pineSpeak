const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const {execFileSync} = require('node:child_process');

test('native tray defaults to PineNote and preserves explicit click preferences', {skip: process.platform !== 'win32'}, () => {
  const folder = fs.mkdtempSync(path.join(os.tmpdir(), 'pinelink-tray-preferences-'));
  try {
    const framework = path.join(process.env.WINDIR, 'Microsoft.NET', 'Framework64', 'v4.0.30319');
    const harness = path.join(folder, 'TrayPreferencesHarness.cs');
    const exe = path.join(folder, 'TrayPreferencesHarness.exe');
    fs.writeFileSync(harness, `
using System;
using System.IO;
using System.Collections.Generic;
using System.Web.Script.Serialization;
namespace PineLinkTrayApp {
  internal static class TrayPreferencesHarness {
    static void Check(bool condition, string message) { if (!condition) throw new Exception(message); }
    static void Dispatch(PineLinkTrayPreferences prefs, bool history) {
      int notes = 0, histories = 0;
      prefs.OpenLeftClick(() => notes++, () => histories++);
      Check(notes == (history ? 0 : 1) && histories == (history ? 1 : 0), "wrong click destination");
    }
    static void Main(string[] args) {
      string file = Path.Combine(args[0], "tray-settings.json");
      var prefs = new PineLinkTrayPreferences(file);
      Check(prefs.LeftClick == "notebook" && !File.Exists(file), "new default should not write a preference");
      Dispatch(prefs, false);
      prefs.SetLeftClick("history");
      prefs = new PineLinkTrayPreferences(file);
      Check(prefs.LeftClick == "history", "explicit history must survive restart");
      Dispatch(prefs, true);
      File.WriteAllText(file, "{\\"left_click\\":\\"history\\",\\"future_choice\\":42}");
      prefs = new PineLinkTrayPreferences(file);
      prefs.SetLeftClick("notebook");
      var saved = new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(File.ReadAllText(file));
      Check((int)saved["future_choice"] == 42, "other preferences must survive");
      Check(new PineLinkTrayPreferences(file).LeftClick == "notebook", "explicit notebook must survive restart");
      bool invalid = false;
      try { prefs.SetLeftClick("unknown"); } catch (ArgumentException) { invalid = true; }
      Check(invalid && prefs.LeftClick == "notebook", "invalid preference changed the action");
      using (var locked = File.Open(file, FileMode.Open, FileAccess.Read, FileShare.None)) {
        bool failed = false;
        try { prefs.SetLeftClick("history"); } catch (IOException) { failed = true; }
        Check(failed && prefs.LeftClick == "notebook", "failed save changed the active action");
      }
      Check(new PineLinkTrayPreferences(file).LeftClick == "notebook", "failed save damaged the saved preference");
      Check(Directory.GetFiles(args[0], "*.tmp").Length == 0, "failed save left a temporary file");
      File.WriteAllText(file, "{\\"left_click\\":\\"unknown\\"}");
      Check(new PineLinkTrayPreferences(file).LeftClick == "notebook", "unrecognized old value should use PineNote");
      File.WriteAllText(file, "invalid JSON");
      Check(new PineLinkTrayPreferences(file).LeftClick == "notebook", "malformed old settings should use PineNote");
      Check(File.ReadAllText(file) == "invalid JSON", "load should never rewrite preferences");
      Console.WriteLine("tray preferences passed");
    }
  }
}
`);
    execFileSync(path.join(framework, 'csc.exe'), [
      '/nologo', '/target:exe', '/main:PineLinkTrayApp.TrayPreferencesHarness', `/out:${exe}`,
      `/reference:${path.join(framework, 'System.Windows.Forms.dll')}`,
      `/reference:${path.join(framework, 'System.Drawing.dll')}`,
      `/reference:${path.join(framework, 'System.Web.Extensions.dll')}`,
      path.join(__dirname, '../pinelink/windows/PineLinkTray.cs'), harness,
    ], {encoding: 'utf8'});
    const output = execFileSync(exe, [folder], {encoding: 'utf8'});
    assert.match(output, /tray preferences passed/);
  } finally {
    const cleanupRoot = fs.realpathSync(os.tmpdir());
    const cleanupTarget = fs.realpathSync(folder);
    assert.equal(path.dirname(cleanupTarget), cleanupRoot, 'cleanup must stay directly inside the temporary directory');
    assert.ok(path.basename(cleanupTarget).startsWith('pinelink-tray-preferences-'), 'cleanup must target this test fixture');
    fs.rmSync(cleanupTarget, {recursive: true, force: true});
  }
});
