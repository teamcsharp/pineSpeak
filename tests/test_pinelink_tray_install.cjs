const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const {execFileSync} = require('node:child_process');
const script = fs.readFileSync(path.join(__dirname, '../pinelink/windows/install-pinelink.ps1'), 'utf8').replace(/\r\n/g, '\n');
const quote = value => "'" + value.replace(/'/g, "''") + "'";

test('a tray reinstall can copy a file already in the install directory', {skip: process.platform !== 'win32'}, () => {
  const folder = fs.mkdtempSync(path.join(os.tmpdir(), 'pinelink-copy-'));
  try {
    const from = path.join(folder, 'part.py'), to = path.join(folder, 'new.py');
    fs.writeFileSync(from, 'kept');
    const helper = /function Copy-PineLinkFile[\s\S]*?\n\}/.exec(script)[0];
    execFileSync('powershell.exe', ['-NoProfile', '-Command', `$ErrorActionPreference='Stop'\n${helper}\nCopy-PineLinkFile ${quote(from)} ${quote(from)}\nCopy-PineLinkFile ${quote(from)} ${quote(to)}`]);
    assert.equal(fs.readFileSync(from, 'utf8'), 'kept');
    assert.equal(fs.readFileSync(to, 'utf8'), 'kept');
  } finally { fs.rmSync(folder, {recursive: true, force: true}); }
});

test('Windows PowerShell preserves notebook and pairing config during an override', {skip: process.platform !== 'win32'}, () => {
  const folder = fs.mkdtempSync(path.join(os.tmpdir(), 'pinelink-config-'));
  try {
    const file = path.join(folder, 'config.json');
    const before = {pinespeak_token: 'saved-direct-key', backup_dir: 'D:/notes', anxiety: {enabled: false}, standalone_live_link: false};
    fs.writeFileSync(file, JSON.stringify(before));
    const update = script.slice(script.indexOf('# Optional explicit Spark config override'), script.indexOf('# Add %LOCALAPPDATA%'));
    execFileSync('powershell.exe', ['-NoProfile', '-Command', `$ErrorActionPreference='Stop'\n$DataDir=${quote(folder)}\n$SparkUrl='http://pine.test:8179'\n$ApiKey=''\n$Port=8190\n${update}`]);
    assert.deepEqual(JSON.parse(fs.readFileSync(file, 'utf8').replace(/^\uFEFF/, '')), {...before, spark_url: 'http://pine.test:8179', port: 8190});
  } finally { fs.rmSync(folder, {recursive: true, force: true}); }
});

test('explicit download install links and opens PineNote only after a confirmed session', {skip: process.platform !== 'win32'}, () => {
  const bootstrap = fs.readFileSync(path.join(__dirname, '../pinelink/windows/get-pinelink.ps1'), 'utf8').replace(/\r\n/g, '\n');
  const helper = /  function Start-PineNoteSession[\s\S]*?\n  \}/.exec(bootstrap)[0];
  const output = execFileSync('powershell.exe', ['-NoProfile', '-Command', `$ErrorActionPreference='Stop'
${helper}
$script:mode='ready'; $script:asked=@()
function Invoke-RestMethod($Uri,$Method,$ContentType,$Body,$TimeoutSec) {
  $script:asked += @{uri=$Uri;method=$Method;body=$Body;contentType=$ContentType}
  if ($script:mode -eq 'away') { throw 'Connection refused' }
  return @{ok=$true;linked=$true;ready=($script:mode -eq 'ready');active_pc=$true;detail='Choose this computer again'}
}
$ready=Start-PineNoteSession 'http://127.0.0.1:8189'
$script:mode='unconfirmed'
try { Start-PineNoteSession 'http://127.0.0.1:8189' } catch { $unconfirmed=$_.Exception.Message }
$script:mode='away'
try { Start-PineNoteSession 'http://127.0.0.1:8189' } catch { $away=$_.Exception.Message }
@{ready=$ready.ready;asked=$script:asked;unconfirmed=$unconfirmed;away=$away} | ConvertTo-Json -Compress -Depth 6
`], {encoding: 'utf8'});
  const result = JSON.parse(output);
  assert.equal(result.ready, true);
  assert.equal(result.asked.length, 3);
  assert.deepEqual(result.asked[0], {uri: 'http://127.0.0.1:8189/notebook/api/local/session', method: 'Post', body: '{"open":true}', contentType: 'application/json'});
  assert.match(result.unconfirmed, /not linked to PineNote.*Choose this computer again/);
  assert.match(result.away, /session could not be initialized.*Connection refused/);
  assert.ok(bootstrap.indexOf('$Session = Start-PineNoteSession $Here') < bootstrap.indexOf('$Step = "done"; $Ok = 1'));
  assert.doesNotMatch(script, /Start-PineNoteSession|\/local\/session/);
});
