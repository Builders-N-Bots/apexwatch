# Registers a Scheduled Task that runs apexwatch at logon (hidden window, auto-restart on failure).
$AppDir = Resolve-Path (Join-Path $PSScriptRoot "..\..")
$Exe = Join-Path $AppDir ".venv\Scripts\apexwatch.exe"
$Action = New-ScheduledTaskAction -Execute $Exe -Argument "run -c `"$AppDir\config.yaml`"" -WorkingDirectory $AppDir
$Trigger = New-ScheduledTaskTrigger -AtLogOn
$Settings = New-ScheduledTaskSettingsSet -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit 0 -Hidden -StartWhenAvailable
Register-ScheduledTask -TaskName "apexwatch" -Action $Action -Trigger $Trigger -Settings $Settings -RunLevel Limited -Force | Out-Null
Start-ScheduledTask -TaskName "apexwatch"
Write-Host "task 'apexwatch' registered and started. Dashboard: http://localhost:8080  Logs: see config general.log_file"
