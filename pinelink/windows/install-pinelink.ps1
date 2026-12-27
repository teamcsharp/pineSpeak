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
$PineLinkSrc = Split-Path -Parent $ScriptDir
$RepoRoot = Split-Path -Parent $PineLinkSrc
$InstallDir = Join-Path $env:LOCALAPPDATA "PineLink"
$DataDir = Join-Path $env:APPDATA "PineLink"

New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null
New-Item -ItemType Directory -Force -Path $DataDir | Out-Null

# Locate Python 3.x (prefer pythonw.exe for windowless background service)
$PythonCmd = Get-Command python -ErrorAction SilentlyContinue
if (-not $PythonCmd) {
  throw "Python 3 was not found in PATH. Install Python 3.10+ first."
}
$PythonExe = $PythonCmd.Source
$PythonDir = Split-Path -Parent $PythonExe
$PythonW = Join-Path $PythonDir "pythonw.exe"
if (-not (Test-Path $PythonW)) { $PythonW = $PythonExe }

Write-Host "Installing PineLink to $InstallDir ..."
Copy-Item -Force (Join-Path $PineLinkSrc "pinelink_service.py") (Join-Path $InstallDir "pinelink_service.py")
Copy-Item -Force (Join-Path $PineLinkSrc "pinelink_cli.py") (Join-Path $InstallDir "pinelink_cli.py")
Copy-Item -Force (Join-Path $PineLinkSrc "pinelink.cmd") (Join-Path $InstallDir "pinelink.cmd")
Copy-Item -Force (Join-Path $RepoRoot "integrations\pinespeak-local-asr.py") (Join-Path $InstallDir "pinespeak-local-asr.py")
Copy-Item -Force (Join-Path $RepoRoot "integrations\pinespeak-live-input.cs") (Join-Path $InstallDir "pinespeak-live-input.cs")
Set-Content -Path (Join-Path $InstallDir "python_path.txt") -Value $PythonExe -Encoding ASCII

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
Start-Sleep -Milliseconds 400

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

# Wait for HTTP endpoint to come online
$healthUrl = "http://127.0.0.1:$Port/health"
$online = $false
for ($i = 0; $i -lt 30; $i++) {
  Start-Sleep -Milliseconds 500
  try {
    $resp = Invoke-RestMethod -Uri $healthUrl -TimeoutSec 2
    if ($resp.ok -eq $true) {
      $online = $true
      Write-Host "PineLink is ONLINE at $healthUrl"
      $resp | ConvertTo-Json -Depth 4
      break
    }
  } catch { }
}
if (-not $online) {
  Write-Warning "PineLink did not answer at $healthUrl within 15s. Check $DataDir\pinelink.log"
}
