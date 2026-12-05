# PowerShell Script to register or unregister Windows Scheduled Tasks for Pre-Market Momentum Scanner & Follow-Through Tracker
param (
    [switch]$Uninstall,
    [string]$Time = "14:30",        # 14:30 CET/CEST corresponds to 08:30 AM EST/EDT (US Pre-Market)
    [string]$TrackerTime = "22:10"  # 22:10 CET/CEST corresponds to 04:10 PM EST/EDT (US Market Close)
)

$ScannerTaskName = "Antigravity_Premarket_Gappers_Scanner"
$TrackerTaskName = "Antigravity_Follow_Through_Tracker"
$ProjectRoot = Resolve-Path (Join-Path $PSScriptRoot "..")
$ScannerBatchFile = Join-Path $ProjectRoot "scripts\run_scanner.bat"
$TrackerBatchFile = Join-Path $ProjectRoot "scripts\run_tracker.bat"

if ($Uninstall) {
    foreach ($t in @($ScannerTaskName, $TrackerTaskName)) {
        Write-Host "Unregistering scheduled task '$t'..." -ForegroundColor Yellow
        Unregister-ScheduledTask -TaskName $t -Confirm:$false -ErrorAction SilentlyContinue
        Write-Host "Task '$t' removed." -ForegroundColor Green
    }
    exit 0
}

$Settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Minutes 30)

Write-Host "Configuring Windows Scheduled Tasks..." -ForegroundColor Cyan
Write-Host "Project Root: $ProjectRoot"

# 1. Morning Pre-Market Scanner (08:30 AM EST)
$ScannerAction = New-ScheduledTaskAction -Execute $ScannerBatchFile -WorkingDirectory $ProjectRoot
$ScannerTrigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday, Tuesday, Wednesday, Thursday, Friday -At $Time
Register-ScheduledTask -TaskName $ScannerTaskName -Action $ScannerAction -Trigger $ScannerTrigger -Settings $Settings -Description "Automated 8:30 AM EST Pre-Market Small-Cap Momentum Gappers Scanner" -Force | Out-Null
Write-Host "[+] Registered '$ScannerTaskName' -> $Time (Mon-Fri)" -ForegroundColor Green

# 2. End-of-Day Follow-Through Tracker (04:10 PM EST)
$TrackerAction = New-ScheduledTaskAction -Execute $TrackerBatchFile -WorkingDirectory $ProjectRoot
$TrackerTrigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday, Tuesday, Wednesday, Thursday, Friday -At $TrackerTime
Register-ScheduledTask -TaskName $TrackerTaskName -Action $TrackerAction -Trigger $TrackerTrigger -Settings $Settings -Description "Automated 4:10 PM EST Market-Close Small-Cap Follow-Through Tracker" -Force | Out-Null
Write-Host "[+] Registered '$TrackerTaskName' -> $TrackerTime (Mon-Fri)" -ForegroundColor Green

Write-Host "`nTo verify: Get-ScheduledTask -TaskName 'Antigravity_*'"
