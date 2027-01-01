<#
.SYNOPSIS
  Install and start the PineLink Windows background service on this computer.
.DESCRIPTION
  Installs PineLink into %LOCALAPPDATA%\PineLink, adds the `pinelink` CLI to your
  user PATH, registers an auto-starting Session-1 background service (Scheduled Task
  "PineLink" with automatic restart on failure so it has full Win32 clipboard,
  SendInput, GPU/DirectML, and Handy model access), and starts it immediately.

  Pass -SystemService to also register a Windows service (`services.msc`) named PineLink that starts
  with the computer. Windows asks for permission once. If that is refused, everything else stays
  installed and PineLink starts at sign-in. Pine Box's install button passes it.
#>
param(
  [switch]$SystemService,
  # F5: everything is made again, also what did not change.
  [switch]$Rebuild,
  [string]$SparkUrl = "",
  [string]$ApiKey = "",
  [int]$Port = 8189,
  # Used by the installer itself, for the part that needs an administrator.
  [switch]$ServiceOnly,
  [string]$ForUser = "",
  [string]$ForData = ""
)

$ErrorActionPreference = "Stop"

# Reinstall from the tray may run the installed script itself. Copying a file
# onto itself is an error in PowerShell, and must not abort that repair.
function Copy-PineLinkFile([string]$Source, [string]$Destination) {
  if ([IO.Path]::GetFullPath($Source).Equals([IO.Path]::GetFullPath($Destination), [StringComparison]::OrdinalIgnoreCase)) { return }
  Copy-Item -LiteralPath $Source -Destination $Destination -Force
}

# --- the Windows service -----------------------------------------------------
# A service cannot type or paste: Windows gives it no desktop. So it starts PineLink's own task on the
# desktop of the user it was installed for, as soon as that user has signed in, and again if it stops.
$HostVersion = "1"
$HostSource = @'
using System;
using System.Collections.Generic;
using System.IO;
using System.Net.Sockets;
using System.Runtime.InteropServices;
using System.ServiceProcess;
using System.Threading;

public class PineLinkHost : ServiceBase
{
    [StructLayout(LayoutKind.Sequential)] struct Session { public int Id; public IntPtr Name; public int State; }
    [DllImport("wtsapi32.dll", SetLastError = true)] static extern bool WTSEnumerateSessions(IntPtr server, int reserved, int version, out IntPtr list, out int count);
    [DllImport("wtsapi32.dll", CharSet = CharSet.Unicode, SetLastError = true)] static extern bool WTSQuerySessionInformation(IntPtr server, int id, int what, out IntPtr text, out int size);
    [DllImport("wtsapi32.dll")] static extern void WTSFreeMemory(IntPtr memory);

    readonly string user, stoppedFile;
    readonly int port;
    readonly ManualResetEvent stop = new ManualResetEvent(false);
    Thread watch;

    public PineLinkHost(string user, string dataDir, int port)
    {
        ServiceName = "PineLink"; CanStop = true; CanShutdown = true;
        this.user = user; this.port = port; stoppedFile = Path.Combine(dataDir, "stopped");
    }

    static string Ask(int session, int what)
    {
        IntPtr text; int size;
        if (!WTSQuerySessionInformation(IntPtr.Zero, session, what, out text, out size)) return "";
        try { return Marshal.PtrToStringUni(text) ?? ""; } finally { WTSFreeMemory(text); }
    }

    // The session this user is signed in to, or -1. An active one is preferred to one that was left.
    public int SignedIn()
    {
        IntPtr list; int count, found = -1;
        if (!WTSEnumerateSessions(IntPtr.Zero, 0, 1, out list, out count)) return -1;
        try
        {
            for (int n = 0; n < count; n++)
            {
                Session s = (Session)Marshal.PtrToStructure(new IntPtr(list.ToInt64() + (long)n * Marshal.SizeOf(typeof(Session))), typeof(Session));
                if (s.State != 0 && s.State != 4) continue;
                if (!string.Equals(Ask(s.Id, 7) + "\\" + Ask(s.Id, 5), user, StringComparison.OrdinalIgnoreCase)) continue;
                if (s.State == 0) return s.Id;
                found = s.Id;
            }
        }
        finally { WTSFreeMemory(list); }
        return found;
    }

