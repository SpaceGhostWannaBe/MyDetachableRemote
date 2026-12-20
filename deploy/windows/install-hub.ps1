# Install or update the TV Commander hub on this Windows PC: the always-on service that hosts
# the web remote and admin panel for every browser and phone on the home network.
#
#   powershell -ExecutionPolicy Bypass -File deploy\windows\install-hub.ps1
#
# Run it elevated (Run as administrator) once, so it can add the firewall rules. Updates work from
# a normal PowerShell.
#
# Everything lives in %USERPROFILE%\TVCommander (or $env:TVC_HUB_HOME):
#   app\    the code (the hub never runs from a git checkout) and run-hub.pyw
#   venv\   its own Python environment
#   data\   settings, pairings, scans and the log. On the first install it starts as a copy of
#           %LOCALAPPDATA%\TVCommander (where "TV Commander.cmd" keeps its data), so TVs stay paired.
# It is deliberately outside AppData: packaged apps (Store/MSIX) see a private copy of AppData, so
# files written there from one app can be invisible to the scheduled task and to everything else.
#
# The "TV Commander hub" scheduled task starts it when you sign in, as you, with no window, and
# run-hub.pyw starts the hub again if it stops. With Windows auto sign-in (Autologon) that is
# every boot. The firewall rules allow port 8765 and TV discovery on private networks only.
#
# Remove with:  powershell -ExecutionPolicy Bypass -File deploy\windows\install-hub.ps1 -Uninstall
param([switch]$Uninstall)
$ErrorActionPreference = "Stop"

$principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
$admin = $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)

$TaskName = "TV Commander hub"
$Root = if ($env:TVC_HUB_HOME) { $env:TVC_HUB_HOME } else { Join-Path $env:USERPROFILE "TVCommander" }
$App = Join-Path $Root "app"
$Venv = Join-Path $Root "venv"
$Data = Join-Path $Root "data"
$Py = Join-Path $Venv "Scripts\python.exe"
$PyW = Join-Path $Venv "Scripts\pythonw.exe"
$Src = Resolve-Path (Join-Path $PSScriptRoot "..\..")
$OldData = Join-Path $env:LOCALAPPDATA "TVCommander"

function Stop-Hub {
    Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='pythonw.exe'" |
        Where-Object { $_.CommandLine -like "*tvcommander --hub*" -or $_.CommandLine -like "*run-hub.pyw*" } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
}

if ($Uninstall) {
    foreach ($n in @($TaskName, "$TaskName (sign-in)")) {
        Unregister-ScheduledTask -TaskName $n -Confirm:$false -ErrorAction SilentlyContinue
    }
    if ($admin) { Get-NetFirewallRule -DisplayName "TV Commander hub*" -ErrorAction SilentlyContinue | Remove-NetFirewallRule }
    Stop-Hub
    Write-Host "Removed the hub task. $Root is kept (delete it to remove the code and data)."
    exit 0
}

# 1. Code
New-Item -ItemType Directory -Force $App, $Data | Out-Null
robocopy (Join-Path $Src "tvcommander") (Join-Path $App "tvcommander") /MIR /XD __pycache__ /NFL /NDL /NJH /NJS /NP | Out-Null
Copy-Item (Join-Path $Src "requirements.txt") $App -Force
Copy-Item (Join-Path $PSScriptRoot "run-hub.pyw") $App -Force

# 2. Data: first install starts from the data "TV Commander.cmd" made (TVs, pairings, scans).
if (-not (Test-Path (Join-Path $Data "devices.json")) -and (Test-Path $OldData)) {
    # Everything except its own venv/app folders and its log.
    Get-ChildItem $OldData | Where-Object { $_.Name -notin @("venv", "app") -and $_.Name -notlike "tvcommander.log*" } |
        ForEach-Object { Copy-Item $_.FullName $Data -Recurse -Force }
    Write-Host "Copied TVs, pairings and settings from $OldData"
}

# 3. Python
if (-not (Test-Path $Py)) {
    if (Get-Command py -ErrorAction SilentlyContinue) { & py -3 -m venv $Venv } else { & python -m venv $Venv }
}
& $Py -m pip install --disable-pip-version-check -q --upgrade pip
& $Py -m pip install --disable-pip-version-check -q -r (Join-Path $App "requirements.txt")

