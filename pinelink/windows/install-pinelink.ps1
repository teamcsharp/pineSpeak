<#
.SYNOPSIS
  Install and start the PineLink Windows background service on this computer.
.DESCRIPTION
  Installs PineLink into %LOCALAPPDATA%\PineLink, adds the `pinelink` CLI to your
  user PATH, registers an auto-starting Session-1 background service (Scheduled Task
  "PineLink" with automatic restart on failure so it has full Win32 clipboard,
  SendInput, GPU/DirectML, and Handy model access), and starts it immediately.

  Pass -SystemService (from an elevated Administrator PowerShell) to additionally
  compile and register a native Windows SCM service (`services.msc`) named PineLink.
#>
param(
  [switch]$SystemService,
  [string]$SparkUrl = "",
  [string]$ApiKey = "",
  [int]$Port = 8189
)

$ErrorActionPreference = "Stop"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$ParentDir = Split-Path -Parent $ScriptDir
# Support running either from repo (pinelink/windows/) or bundled inside PineBox (desktop/pinelink/)
if (Test-Path (Join-Path $ScriptDir "pinelink_service.py")) {
  $PineLinkSrc = $ScriptDir
  $IntegrationsDir = $ParentDir
} else {
  $PineLinkSrc = $ParentDir
  $RepoRoot = Split-Path -Parent $PineLinkSrc
  $IntegrationsDir = Join-Path $RepoRoot "integrations"
}
$InstallDir = Join-Path $env:LOCALAPPDATA "PineLink"
$DataDir = Join-Path $env:APPDATA "PineLink"

New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null
New-Item -ItemType Directory -Force -Path $DataDir | Out-Null

# Locate Python 3.x (prefer pythonw.exe for windowless background service)
function Find-Python3 {
  $found = @(Get-Command python -All -ErrorAction SilentlyContinue | ForEach-Object { $_.Source })
  $found += @(Get-ChildItem "$env:LOCALAPPDATA\Programs\Python\Python3*\python.exe", "$env:ProgramFiles\Python3*\python.exe" -ErrorAction SilentlyContinue | ForEach-Object { $_.FullName })
  foreach ($exe in $found) {
    # The Microsoft Store placeholder and Python 2 are also called python.exe.
    if (-not $exe -or $exe -like "*\WindowsApps\*") { continue }
    try { $ok = & $exe -c "import sys; print(sys.version_info >= (3, 10))" 2>$null } catch { $ok = "" }
    if ("$ok".Trim() -eq "True") { return $exe }
  }
  return $null
}
$PythonExe = Find-Python3
if (-not $PythonExe -and (Get-Command winget -ErrorAction SilentlyContinue)) {
  Write-Host "Installing Python 3.12 for this user ..."
  winget install --id Python.Python.3.12 --exact --source winget --scope user --silent --accept-package-agreements --accept-source-agreements | Out-Null
  $PythonExe = Find-Python3
}
if (-not $PythonExe) {
  throw "PineLink needs Python 3.10 or newer. Install it from python.org, then press the install button again."
}
$PythonDir = Split-Path -Parent $PythonExe
$PythonW = Join-Path $PythonDir "pythonw.exe"
if (-not (Test-Path $PythonW)) { $PythonW = $PythonExe }

Write-Host "Installing PineLink to $InstallDir ..."
Copy-Item -Force (Join-Path $PineLinkSrc "pinelink_service.py") (Join-Path $InstallDir "pinelink_service.py")
Copy-Item -Force (Join-Path $PineLinkSrc "pinelink_cli.py") (Join-Path $InstallDir "pinelink_cli.py")
Copy-Item -Force (Join-Path $PineLinkSrc "pinelink.cmd") (Join-Path $InstallDir "pinelink.cmd")
$LocalBleSrc = Join-Path $PineLinkSrc "local_ble.py"
if (Test-Path $LocalBleSrc) {
  Copy-Item -Force $LocalBleSrc (Join-Path $InstallDir "local_ble.py")
}
$BackupSrc = Join-Path $PineLinkSrc "library_backup.py"
if (Test-Path $BackupSrc) {
  Copy-Item -Force $BackupSrc (Join-Path $InstallDir "library_backup.py")
}
$ProfilerSrc = Join-Path $PineLinkSrc "profiler.html"
if (Test-Path $ProfilerSrc) {
  Copy-Item -Force $ProfilerSrc (Join-Path $InstallDir "profiler.html")
}
$ThreeSrc = @(
  (Join-Path $PineLinkSrc "vendor\three.min.js"),
  (Join-Path $IntegrationsDir "vendor\three.min.js"),
  (Join-Path $env:LOCALAPPDATA "PineBoxDesktop\runner\desktop\vendor\three.min.js")
) | Where-Object { Test-Path $_ } | Select-Object -First 1
if ($ThreeSrc) {
  New-Item -ItemType Directory -Force -Path (Join-Path $InstallDir "vendor") | Out-Null
  Copy-Item -Force $ThreeSrc (Join-Path $InstallDir "vendor\three.min.js")
}
Copy-Item -Force (Join-Path $IntegrationsDir "pinespeak-local-asr.py") (Join-Path $InstallDir "pinespeak-local-asr.py")
Copy-Item -Force (Join-Path $IntegrationsDir "pinespeak-live-input.cs") (Join-Path $InstallDir "pinespeak-live-input.cs")
Copy-Item -Force $MyInvocation.MyCommand.Path (Join-Path $InstallDir "install-pinelink.ps1")
$TrayCsSrc = @((Join-Path $ScriptDir "PineLinkTray.cs"), (Join-Path $PineLinkSrc "windows\PineLinkTray.cs")) | Where-Object { Test-Path $_ } | Select-Object -First 1
$TrayChanged = -not (Test-Path (Join-Path $InstallDir "PineLinkTray.exe"))
if ($TrayCsSrc) {
  $TrayOld = Join-Path $InstallDir "PineLinkTray.cs"
  if (-not (Test-Path $TrayOld) -or (Get-FileHash $TrayOld).Hash -ne (Get-FileHash $TrayCsSrc).Hash) { $TrayChanged = $true }
  Copy-Item -Force $TrayCsSrc (Join-Path $InstallDir "PineLinkTray.cs")
}
Set-Content -Path (Join-Path $InstallDir "python_path.txt") -Value $PythonExe -Encoding ASCII

