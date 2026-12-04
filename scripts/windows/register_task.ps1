# Registers a Windows Task Scheduler job that runs the curator every 4 hours.
# Run in PowerShell from the repo folder:  powershell -ExecutionPolicy Bypass -File scripts\windows\register_task.ps1
$repo = (Resolve-Path "$PSScriptRoot\..\..").Path
$bat = Join-Path $repo "scripts\windows\run.bat"
$action = New-ScheduledTaskAction -Execute $bat -WorkingDirectory $repo
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).Date.AddHours(1) `
    -RepetitionInterval (New-TimeSpan -Hours 4) -RepetitionDuration (New-TimeSpan -Days 3650)
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -DontStopIfGoingOnBatteries `
    -AllowStartIfOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 3) -MultipleInstances IgnoreNew
# Runs only while you are logged in, so the browser and Claude Code can use your session.
Register-ScheduledTask -TaskName "SocialScienceCurator" -Action $action -Trigger $trigger `
    -Settings $settings -Description "Collect, rank, translate and post social science tweets" -Force
Write-Host "Registered. Runs at 01:00, 05:00, 09:00, 13:00, 17:00, 21:00 local time."
Write-Host "Remove with: Unregister-ScheduledTask -TaskName SocialScienceCurator"
