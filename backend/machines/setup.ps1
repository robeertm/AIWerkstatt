# AIWerkstatt: add this Windows computer as a machine (docs/remote-machines.md).
# Made for ONE machine; the pairing code inside works once and only for 30 minutes. It switches on the built-in
# OpenSSH Server of Windows (needs administrator rights once), installs a small gate in %USERPROFILE%\.aiwerkstatt\<id>
# and adds ONE key line bound to that gate. To undo: "Remove access" on the Machines page.
$ErrorActionPreference = 'Stop'
$AiwUrl = @@URL@@
$AiwCode = @@CODE@@
$AiwId = @@ID@@
$AiwName = @@NAME@@
$AiwLevel = @@LEVEL@@
$AiwKey = @@KEY@@
$AiwFolders = @(@@FOLDERS@@)
$GateText = @'
@@GATE@@
'@

function Stop-Setup($msg) { Write-Host ""; Write-Host "AIWerkstatt: $msg" -ForegroundColor Red; Write-Host 'Nothing else was changed.'; Read-Host 'Press Enter to close' | Out-Null; exit 1 }
Write-Host "AIWerkstatt: adding this computer as `"$AiwName`" (access: $AiwLevel)"
$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $isAdmin) { Stop-Setup 'Administrator rights are needed once to switch on the SSH server. Start the file again and allow the prompt.' }

# ---- 1. OpenSSH Server (built into Windows 10 1809 and later)
try {
    $cap = Get-WindowsCapability -Online | Where-Object Name -like 'OpenSSH.Server*' | Select-Object -First 1
    if ($cap -and $cap.State -ne 'Installed') { Write-Host 'Installing the OpenSSH Server of Windows ...'; Add-WindowsCapability -Online -Name $cap.Name | Out-Null }
    Set-Service -Name sshd -StartupType Automatic
    Start-Service sshd
    if (-not (Get-NetFirewallRule -Name 'OpenSSH-Server-In-TCP' -ErrorAction SilentlyContinue)) {
        New-NetFirewallRule -Name 'OpenSSH-Server-In-TCP' -DisplayName 'OpenSSH Server (sshd)' -Enabled True -Direction Inbound -Protocol TCP -Action Allow -LocalPort 22 | Out-Null
    }
} catch { Stop-Setup "The SSH server could not be switched on: $($_.Exception.Message)" }

# ---- 2. folders
$HomeR = [IO.Path]::GetFullPath($env:USERPROFILE).TrimEnd('\')
function Test-RootOk($r) {
    if ($r -match '^[A-Za-z]:\\?$' -or $r -match '\\\.' -or $r -ieq $HomeR) { return $false }
    if (($HomeR + '\').StartsWith($r + '\', [StringComparison]::OrdinalIgnoreCase)) { return $false }
    if (($r + '\').StartsWith($HomeR + '\AppData\', [StringComparison]::OrdinalIgnoreCase)) { return $false }
    if ($r -match '^[A-Za-z]:\\(Windows|Program Files|Program Files \(x86\)|ProgramData)(\\|$)') { return $false }
    return $true
}
$Roots = @()
foreach ($f in $AiwFolders) {
    if (-not $f) { continue }
    if ($f -eq '~') { $f = $HomeR } elseif ($f.StartsWith('~/') -or $f.StartsWith('~\')) { $f = Join-Path $HomeR $f.Substring(2) }
    $f = [IO.Path]::GetFullPath(($f -replace '/', '\')).TrimEnd('\')
    if (-not (Test-Path -LiteralPath $f)) {
        $a = Read-Host "Folder $f does not exist. Create it? [Y/n]"
        if ($a -match '^[Nn]') { Stop-Setup "Folder $f does not exist." }
        New-Item -ItemType Directory -Force -Path $f | Out-Null
    }
    if ($AiwLevel -ne 'full' -and -not (Test-RootOk $f)) { Stop-Setup "Folder $f cannot be shared on this level (the home folder itself, its parents, hidden or system folders). Pick a project folder." }
    $Roots += $f
}
if ($AiwLevel -ne 'full' -and $Roots.Count -eq 0) { Stop-Setup 'No folder was named.' }

# ---- 3. gate
$G = Join-Path $HomeR ".aiwerkstatt\$AiwId"
New-Item -ItemType Directory -Force -Path (Join-Path $G 'no-hooks') | Out-Null
Set-Content -Path (Join-Path $G 'gate.ps1') -Value $GateText -Encoding UTF8
$conf = @("id=$AiwId", "level=$AiwLevel") + ($Roots | ForEach-Object { "root=$_" })
Set-Content -Path (Join-Path $G 'gate.conf') -Value $conf -Encoding ASCII
icacls $G /inheritance:r /grant:r "$($env:USERNAME):(OI)(CI)F" /grant:r 'SYSTEM:(OI)(CI)F' | Out-Null

# ---- 4. the key line (administrators use the shared file of the SSH server)
$gatePath = Join-Path $G 'gate.ps1'
$line = "command=`"powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File \`"$gatePath\`"`",no-port-forwarding,no-agent-forwarding,no-X11-forwarding,no-pty $AiwKey"
$ak = Join-Path $env:ProgramData 'ssh\administrators_authorized_keys'
$keep = @(); if (Test-Path $ak) { $keep = @(Get-Content $ak | Where-Object { $_ -notlike "*aiwerkstatt-$AiwId*" }) }
Set-Content -Path $ak -Value ($keep + $line) -Encoding ASCII
icacls $ak /inheritance:r /grant 'Administrators:F' /grant 'SYSTEM:F' | Out-Null