    public bool Answers()
    {
        try
        {
            using (TcpClient c = new TcpClient())
            {
                IAsyncResult r = c.BeginConnect("127.0.0.1", port, null, null);
                if (!r.AsyncWaitHandle.WaitOne(1500)) return false;
                c.EndConnect(r); return true;
            }
        }
        catch { return false; }
    }

    static dynamic Task()
    {
        dynamic service = Activator.CreateInstance(Type.GetTypeFromProgID("Schedule.Service"));
        service.Connect();
        return service.GetFolder("\\").GetTask("PineLink");
    }

    public static int TaskState() { return (int)Task().State; }

    // Stopped from the tray icon: stay stopped until started there, or until the next sign-in.
    public bool StoppedByHand(DateTime since) { return File.Exists(stoppedFile) && File.GetLastWriteTimeUtc(stoppedFile) > since; }

    void Watch()
    {
        int session = -1, missed = 0; DateTime since = DateTime.MinValue; bool told = false;
        do
        {
            try
            {
                int now = SignedIn();
                if (now < 0) { session = -1; continue; }
                if (now != session) { session = now; since = DateTime.UtcNow; missed = 2; }  // just signed in: start at once
                if (Answers() || StoppedByHand(since)) { missed = 0; continue; }
                if (++missed < 3) continue;  // an update restarts it by itself within a few seconds
                missed = -6;                 // then give it time to come up
                Task().RunEx(null, 4, session, null);
                EventLog.WriteEntry("Started PineLink for " + user + ".");
                told = false;
            }
            catch (Exception e) { if (!told) { told = true; try { EventLog.WriteEntry("PineLink could not be started: " + e.Message, System.Diagnostics.EventLogEntryType.Warning); } catch { } } }
        } while (!stop.WaitOne(5000));
    }

    protected override void OnStart(string[] args) { stop.Reset(); watch = new Thread(Watch); watch.IsBackground = true; watch.Start(); }
    protected override void OnStop() { stop.Set(); if (watch != null) watch.Join(6000); try { Task().Stop(0); } catch { } }
    protected override void OnShutdown() { stop.Set(); }

    public static void Main(string[] a)
    {
        bool check = a.Length > 0 && a[0] == "/check"; int at = check ? 1 : 0;
        PineLinkHost host = new PineLinkHost(a[at], a[at + 1], int.Parse(a[at + 2]));
        if (check) Console.WriteLine("session=" + host.SignedIn() + " answers=" + host.Answers() + " task=" + TaskState() + " stopped=" + host.StoppedByHand(DateTime.MinValue));
        else ServiceBase.Run(host);
    }
}
'@

# Windows 11 puts every new icon behind the small arrow by the clock. Take this one out of there. Someone who hid
# it by hand keeps it hidden, unless they press install. Returns whether Windows knows the icon yet.
function Show-TrayIcon([string]$Exe, [bool]$Asked, [string]$Root = "HKCU:\Control Panel\NotifyIconSettings", [int]$Tries = 20) {
  if (-not (Test-Path $Root)) { return $true }  # Windows 10 shows it by itself
  for ($i = 0; $i -lt $Tries; $i++) {
    $found = $false
    foreach ($key in @(Get-ChildItem $Root -ErrorAction SilentlyContinue)) {
      $icon = Get-ItemProperty $key.PSPath -ErrorAction SilentlyContinue
      if ("$($icon.ExecutablePath)" -ne $Exe) { continue }
      $found = $true
      if ($null -eq $icon.IsPromoted -or ($Asked -and $icon.IsPromoted -ne 1)) {
        New-ItemProperty -Path $key.PSPath -Name IsPromoted -PropertyType DWord -Value 1 -Force | Out-Null
      }
    }
    if ($found) { return $true }
    Start-Sleep -Milliseconds 500
  }
  return $false
}

function Get-Csc {
  $fw = @("Framework64", "Framework") | ForEach-Object { Join-Path $env:WINDIR "Microsoft.NET\$_\v4.0.30319" } | Where-Object { Test-Path (Join-Path $_ "csc.exe") } | Select-Object -First 1
  if (-not $fw) { throw "The C# compiler that comes with Windows was not found." }
  return (Join-Path $fw "csc.exe")
}

