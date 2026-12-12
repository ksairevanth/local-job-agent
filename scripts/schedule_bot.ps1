$repo = Split-Path -Parent $PSScriptRoot
$pythonw = Join-Path $repo "venv\Scripts\pythonw.exe"

$action = New-ScheduledTaskAction -Execute $pythonw -Argument "src\agent.py bot" -WorkingDirectory $repo
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
    -RestartCount 5 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero)

Register-ScheduledTask -TaskName "JobAgentBot" -Action $action -Trigger $trigger -Settings $settings `
    -Description "Job agent Telegram bot (commands, alerts, approve queue)" -Force
