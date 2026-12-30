<#
.SYNOPSIS
  Stop and unregister the PineLink Windows background service.
#>
$ErrorActionPreference = "SilentlyContinue"

# The service first: it would start PineLink again. Removing it needs an administrator.
if (Get-Service PineLink) {
  $remove = "Stop-Service PineLink -Force; sc.exe delete PineLink; Remove-Item -Recurse -Force (Join-Path `$env:ProgramFiles 'PineLink')"
  Start-Process powershell.exe -ArgumentList "-NoProfile -Command `"$remove`"" -Verb RunAs -WindowStyle Hidden -Wait
}

Stop-ScheduledTask -TaskName "PineLink"
Unregister-ScheduledTask -TaskName "PineLink" -Confirm:$false
Stop-ScheduledTask -TaskName "PineLinkTray"
Unregister-ScheduledTask -TaskName "PineLinkTray" -Confirm:$false

Get-Process PineLinkTray -ErrorAction SilentlyContinue | Stop-Process -Force
foreach ($kind in '*', 'Directory', 'Directory\Background') {
  Remove-Item -LiteralPath "HKCU:\Software\Classes\$kind\shell\SendToPine" -Recurse -Force
}
Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='pythonw.exe'" |
  Where-Object { $_.CommandLine -like "*pinelink_service.py*" } |
  ForEach-Object { Stop-Process -Id $_.ProcessId -Force }

Write-Host "PineLink service and tray icon stopped and unregistered."