function Build-ServiceHost([string]$Folder) {
  $src = Join-Path $Folder "PineLinkServiceHost.cs"
  Set-Content -Path $src -Value $HostSource -Encoding UTF8
  & (Get-Csc) /nologo /target:exe /optimize+ "/out:$(Join-Path $Folder 'PineLinkServiceHost.exe')" /reference:System.ServiceProcess.dll /reference:Microsoft.CSharp.dll /reference:System.Core.dll $src | Out-Host
  if ($LASTEXITCODE -ne 0) { throw "The PineLink service could not be built." }
}

function Test-ServiceCurrent {
  $have = Get-CimInstance Win32_Service -Filter "Name='PineLink'" -ErrorAction SilentlyContinue
  return [bool]($have -and $have.State -eq "Running" -and $have.StartMode -eq "Auto" -and "$($have.Description)".EndsWith("(v$HostVersion)") -and
    "$($have.PathName)".IndexOf("`"$ForUser`"", [StringComparison]::OrdinalIgnoreCase) -ge 0)
}

# Only this part needs an administrator. It is kept where only administrators can change it.
function Install-PineLinkService {
  $folder = Join-Path $env:ProgramFiles "PineLink"
  New-Item -ItemType Directory -Force -Path $folder | Out-Null
  if (Get-Service PineLink -ErrorAction SilentlyContinue) {
    Stop-Service PineLink -Force -ErrorAction SilentlyContinue
    sc.exe delete PineLink | Out-Null
    for ($i = 0; $i -lt 20 -and (Get-Service PineLink -ErrorAction SilentlyContinue); $i++) { Start-Sleep -Milliseconds 500 }
  }
  Build-ServiceHost $folder
  $run = "`"$(Join-Path $folder 'PineLinkServiceHost.exe')`" `"$ForUser`" `"$ForData`" $Port"
  New-Service -Name PineLink -BinaryPathName $run -StartupType Automatic -DisplayName "PineLink (Live Link)" `
    -Description "Starts PineLink, which runs Live Link and PineSpeak on this computer, when $ForUser signs in, and again if it stops. (v$HostVersion)" | Out-Null
  sc.exe failure PineLink reset= 86400 actions= restart/3000/restart/5000/restart/30000 | Out-Null
  Start-Service PineLink
}

if (-not $ForUser) { $ForUser = "$env:USERDOMAIN\$env:USERNAME" }
if (-not $ForData) { $ForData = Join-Path $env:APPDATA "PineLink" }
if ($ServiceOnly) { Install-PineLinkService; exit 0 }

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$ParentDir = Split-Path -Parent $ScriptDir
# Support running either from repo (pinelink/windows/) or bundled inside PineBox (desktop/pinelink/)
if (Test-Path (Join-Path $ScriptDir "pinelink_service.py")) {
  $PineLinkSrc = $ScriptDir
  $IntegrationsDir = if (Test-Path (Join-Path $ScriptDir "pinespeak-local-asr.py")) { $ScriptDir } else { $ParentDir }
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
Copy-PineLinkFile (Join-Path $PineLinkSrc "pinelink_service.py") (Join-Path $InstallDir "pinelink_service.py")
Copy-PineLinkFile (Join-Path $PineLinkSrc "pinelink_cli.py") (Join-Path $InstallDir "pinelink_cli.py")
Copy-PineLinkFile (Join-Path $PineLinkSrc "pinelink.cmd") (Join-Path $InstallDir "pinelink.cmd")
$LocalBleSrc = Join-Path $PineLinkSrc "local_ble.py"
if (Test-Path $LocalBleSrc) {
  Copy-PineLinkFile $LocalBleSrc (Join-Path $InstallDir "local_ble.py")
}
$BackupSrc = Join-Path $PineLinkSrc "library_backup.py"
if (Test-Path $BackupSrc) {
  Copy-PineLinkFile $BackupSrc (Join-Path $InstallDir "library_backup.py")
}
$ModelsSrc = Join-Path $PineLinkSrc "blender_assets.py"
if (Test-Path $ModelsSrc) {
  Copy-PineLinkFile $ModelsSrc (Join-Path $InstallDir "blender_assets.py")
}
$ProfilerSrc = Join-Path $PineLinkSrc "profiler.html"
if (Test-Path $ProfilerSrc) {
  Copy-PineLinkFile $ProfilerSrc (Join-Path $InstallDir "profiler.html")
}
$ThreeSrc = @(
  (Join-Path $PineLinkSrc "vendor\three.min.js"),
  (Join-Path $IntegrationsDir "vendor\three.min.js"),
  (Join-Path $env:LOCALAPPDATA "PineBoxDesktop\runner\desktop\vendor\three.min.js")
) | Where-Object { Test-Path $_ } | Select-Object -First 1
if ($ThreeSrc) {
  New-Item -ItemType Directory -Force -Path (Join-Path $InstallDir "vendor") | Out-Null
  Copy-PineLinkFile $ThreeSrc (Join-Path $InstallDir "vendor\three.min.js")
}
Copy-PineLinkFile (Join-Path $IntegrationsDir "pinespeak-local-asr.py") (Join-Path $InstallDir "pinespeak-local-asr.py")
Copy-PineLinkFile (Join-Path $IntegrationsDir "pinespeak-live-input.cs") (Join-Path $InstallDir "pinespeak-live-input.cs")
Copy-PineLinkFile $MyInvocation.MyCommand.Path (Join-Path $InstallDir "install-pinelink.ps1")
$TrayCsSrc = @((Join-Path $ScriptDir "PineLinkTray.cs"), (Join-Path $PineLinkSrc "windows\PineLinkTray.cs")) | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $TrayCsSrc) { throw "This PineLink installer is missing the tray application. Download the complete installer from Pine Box and try again." }
$TrayChanged = $Rebuild -or -not (Test-Path (Join-Path $InstallDir "PineLinkTray.exe"))
if ($TrayCsSrc) {
  $TrayOld = Join-Path $InstallDir "PineLinkTray.cs"
  if (-not (Test-Path $TrayOld) -or (Get-FileHash $TrayOld).Hash -ne (Get-FileHash $TrayCsSrc).Hash) { $TrayChanged = $true }
  Copy-PineLinkFile $TrayCsSrc (Join-Path $InstallDir "PineLinkTray.cs")
}
# PineSpeak's own window and desktop widget. They run on the Electron that Pine Box Desktop brings along;
# without it the Notebook opens in Edge.
$RunnerDir = Join-Path $env:LOCALAPPDATA "PineBoxDesktop\runner"
$WindowNames = @("pinespeak-window.cjs", "pinespeak-window-preload.cjs", "pinespeak-clipboard.cjs", "pinespeak-widget-preload.cjs", "pinespeak-widget.html")
$WindowMore = @("pinespeak-voice.html", "pinespeak-menu.html")  # newer; an older Pine Box does not hand it on
$WindowSrc = @((Join-Path $PineLinkSrc "window"), $PineLinkSrc, (Join-Path $RunnerDir "desktop\pinelink")) |
  Where-Object { $d = $_; -not ($WindowNames | Where-Object { -not (Test-Path (Join-Path $d $_)) }) } | Select-Object -First 1
$ElectronDir = Join-Path $RunnerDir "node_modules\electron\dist"
$WindowDir = Join-Path $InstallDir "window"
if ($WindowSrc) {
  $AppDir = Join-Path $WindowDir "resources\app"
  $Ready = Join-Path $WindowDir "ready.txt"
  $Version = if (Test-Path (Join-Path $ElectronDir "version")) { (Get-Content (Join-Path $ElectronDir "version") -Raw).Trim() } else { "" }
  $Have = if (Test-Path $Ready) { (Get-Content $Ready -Raw).Trim() } else { "" }
  $Running = @(Get-Process PineSpeak -ErrorAction SilentlyContinue).Count -gt 0
  if ($Version -and $Version -ne $Have -and -not $Running) {
    Write-Host "Preparing the PineSpeak window ..."
    Remove-Item $Ready -Force -ErrorAction SilentlyContinue
    New-Item -ItemType Directory -Force -Path $WindowDir | Out-Null
    robocopy $ElectronDir $WindowDir /E /XF electron.exe /NFL /NDL /NJH /NJS /NP /R:2 /W:1 | Out-Null
    if ($LASTEXITCODE -lt 8) {
      $WindowExe = Join-Path $WindowDir "PineSpeak.exe"
      Copy-Item -Force (Join-Path $ElectronDir "electron.exe") $WindowExe
      $Rcedit = Join-Path $env:LOCALAPPDATA "PineBoxDesktop\rcedit-x64.exe"
      if (Test-Path $Rcedit) {
        $Dress = @($WindowExe, "--set-version-string", "FileDescription", "PineSpeak", "--set-version-string", "ProductName", "PineSpeak")
        $Pine = Join-Path $InstallDir "pine.ico"
        if (Test-Path $Pine) { $Dress += @("--set-icon", $Pine) }
        try { & $Rcedit $Dress 2>$null | Out-Null } catch { }
      }
      $Have = $Version
    }
    $global:LASTEXITCODE = 0
  }
  New-Item -ItemType Directory -Force -Path $AppDir | Out-Null
  foreach ($Name in ($WindowNames + $WindowMore)) {
    $From = Join-Path $WindowSrc $Name
    if (-not (Test-Path $From)) { $From = Join-Path $RunnerDir "desktop\pinelink\$Name" }
    if (-not (Test-Path $From)) { continue }
    foreach ($To in @((Join-Path $InstallDir $Name), (Join-Path $AppDir $Name))) { if ($From -ne $To) { Copy-Item -Force $From $To } }
  }
  [IO.File]::WriteAllText((Join-Path $AppDir "package.json"), '{"name":"pinespeak","productName":"PineSpeak","version":"1.0.0","main":"pinespeak-window.cjs"}')
  if ($Have) { [IO.File]::WriteAllText($Ready, $Have) }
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
    # Pine Box launches Windows PowerShell 5.1, which has no -AsHashtable.
    # Preserve saved pairing, notebook, and microphone settings on an update.
    $oldConfig = Get-Content $cfgPath -Raw | ConvertFrom-Json
    if (-not ($oldConfig -is [PSCustomObject])) { throw "PineLink config.json must contain an object." }
    foreach ($property in $oldConfig.PSObject.Properties) { $cfg[$property.Name] = $property.Value }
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
      throw "Could not compile PineLinkTray.exe (exit $LASTEXITCODE). PineLink needs its tray application to open PineNote."
    }
  } else { throw "Windows could not find its C# compiler to build the PineLink tray application." }
}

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

