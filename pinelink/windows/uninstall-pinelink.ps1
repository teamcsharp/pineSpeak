<#
.SYNOPSIS
  Stop and unregister the PineLink Windows background service.
#>
$ErrorActionPreference = "SilentlyContinue"

Stop-ScheduledTask -TaskName "PineLink"
Unregister-ScheduledTask -TaskName "PineLink" -Confirm:$false
Stop-ScheduledTask -TaskName "PineLinkTray"
Unregister-ScheduledTask -TaskName "PineLinkTray" -Confirm:$false

sc.exe stop PineLink 2>$null | Out-Null
sc.exe delete PineLink 2>$null | Out-Null

Get-Process PineLinkTray -ErrorAction SilentlyContinue | Stop-Process -Force
foreach ($kind in '*', 'Directory', 'Directory\Background') {
  Remove-Item -LiteralPath "HKCU:\Software\Classes\$kind\shell\SendToPine" -Recurse -Force
}
Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='pythonw.exe'" |
  Where-Object { $_.CommandLine -like "*pinelink_service.py*" } |
  ForEach-Object { Stop-Process -Id $_.ProcessId -Force }

Write-Host "PineLink service and tray icon stopped and unregistered."