# Initialize local Handy Parakeet V3 runtime dependencies if a Handy model is present
$handyModels = @(
  (Join-Path $env:APPDATA "com.pais.handy\models"),
  (Join-Path $env:LOCALAPPDATA "com.pais.handy\models")
) | Where-Object { Test-Path $_ } | Select-Object -First 1
if ($handyModels) {
  $depsOk = $false
  Push-Location $InstallDir
  try {
    & $PythonExe -c "import onnxruntime, numpy, av" 2>$null
    if ($LASTEXITCODE -eq 0) { $depsOk = $true }
  } catch { }
  if (-not $depsOk) {
    Write-Host "Installing Python ONNX dependencies for local Parakeet V3 (onnxruntime, numpy, av)..."
    & $PythonExe -m pip install --user --quiet onnxruntime numpy av 2>$null | Out-Null
  }
  Pop-Location
}

# Optional explicit Spark config override
if ($SparkUrl -or $ApiKey -or ($Port -ne 8189)) {
  $cfgPath = Join-Path $DataDir "config.json"
  $cfg = @{}
  if (Test-Path $cfgPath) {
    try { $cfg = Get-Content $cfgPath -Raw | ConvertFrom-Json -AsHashtable } catch { $cfg = @{} }
  }
  if ($SparkUrl) { $cfg["spark_url"] = $SparkUrl }
  if ($ApiKey) { $cfg["api_key"] = $ApiKey }
  $cfg["port"] = $Port
  ($cfg | ConvertTo-Json -Depth 4) | Set-Content -Path $cfgPath -Encoding UTF8
}

# Add %LOCALAPPDATA%\PineLink to User PATH if missing
$userPath = [Environment]::GetEnvironmentVariable("Path", "User")
if (-not $userPath) { $userPath = "" }
$parts = $userPath -split ";" | Where-Object { $_ -and $_.Trim() -ne "" }
if ($parts -notcontains $InstallDir) {
  $newPath = ($parts + $InstallDir) -join ";"
  [Environment]::SetEnvironmentVariable("Path", $newPath, "User")
  $env:Path = "$InstallDir;$env:Path"
  Write-Host "Added $InstallDir to user PATH."
}

# Stop any running PineLink instance before starting the updated copy
Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='pythonw.exe'" -ErrorAction SilentlyContinue |
  Where-Object { $_.CommandLine -like "*pinelink_service.py*" } |
  ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
if ($TrayChanged) { Get-Process PineLinkTray -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue }
Start-Sleep -Milliseconds 400

# Compile native Windows Pine Tree tray icon (PineLinkTray.exe) using built-in .NET csc.exe
$TrayExe = Join-Path $InstallDir "PineLinkTray.exe"
$TrayCs = Join-Path $InstallDir "PineLinkTray.cs"
if ($TrayChanged -and (Test-Path $TrayCs)) {
  $fw = @("Framework64", "Framework") | ForEach-Object { Join-Path $env:WINDIR "Microsoft.NET\$_\v4.0.30319" } | Where-Object { Test-Path (Join-Path $_ "csc.exe") } | Select-Object -First 1
  if ($fw) {
    Write-Host "Compiling PineLinkTray.exe ..."
    & (Join-Path $fw "csc.exe") /nologo /target:winexe /optimize+ "/out:$TrayExe" `
      "/reference:$(Join-Path $fw 'System.Windows.Forms.dll')" `
      "/reference:$(Join-Path $fw 'System.Drawing.dll')" `
      "/reference:$(Join-Path $fw 'System.Web.Extensions.dll')" `
      $TrayCs
    if ($LASTEXITCODE -ne 0) {
      Write-Warning "Could not compile PineLinkTray.exe (exit $LASTEXITCODE)"
    }
  }
}