# ---- 5. report back
$keys = @(Get-ChildItem (Join-Path $env:ProgramData 'ssh') -Filter 'ssh_host_*_key.pub' -ErrorAction SilentlyContinue | ForEach-Object { ((Get-Content $_.FullName -Raw).Trim() -split ' ')[0..1] -join ' ' })
if ($keys.Count -eq 0) { Stop-Setup 'The SSH host keys of this computer could not be read.' }
$addrs = @(Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue | Where-Object { $_.IPAddress -notlike '127.*' -and $_.IPAddress -notlike '169.254.*' } | ForEach-Object { $_.IPAddress })
$report = [ordered]@{ code = $AiwCode; id = $AiwId; gate = 1; level = $AiwLevel; user = $env:USERNAME; home = $HomeR;
    hostname = $env:COMPUTERNAME; os = 'Windows ' + [Environment]::OSVersion.Version.ToString(); port = 22;
    roots = @($Roots); addresses = @($addrs); host_keys = @($keys) }
$json = $report | ConvertTo-Json -Compress
Write-Host ''
Write-Host 'Host key fingerprints of this computer (the Machines page shows the same):'
foreach ($k in Get-ChildItem (Join-Path $env:ProgramData 'ssh') -Filter 'ssh_host_*_key.pub') { & ssh-keygen.exe -lf $k.FullName 2>$null | ForEach-Object { '  ' + $_ } }
try {
    Invoke-RestMethod -Uri "$AiwUrl/api/machines/pair" -Method Post -Body $json -ContentType 'application/json' -Headers @{ Authorization = 'Bearer aiw-pairing' } -TimeoutSec 20 | Out-Null
    Write-Host ''
    Write-Host "Done. AIWerkstatt knows this computer now as `"$AiwName`"; the Machines page shows when it is reachable." -ForegroundColor Green
} catch {
    Write-Host ''
    Write-Host "AIWerkstatt could not be reached at $AiwUrl from this computer."
    Write-Host 'Copy the next line into the field "Reply from the machine" on the Machines page:'
    Write-Host ''
    Write-Host ('AIW-PAIR-REPLY:' + [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($json)))
}
Read-Host 'Press Enter to close' | Out-Null
