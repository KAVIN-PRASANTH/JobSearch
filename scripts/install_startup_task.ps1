param(
    [string]$TaskName = "JobHunterContinuous",
    [string]$ProjectDir = (Resolve-Path "$PSScriptRoot\..").Path
)

$PythonExe = Join-Path $ProjectDir ".venv\Scripts\python.exe"
if (-not (Test-Path $PythonExe)) {
    Write-Error "Virtual environment not found at $PythonExe"
    exit 1
}

$Action = New-ScheduledTaskAction -Execute $PythonExe -Argument "main.py" -WorkingDirectory $ProjectDir
$Trigger = New-ScheduledTaskTrigger -AtLogOn
$Settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 2)

Register-ScheduledTask -TaskName $TaskName -Action $Action -Trigger $Trigger -Settings $Settings -Description "Runs Job Hunter local job discovery, AI matching, WhatsApp alerts, and dashboard." -Force
Write-Host "Registered Windows Scheduled Task '$TaskName' pointing to $ProjectDir\main.py"