Remove-Item (Join-Path $DataDir "stopped") -Force -ErrorAction SilentlyContinue
Start-ScheduledTask -TaskName $TaskName
Write-Host "Registered and started Windows background service task '$TaskName'."

# Register & start the Pine Tree system tray icon by the Windows clock
if (-not (Test-Path $TrayExe)) {
  Write-Host "ICON: not installed. $(if (Test-Path $TrayCs) { 'Windows could not build it' } else { 'This copy of the installer came without it' })."
  throw "The PineLink tray application was not installed. PineNote cannot be opened from the taskbar yet."
} else {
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
  $InThisSession = { @(Get-Process PineLinkTray -ErrorAction SilentlyContinue | Where-Object { $_.SessionId -eq (Get-Process -Id $PID).SessionId }).Count -gt 0 }
  for ($i = 0; $i -lt 10 -and -not (& $InThisSession); $i++) { Start-Sleep -Milliseconds 300 }
  if (-not (& $InThisSession)) { Start-Process $TrayExe -WorkingDirectory $InstallDir -WindowStyle Hidden; Start-Sleep -Milliseconds 1500 }
  if (-not (& $InThisSession)) {
    Write-Host "ICON: not installed. It was built, but it does not start."
    throw "The PineLink tray application did not start in this Windows session."
  } elseif (Show-TrayIcon $TrayExe ([bool]$SystemService)) {
    Write-Host "ICON: installed"
  } else {
    Write-Host "ICON: hidden"
  }
}

if ($SystemService) {
  if (Test-ServiceCurrent) {
    Write-Host "SERVICE: installed"
  } else {
    try {
      $isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
      if ($isAdmin) {
        Install-PineLinkService
      } else {
        $again = "-NoProfile -ExecutionPolicy Bypass -File `"$(Join-Path $InstallDir 'install-pinelink.ps1')`" -ServiceOnly -ForUser `"$ForUser`" -ForData `"$ForData`" -Port $Port"
        $p = Start-Process powershell.exe -ArgumentList $again -Verb RunAs -WindowStyle Hidden -Wait -PassThru
        if ($p.ExitCode -ne 0) { throw "The part that needs an administrator did not finish." }
      }
      if (-not (Test-ServiceCurrent)) { throw "The service is not running." }
      Write-Host "SERVICE: installed"
    } catch {
      # Not fatal: the task above still starts PineLink at sign-in.
      Write-Host "SERVICE: not installed. $($_.Exception.Message)"
    }
  }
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
      if ($Rebuild -or $resp.ready -eq $true -or $resp.loading -eq $false) {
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
