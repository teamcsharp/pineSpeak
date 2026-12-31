const test=require('node:test'),assert=require('node:assert');
const {installerProblem}=require('../integrations/pinespeak-live-link.cjs');
test('a failed install says what is missing',()=>{
  const stderr='PineLink needs Python 3.10 or newer. Install it from python.org, then press the install \r\nbutton again.\r\nAt C:\\x\\install-pinelink.ps1:52 char:3\r\n+   throw "PineLink"\r\n';
  assert.equal(installerProblem({stderr}),'PineLink needs Python 3.10 or newer. Install it from python.org, then press the install button again.');
  assert.match(installerProblem({message:'Native text helper timed out.'}),/10 minutes/);
  assert.match(installerProblem(undefined),/did not finish/);
});
test('it says whether PineLink became a Windows service',()=>{
  const {serviceNote}=require('../integrations/pinespeak-live-link.cjs');
  assert.match(serviceNote('PineLink installed\r\nSERVICE: installed\r\nPineLink is running'),/starts with this computer/);
  assert.match(serviceNote('SERVICE: not installed. The operation was canceled by the user.\r\n'),/when you sign in.*permission/);
  assert.equal(serviceNote(undefined),'');
});
test('it says whether the icon by the clock is there',()=>{
  const {iconNote}=require('../integrations/pinespeak-live-link.cjs');
  assert.match(iconNote('x\r\nICON: installed\r\nSERVICE: installed'),/by the clock\.$/);
  assert.match(iconNote('ICON: hidden\r\n'),/small arrow/);
  assert.equal(iconNote('ICON: not installed. Windows could not build it.\r\n'),' The icon by the clock is missing: Windows could not build it.');
  assert.equal(iconNote(undefined),'');
});
test('the installer takes the icon out from behind the arrow, but not when it was hidden by hand',{skip:process.platform!=='win32'},()=>{
  const {execFileSync}=require('node:child_process'),fs=require('node:fs'),path=require('node:path');
  const script=fs.readFileSync(path.join(__dirname,'../pinelink/windows/install-pinelink.ps1'),'utf8').replace(/\r\n/g,'\n'),body=/function Show-TrayIcon[\s\S]*?\n\}\n/.exec(script)[0];
  const root='HKCU:\\Software\\PineLinkTest'+process.pid;
  const out=execFileSync('powershell.exe',['-NoProfile','-Command',`${body}
    $r='${root}'; function Get-State { (Get-ItemProperty "$r\\1").IsPromoted }
    try {
      "none:" + (Show-TrayIcon 'C:\\x\\T.exe' $true $r 1)
      New-Item "$r\\1" -Force | Out-Null; New-ItemProperty "$r\\1" ExecutablePath -Value 'C:\\x\\T.exe' | Out-Null; New-Item "$r\\2" -Force | Out-Null; New-ItemProperty "$r\\2" ExecutablePath -Value 'C:\\other.exe' | Out-Null
      "new:" + (Show-TrayIcon 'C:\\x\\T.exe' $false $r 1) + (Get-State)
      Set-ItemProperty "$r\\1" IsPromoted 0; "update:" + (Show-TrayIcon 'C:\\x\\T.exe' $false $r 1) + (Get-State)
      "asked:" + (Show-TrayIcon 'C:\\x\\T.exe' $true $r 1) + (Get-State)
      "other:" + ($null -eq (Get-ItemProperty "$r\\2").IsPromoted) + (Show-TrayIcon 'C:\\unknown.exe' $true $r 1)
    } finally { Remove-Item $r -Recurse -Force -ErrorAction SilentlyContinue }`],{encoding:'utf8'});
  assert.deepEqual(out.trim().split(/\r?\n/),['none:True','new:True1','update:True0','asked:True1','other:TrueFalse']);
});
