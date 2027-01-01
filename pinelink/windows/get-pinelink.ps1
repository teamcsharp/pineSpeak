# Installs PineLink and PineNote's window and widget on this Windows computer:   irm http://pine.local/install/windows | iex
# It uses the key Pine Box on this computer is signed in with. What happened goes back to Spark, so that a problem can be put right there.
& {
  $ErrorActionPreference = "Stop"; $ProgressPreference = "SilentlyContinue"
  $Spark = "@SPARK@"
  $Here = if ($env:PINELINK_URL) { $env:PINELINK_URL.TrimEnd("/") } else { "http://127.0.0.1:8189" }
  $Log = New-Object System.Collections.Generic.List[string]
  $Step = "start"; $Ok = 0
  $Work = Join-Path ([IO.Path]::GetTempPath()) ("pinelink-" + [guid]::NewGuid().ToString("N"))
  function Say($Text) { Write-Host $Text; $Log.Add((Get-Date -Format "HH:mm:ss") + " " + $Text) }
  function Start-PineNoteSession([string]$Url) {
    try {
      $Session = Invoke-RestMethod -Uri "$Url/notebook/api/local/session" -Method Post -ContentType "application/json" -Body '{"open":true}' -TimeoutSec 40
    } catch {
      $Problem = $_
      $Detail = ""
      try { $Detail = ($Problem.ErrorDetails.Message | ConvertFrom-Json).detail } catch { }
      if (-not $Detail) { $Detail = $Problem.Exception.Message }
      throw "PineLink is installed, but the PineNote session could not be initialized: $Detail"
    }
    if (-not $Session.ok -or -not $Session.linked -or -not $Session.ready -or -not $Session.active_pc) {
      $Detail = if ($Session.detail) { $Session.detail } else { "Choose Link this PC to PineNote from the pine tree by the clock." }
      throw "PineLink is installed, but this computer was not linked to PineNote: $Detail"
    }
    return $Session
  }
  try {
    $Step = "check"
    Say "Installing PineLink from $Spark"
    $Log.Add([Environment]::OSVersion.VersionString + ", PowerShell " + $PSVersionTable.PSVersion)
    $Known = $false
    try {
      $Saved = Get-Content -Raw (Join-Path $env:APPDATA "PineLink\config.json") | ConvertFrom-Json
      $Known = [bool]($Saved.api_key -or $Saved.pinespeak_token)
    } catch { }
    if (-not $Known) {
      $Box = $null
      try { $Box = Get-Content -Raw (Join-Path $env:APPDATA "pinebox-desktop\pinebox-desktop.json") | ConvertFrom-Json } catch { }
      if (-not $Box -or -not $Box.apiKey) { throw "Pine Box on this computer is not signed in to Spark yet. Open Pine Box, sign in, and run this line again" }
    }
    $Step = "download"
    New-Item -ItemType Directory -Path $Work | Out-Null
    Invoke-WebRequest -UseBasicParsing -TimeoutSec 60 "$Spark/install/windows.zip" -OutFile (Join-Path $Work "parts.zip")
    $Step = "unpack"
    Expand-Archive -Path (Join-Path $Work "parts.zip") -DestinationPath (Join-Path $Work "parts")
    $Step = "install"
    Say "Windows may ask for permission once. That is for the service that starts with the computer."
    $ErrorActionPreference = "Continue"
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $Work "parts\pinelink\install-pinelink.ps1") -SystemService 2>&1 | ForEach-Object { Say "$_" }
    $Code = $LASTEXITCODE
    $ErrorActionPreference = "Stop"
    if ($Code -ne 0) { throw "The installer stopped (code $Code)" }
    $Step = "run"
    $Health = $null
    for ($n = 0; $n -lt 45 -and -not $Health; $n++) {
      try {
        $Got = Invoke-RestMethod -TimeoutSec 2 "$Here/health"
        if ($Got.ok -eq $true -and $Got.service -eq "pineLink") { $Health = $Got } else { Start-Sleep -Seconds 1 }
      } catch { Start-Sleep -Seconds 1 }
    }
    if (-not $Health) { throw "It was installed, but does not answer" }
    $Step = "session"
    $Session = Start-PineNoteSession $Here
    $Step = "done"; $Ok = 1
    Say "PineLink is linked to PineNote on this computer and has requested its window. Click the pine tree by the clock to reopen PineNote and use the pendant here."
  } catch {
    Say "PROBLEM: $_"
    $Own = Join-Path $env:APPDATA "PineLink\pinelink.log"
    if (Test-Path $Own) { $Log.Add("--- PineLink's own log"); Get-Content -Tail 60 $Own | ForEach-Object { $Log.Add($_) } }
  } finally {
    # Folders are named after the person; Spark does not need to know that name.
    $Text = ($Log -join "`n").Replace($env:USERPROFILE, "~")
    if ($Text.Length -gt 50000) { $Text = $Text.Substring($Text.Length - 50000) }
    $Name = $env:COMPUTERNAME -replace "[^A-Za-z0-9-]", ""
    try {
      Invoke-WebRequest -UseBasicParsing -TimeoutSec 15 -Method Post -ContentType "text/plain" -Body ([Text.Encoding]::UTF8.GetBytes($Text)) "$Spark/install/report?ok=$Ok&step=$Step&name=$Name" | Out-Null
      if (-not $Ok) { Write-Host "Spark has the details." }
    } catch { }
    if (Test-Path $Work) { Remove-Item -Recurse -Force $Work -ErrorAction SilentlyContinue }
  }
}
