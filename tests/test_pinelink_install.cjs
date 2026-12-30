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