if ($SystemService) {
  $isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
  if (-not $isAdmin) {
    throw "-SystemService requires an elevated Administrator PowerShell."
  }
  $fw = @("Framework64", "Framework") | ForEach-Object { Join-Path $env:WINDIR "Microsoft.NET\$_\v4.0.30319" } | Where-Object { Test-Path (Join-Path $_ "csc.exe") } | Select-Object -First 1
  if (-not $fw) { throw "Windows .NET csc.exe compiler not found." }
  $hostExe = Join-Path $InstallDir "PineLinkServiceHost.exe"
  $hostCs = Join-Path $ScriptDir "PineLinkServiceHost.cs"
  & (Join-Path $fw "csc.exe") /nologo /target:exe "/out:$hostExe" "/reference:$(Join-Path $fw 'System.ServiceProcess.dll')" $hostCs
  if ($LASTEXITCODE -ne 0) { throw "Failed to compile PineLinkServiceHost.exe" }

  sc.exe stop PineLink 2>$null | Out-Null
  sc.exe delete PineLink 2>$null | Out-Null
  Start-Sleep -Milliseconds 500
  sc.exe create PineLink binPath= "`"$hostExe`"" start= auto DisplayName= "PineLink Local Voice & Transcription Service" | Out-Null
  sc.exe description PineLink "Low-level Windows local ASR and Spark pendant bridge for PineSpeak & PineBox." | Out-Null
  sc.exe failure PineLink reset= 86400 actions= restart/3000/restart/5000/restart/10000 | Out-Null
  sc.exe start PineLink | Out-Null
  Write-Host "Installed and started Windows SCM Service 'PineLink'."
} else {
  $TaskName = "PineLink"
  $ServiceScript = Join-Path $InstallDir "pinelink_service.py"
  $Action = New-ScheduledTaskAction -Execute $PythonW -Argument "`"$ServiceScript`"" -WorkingDirectory $InstallDir
  $Trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
  $Settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -RestartCount 999 `
    -RestartInterval (New-TimeSpan -Minutes 1) `
    -MultipleInstances IgnoreNew
  # Task Scheduler defaults to 7 (Below Normal CPU, low I/O), which starves taps.
  $Settings.Priority = 4
  $Principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited

  Register-ScheduledTask `
    -TaskName $TaskName `
    -Action $Action `
    -Trigger $Trigger `
    -Settings $Settings `
    -Principal $Principal `
    -Description "PineLink local Windows transcription & Spark pendant bridge service (http://127.0.0.1:$Port)" `
    -Force | Out-Null

  Start-ScheduledTask -TaskName $TaskName
  Write-Host "Registered and started Windows background service task '$TaskName'."
}

# Register & start the Pine Tree system tray icon by the Windows clock
if (Test-Path $TrayExe) {
  $TrayTaskName = "PineLinkTray"
  $TrayAction = New-ScheduledTaskAction -Execute $TrayExe -WorkingDirectory $InstallDir
  $TrayTrigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
  $TraySettings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -RestartCount 10 `
    -RestartInterval (New-TimeSpan -Minutes 1) `
    -MultipleInstances IgnoreNew
  $TrayPrincipal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited
  Register-ScheduledTask `
    -TaskName $TrayTaskName `
    -Action $TrayAction `
    -Trigger $TrayTrigger `
    -Settings $TraySettings `
    -Principal $TrayPrincipal `
    -Description "PineLink pine-tree system tray icon for status, service management, and transcript history." `
    -Force | Out-Null
  Start-ScheduledTask -TaskName $TrayTaskName
  Write-Host "Started PineLink pine-tree tray icon by the clock."
}

# Wait for HTTP endpoint to come online and initialize local Parakeet model
$healthUrl = "http://127.0.0.1:$Port/health"
$online = $false
$lastResp = $null
for ($i = 0; $i -lt 40; $i++) {
  Start-Sleep -Milliseconds 500
  try {
    $resp = Invoke-RestMethod -Uri $healthUrl -TimeoutSec 2
    if ($resp.ok -eq $true) {
      $online = $true
      $lastResp = $resp
      if ($resp.ready -eq $true -or $resp.loading -eq $false) {
        break
      }
    }
  } catch { }
}
if ($online -and $lastResp) {
  Write-Host "PineLink is ONLINE at $healthUrl"
  $lastResp | ConvertTo-Json -Depth 4
} else {
  Write-Warning "PineLink did not answer at $healthUrl within 20s. Check $DataDir\pinelink.log"
}
