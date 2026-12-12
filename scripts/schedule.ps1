$repo = Split-Path -Parent $PSScriptRoot
$python = Join-Path $repo "venv\Scripts\pythonw.exe"

$action = New-ScheduledTaskAction -Execute $python -Argument "src\run.py" -WorkingDirectory $repo
$triggers = "09:00", "14:00", "19:00" | ForEach-Object { New-ScheduledTaskTrigger -Daily -At $_ }
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -DontStopIfGoingOnBatteries `
    -AllowStartIfOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 1)

Register-ScheduledTask -TaskName "JobAgent" -Action $action -Trigger $triggers -Settings $settings `
    -Description "Job agent: find, score and export jobs (never applies)" -Force