# 4. Task: at sign-in, as this user, no window.
$user = "$env:USERDOMAIN\$env:USERNAME"
$action = New-ScheduledTaskAction -Execute $PyW -Argument "`"$App\run-hub.pyw`""
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $user
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
    -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) `
    -MultipleInstances IgnoreNew
$who = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
$desc = "TV Commander hub: the web remote and admin panel for the home network (http://localhost:8765/)"
$registered = $null
foreach ($n in @($TaskName, "$TaskName (sign-in)")) {
    try {
        Register-ScheduledTask -TaskName $n -Action $action -Trigger $trigger -Settings $settings -Principal $who `
            -Description $desc -Force | Out-Null
        $registered = $n
        break
    } catch {
        # An older task made by an admin can't be replaced without admin; use a second name meanwhile.
        Write-Host "Couldn't register '$n' ($($_.Exception.Message.Trim()))." -ForegroundColor Yellow
    }
}
if (-not $registered) { exit 1 }
if ($registered -eq $TaskName) {
    Unregister-ScheduledTask -TaskName "$TaskName (sign-in)" -Confirm:$false -ErrorAction SilentlyContinue
} else {
    Disable-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue | Out-Null
    Write-Host "Registered as '$registered'. Run this once elevated to replace the older '$TaskName' task." -ForegroundColor Yellow
}

# 5. Firewall (private and domain networks only)
# A venv's python.exe is only a launcher: the process that listens is the base Python it points to,
# so that is the program the rules are for.
$BasePy = (& $Py -c "import sys; print(sys._base_executable)").Trim()
if ($admin) {
    Get-NetFirewallRule -DisplayName "TV Commander hub*" -ErrorAction SilentlyContinue | Remove-NetFirewallRule
    # Answering Windows' "allow Python?" prompt with Cancel leaves inbound Block rules for that Python,
    # and a Block beats every Allow. Remove only those prompt-made Block rules, only for this Python.
    Get-NetFirewallApplicationFilter | Where-Object { $_.Program -eq $BasePy } | Get-NetFirewallRule |
        Where-Object { $_.Action -eq "Block" -and $_.Direction -eq "Inbound" -and $_.Name -like "*Query User*" } |
        ForEach-Object { Write-Host "Removing the firewall's Block rule for $BasePy ($($_.Profile))"; $_ | Remove-NetFirewallRule }
    New-NetFirewallRule -DisplayName "TV Commander hub (web)" -Direction Inbound -Protocol TCP -LocalPort 8765 `
        -Profile Private,Domain -Action Allow | Out-Null
    New-NetFirewallRule -DisplayName "TV Commander hub (discovery)" -Direction Inbound -Program $BasePy `
        -Profile Private,Domain -Action Allow | Out-Null
} else {
    $blocked = Get-NetFirewallApplicationFilter | Where-Object { $_.Program -eq $BasePy } | Get-NetFirewallRule |
        Where-Object { $_.Action -eq "Block" -and $_.Direction -eq "Inbound" -and $_.Enabled -eq "True" }
    if ($blocked -or -not (Get-NetFirewallRule -DisplayName "TV Commander hub (web)" -ErrorAction SilentlyContinue)) {
        Write-Host "Windows Firewall blocks or doesn't yet allow the hub, so phones can't reach it. Run this once elevated." -ForegroundColor Yellow
    }
}

# 6. (Re)start
Stop-ScheduledTask -TaskName $registered -ErrorAction SilentlyContinue
Stop-Hub
Start-ScheduledTask -TaskName $registered
$ok = $false
foreach ($i in 1..40) {
    Start-Sleep -Seconds 2
    try { $info = Invoke-RestMethod "http://127.0.0.1:8765/api/info" -TimeoutSec 2; if ($info.app) { $ok = $true; break } } catch {}
}
$ip = (Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.PrefixOrigin -ne "WellKnown" -and $_.IPAddress -like "192.168.*" } |
       Select-Object -First 1).IPAddress
if ($ok) {
    Write-Host "TV Commander hub is running." -ForegroundColor Green
    Write-Host "Remote: http://$($ip):8765/"
} else {
    $res = (Get-ScheduledTaskInfo -TaskName $registered).LastTaskResult
    Write-Host ("The task is registered but the hub didn't answer yet (task result 0x{0:X}). Log: $Data\tvcommander.log" -f $res) -ForegroundColor Yellow
}
