# AIWerkstatt gate for Windows, protocol 1 (docs/remote-machines.md). Same rules as gate.sh.
#
# Installed by the AIWerkstatt setup file. The key of the paired AIWerkstatt can only start this script (forced command).
# It allows at most the level and the folders written in gate.conf next to it. Requests arrive in SSH_ORIGINAL_COMMAND
# as:  aiw1 <op> <base64 argument>...   ("=" stands for an empty argument).
# Exit codes: 0 done, 64 bad request, 66 not found, 77 refused (stderr starts with "aiw-gate: refused:").
$ErrorActionPreference = 'Stop'
$GateDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$Conf = Join-Path $GateDir 'gate.conf'
$LogFile = Join-Path $GateDir 'gate.log'
$NoHooks = Join-Path $GateDir 'no-hooks'
$HomeR = [IO.Path]::GetFullPath($env:USERPROFILE).TrimEnd('\')
$script:Op = '-'

function Write-GateLog($what) {
    try {
        if ((Test-Path $LogFile) -and ((Get-Item $LogFile).Length -gt 1MB)) { Move-Item -Force $LogFile "$LogFile.1" }
        Add-Content -Path $LogFile -Value ("{0} {1} {2}" -f (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ'), $what, $script:Op)
    } catch {}
}
function Refuse($msg) { [Console]::Error.WriteLine("aiw-gate: refused: $msg"); Write-GateLog 'refused'; exit 77 }
function Bad($msg) { [Console]::Error.WriteLine("aiw-gate: bad request: $msg"); Write-GateLog 'bad'; exit 64 }
function NotFound($msg) { [Console]::Error.WriteLine("aiw-gate: not found: $msg"); exit 66 }

if (-not (Test-Path $Conf)) { Refuse 'gate.conf is missing' }
$Level = ''; $Roots = @(); $Mid = ''
foreach ($line in Get-Content $Conf) {
    if ($line -match '^level=(read|folders|full)$') { $Level = $Matches[1] }
    elseif ($line -match '^root=(.+)$') { $Roots += $Matches[1].TrimEnd('\') }
    elseif ($line -match '^id=(.+)$') { $Mid = $Matches[1] }
}
if (-not $Level) { Refuse 'gate.conf names no level' }
function Rank($l) { switch ($l) { 'read' { 1 } 'folders' { 2 } 'full' { 3 } default { 0 } } }
function Need($l) { if ((Rank $Level) -lt (Rank $l)) { Refuse "this needs access level '$l', the machine allows '$Level'" } }

function Test-RootOk($r) {
    if ($r -match '^[A-Za-z]:\\?$') { return $false }
    if ($r -match '\\\.') { return $false }
    if ($r -ieq $HomeR) { return $false }
    if (($HomeR + '\').StartsWith($r + '\', [StringComparison]::OrdinalIgnoreCase)) { return $false }
    if (($r + '\').StartsWith($HomeR + '\AppData\', [StringComparison]::OrdinalIgnoreCase)) { return $false }
    if ($r -match '^[A-Za-z]:\\(Windows|Program Files|Program Files \(x86\)|ProgramData)(\\|$)') { return $false }
    return $true
}
if ($Level -ne 'full') {
    if ($Roots.Count -eq 0) { Refuse 'gate.conf names no folder' }
    foreach ($r in $Roots) { if (-not (Test-RootOk $r)) { Refuse "folder $r is not allowed (home folder, its parents, hidden or system folders)" } }
}

$req = [string]$env:SSH_ORIGINAL_COMMAND
if ($req -match "[`r`n]") { Bad 'more than one line' }
$tok = @($req -split ' ' | Where-Object { $_ -ne '' })
if ($tok.Count -lt 2 -or $tok[0] -ne 'aiw1') { Bad 'unknown protocol (AIWerkstatt only talks to this key through its gate)' }
$script:Op = $tok[1]
$A = @()
foreach ($t in ($tok | Select-Object -Skip 2)) {
    if ($t -notmatch '^[A-Za-z0-9+/=]+$') { Bad 'arguments must be base64' }
    if ($t -eq '=') { $A += '' } else {
        try { $A += [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($t)) } catch { Bad 'an argument is not base64' }
    }
}
function Arg($i) { if ($A.Count -gt $i) { return $A[$i] } return '' }

function Expand-GatePath($p) {
    if ($p -eq '~') { $p = $HomeR } elseif ($p.StartsWith('~/') -or $p.StartsWith('~\')) { $p = Join-Path $HomeR $p.Substring(2) }
    $p = $p -replace '/', '\'
    if ($p -notmatch '^[A-Za-z]:\\') { Bad 'paths must be absolute' }
    if (('\' + $p + '\') -match '\\\.\.\\') { Refuse "paths must not contain '..'" }
    return [IO.Path]::GetFullPath($p).TrimEnd('\')
}
# every existing part of the path must be a plain folder or file: no junctions, no symbolic links
function Test-NoLinks($p) {
    $cur = $p
    while ($cur -and $cur -notmatch '^[A-Za-z]:$') {
        if (Test-Path -LiteralPath $cur) {
            $it = Get-Item -LiteralPath $cur -Force
            if ($it.Attributes -band [IO.FileAttributes]::ReparsePoint) { Refuse "links and junctions are not followed: $cur" }
        }
        $cur = Split-Path -Parent $cur
    }
}
function Test-Inside($p) {
    if ($Level -eq 'full') { return }
    foreach ($r in $Roots) { if (($p + '\').StartsWith($r + '\', [StringComparison]::OrdinalIgnoreCase)) { return } }
    Refuse "outside the allowed folders: $p"
}
function Test-IsRoot($p) {
    foreach ($r in $Roots) { if (($r + '\').StartsWith($p + '\', [StringComparison]::OrdinalIgnoreCase)) { return $true } }
    return $false
}
function Test-NoGit($p) { if (('\' + $p + '\') -match '\\\.git\\') { Refuse 'nothing named .git may be written' } }
function Get-Checked($p) { $x = Expand-GatePath $p; Test-NoLinks $x; Test-Inside $x; return $x }

$GitRead = 'status','log','diff','show','blame','ls-files','rev-parse','describe','shortlog'
$GitList = 'branch','tag','remote'
$GitListOpts = '-a','-r','-v','-vv','-l','--list','--all','--remotes','--verbose'
$GitFolders = 'add','commit','checkout','switch','restore','reset','stash','merge','cherry-pick','revert','fetch','pull','push','clone','init','mv','rm'
$GitDenyExact = '-c','-C','--no-index','--ext-diff','--textconv','-F','--file','--exec','-x'
$GitDenyPrefix = '--git-dir','--work-tree','--exec-path','--upload-pack','--receive-pack','--template','--separate-git-dir','--output','--file=','--pathspec-from-file','--exec=','--config','--namespace','--super-prefix'
function Test-GitArgs($ga) {
    if ($ga.Count -eq 0 -or $ga[0].StartsWith('-')) { Refuse 'git needs a subcommand first' }
    $sub = $ga[0]; $rest = @($ga | Select-Object -Skip 1)
    if ($GitRead -contains $sub) { $want = 'read' }
    elseif ($GitList -contains $sub) { $want = 'read'; foreach ($a in $rest) { if ($GitListOpts -notcontains $a) { $want = 'folders' } } }
    elseif ($GitFolders -contains $sub) { $want = 'folders' }
    else { $want = 'full' }
    Need $want
    if ($Level -eq 'full') { return }
    $pos = @()
    foreach ($a in $rest) {
        if ($GitDenyExact -contains $a -or ($a.StartsWith('-F') -and $a -ne '-F')) { Refuse "git option $a is not allowed on this level" }
        foreach ($pre in $GitDenyPrefix) { if ($a.StartsWith($pre)) { Refuse "git option $a is not allowed on this level" } }
        if ($a.Contains('::')) { Refuse 'git remote helpers are not allowed on this level' }
        if ((@('fetch','pull','clone') -contains $sub -and $a.StartsWith('-u')) -or ($sub -eq 'commit' -and $a.StartsWith('-t'))) { Refuse "git option $a is not allowed on this level" }
        if (-not $a.StartsWith('-')) { $pos += $a }
    }
    if ($sub -eq 'clone' -or $sub -eq 'init') {
        $min = 0; if ($sub -eq 'clone') { $min = 2 }
        if ($pos.Count -lt $min) { Refuse "git $sub needs a folder name (relative, inside the task's folder)" }
        if ($pos.Count -gt 0) {
            $last = $pos[-1] -replace '/', '\'
            if ($last -match '^[A-Za-z]:' -or $last.StartsWith('\') -or $last.StartsWith('~') -or (('\' + $last + '\') -match '\\\.\.\\')) { Refuse "git ${sub}: the folder must be relative and stay inside" }
            Test-NoGit $last
        }
    }
}

Write-GateLog 'req'
switch ($script:Op) {
    'hello' {
        $git = if (Get-Command git -ErrorAction SilentlyContinue) { 'yes' } else { 'no' }
        "gate=1`nlevel=$Level`nid=$Mid`nuser=$env:USERNAME`nhome=$HomeR`nos=Windows`nhost=$env:COMPUTERNAME`ngit=$git"
        foreach ($r in $Roots) { "root=$r" }
        exit 0
    }
    'ls' {
        Need 'read'; $p = Get-Checked (Arg 0)
        if (-not (Test-Path -LiteralPath $p)) { NotFound $p }
        $items = if ((Get-Item -LiteralPath $p -Force).PSIsContainer) { Get-ChildItem -LiteralPath $p -Force | Select-Object -First 2000 } else { @(Get-Item -LiteralPath $p -Force) }
        foreach ($it in $items) {
            $t = if ($it.Attributes -band [IO.FileAttributes]::ReparsePoint) { 'l' } elseif ($it.PSIsContainer) { 'd' } else { 'f' }
            $size = if ($it.PSIsContainer) { 0 } else { $it.Length }
            $mt = [int][double]::Parse((Get-Date $it.LastWriteTimeUtc -UFormat %s))
            "{0}`t{1}`t{2}`t{3}" -f $t, $size, $mt, $it.Name
        }
        exit 0
    }
    'read' {
        Need 'read'; $p = Get-Checked (Arg 0)
        if (-not (Test-Path -LiteralPath $p -PathType Leaf)) { NotFound $p }
        $max = 1048576; if ((Arg 1) -match '^\d+$') { $max = [Math]::Min([long](Arg 1), 52428800) }
        $fs = [IO.File]::OpenRead($p); $buf = New-Object byte[] ([Math]::Min($max, $fs.Length))
        $n = $fs.Read($buf, 0, $buf.Length); $fs.Close()
        $out = [Console]::OpenStandardOutput(); $out.Write($buf, 0, $n); $out.Flush()
        exit 0
    }
    'write' {
        Need 'folders'; $p = Get-Checked (Arg 0); Test-NoGit $p
        if (Test-IsRoot $p) { Refuse 'the allowed folder itself cannot be replaced' }
        if (Test-Path -LiteralPath $p -PathType Container) { Refuse "a folder is in the way: $p" }
        $in = [Console]::OpenStandardInput(); $fs = [IO.File]::Create($p); $in.CopyTo($fs); $fs.Close()
        exit 0
    }
    'mkdir' {
        Need 'folders'; $p = Get-Checked (Arg 0); Test-NoGit $p
        New-Item -ItemType Directory -Force -Path $p | Out-Null
        exit 0
    }
    'rm' {
        Need 'folders'; $p = Get-Checked (Arg 0); Test-NoGit $p
        if (Test-IsRoot $p) { Refuse 'the allowed folder itself cannot be deleted' }
        if (-not (Test-Path -LiteralPath $p)) { NotFound $p }
        Remove-Item -LiteralPath $p -Recurse -Force
        exit 0
    }
    'mv' {
        Need 'folders'; $s = Get-Checked (Arg 0); $d = Get-Checked (Arg 1); Test-NoGit $s; Test-NoGit $d
        if ((Test-IsRoot $s) -or (Test-IsRoot $d)) { Refuse 'the allowed folder itself cannot be moved' }
        if (-not (Test-Path -LiteralPath $s)) { NotFound $s }
        if (Test-Path -LiteralPath $d) { Refuse "the target exists already: $d" }
        Move-Item -LiteralPath $s -Destination $d
        exit 0
    }
    'git' {
        Need 'read'; $cwd = Get-Checked (Arg 0)
        if (-not (Test-Path -LiteralPath $cwd -PathType Container)) { Refuse "not a folder: $cwd" }
        $ga = @($A | Select-Object -Skip 1)
        Test-GitArgs $ga
        if (-not (Get-Command git -ErrorAction SilentlyContinue)) { NotFound 'git is not installed on this machine' }
        Set-Location -LiteralPath $cwd
        $env:GIT_TERMINAL_PROMPT = '0'; $env:GIT_EDITOR = 'true'; $env:GIT_SEQUENCE_EDITOR = 'true'; $env:GIT_PAGER = 'cat'
        if ($Level -eq 'full') { & git --no-pager @ga; exit $LASTEXITCODE }
        New-Item -ItemType Directory -Force -Path $NoHooks | Out-Null
        & git --no-pager -c "core.hooksPath=$NoHooks" -c core.fsmonitor=false -c protocol.file.allow=never -c protocol.ext.allow=never -c core.pager=cat @ga
        exit $LASTEXITCODE
    }
    'exec' {
        Need 'full'; $cwd = Expand-GatePath (Arg 0)
        if (-not (Test-Path -LiteralPath $cwd -PathType Container)) { Refuse "not a folder: $cwd" }
        $cmd = Arg 1; if (-not $cmd) { Bad 'no command' }
        $t = 600; if ((Arg 2) -match '^\d+$') { $t = [int](Arg 2) }
        $psi = New-Object Diagnostics.ProcessStartInfo 'powershell.exe'
        $psi.Arguments = '-NoProfile -NonInteractive -EncodedCommand ' + [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($cmd))
        $psi.WorkingDirectory = $cwd; $psi.UseShellExecute = $false
        $proc = [Diagnostics.Process]::Start($psi)
        if (-not $proc.WaitForExit($t * 1000)) { $proc.Kill(); [Console]::Error.WriteLine("aiw-gate: time limit of $t s reached"); exit 124 }
        exit $proc.ExitCode
    }
    'unpair' {
        foreach ($ak in @((Join-Path $HomeR '.ssh\authorized_keys'), (Join-Path $env:ProgramData 'ssh\administrators_authorized_keys'))) {
            if ($Mid -and (Test-Path $ak)) {
                try { $keep = @(Get-Content $ak | Where-Object { $_ -notlike "*aiwerkstatt-$Mid*" }); Set-Content -Path $ak -Value $keep } catch {}
            }
        }
        'unpaired'
        Start-Job -ScriptBlock { param($d) Start-Sleep 2; Remove-Item -Recurse -Force $d } -ArgumentList $GateDir | Out-Null
        exit 0
    }
    default { Bad "unknown operation: $($script:Op)" }
}
