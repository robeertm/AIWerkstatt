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
# Options allowed on read/folders, spelled out in full (git takes unique abbreviations, so only exact words count).
# --x exactly; --x= also --x=<value> (short: -x<value>); --x+ also takes the next word as its value.
# Same list as GIT_ALLOW in gateway.py (a test compares them).
$GitAllow = @{
    'status' = '-s --short -b --branch --porcelain --porcelain= --long -u -u= --untracked-files --untracked-files= --ignored --ignored= -z --show-stash -v --verbose --ahead-behind --no-ahead-behind --renames --no-renames'
    'log' = '--stat --stat= --shortstat --numstat --name-only --name-status --summary -p --patch -u -s --no-patch --format= --pretty= --pretty --oneline --abbrev-commit --no-abbrev-commit --decorate --decorate= --no-decorate --date= --relative-date -w --ignore-all-space --color --color= --no-color --no-ext-diff --no-textconv --diff-filter= -M --find-renames --find-renames= -U= --unified= --word-diff --word-diff= --raw --first-parent --graph --all --branches --tags --remotes -n+ --max-count= --skip= --since= --until= --after= --before= --author= --committer= --grep= -i --regexp-ignore-case --reverse --merges --no-merges --follow -S+ -G+ --pickaxe-all --left-right --cherry-pick --boundary --topo-order --date-order --full-history --simplify-by-decoration --source'
    'show' = '--stat --stat= --shortstat --numstat --name-only --name-status --summary -p --patch -u -s --no-patch --format= --pretty= --pretty --oneline --abbrev-commit --no-abbrev-commit --decorate --decorate= --no-decorate --date= --relative-date -w --ignore-all-space --color --color= --no-color --no-ext-diff --no-textconv --diff-filter= -M --find-renames --find-renames= -U= --unified= --word-diff --word-diff= --raw --first-parent'
    'diff' = '--stat --stat= --shortstat --numstat --name-only --name-status --summary --cached --staged -w --ignore-all-space -b --ignore-space-change --ignore-blank-lines --color --color= --no-color -U= --unified= --word-diff --word-diff= -p --patch -u -R --check --no-ext-diff --no-textconv --minimal --patience --histogram --diff-filter= -M --find-renames --find-renames= -z --raw --exit-code --quiet --merge-base --ignore-submodules --ignore-submodules= --relative --relative= --dirstat --dirstat='
    'blame' = '-L+ -w -e --show-email -s -l -t --porcelain --line-porcelain -M -M= -p --date= --root --show-name -n --show-number -f --show-stats --incremental'
    'ls-files' = '-c --cached -d --deleted -m --modified -o --others -i --ignored --exclude-standard -s --stage -u --unmerged -k --killed -z -t -v --full-name --directory --no-empty-directory --error-unmatch --eol --deduplicate --format='
    'rev-parse' = '--show-toplevel --show-prefix --show-cdup --absolute-git-dir --git-common-dir --is-inside-work-tree --is-inside-git-dir --is-bare-repository --is-shallow-repository --abbrev-ref --abbrev-ref= --short --short= --verify -q --quiet --symbolic --symbolic-full-name --all --branches --tags --remotes --show-object-format --sq --not'
    'describe' = '--tags --all --always --dirty --dirty= --broken --long --abbrev= --exact-match --contains --first-parent --match= --exclude= --candidates='
    'shortlog' = '-s --summary -n --numbered -e --email -c --committer --all --since= --until= --after= --before= --author= --no-merges --merges --format= -w= --group='
    'branch' = '-a -r -v -vv -l --list --all --remotes --verbose --show-current -d -D --delete -m -M --move -f --force --merged --no-merged --contains --no-contains --set-upstream-to= -u+ --unset-upstream --track --no-track --format= --sort= -q --quiet --color --color= --no-color --column --no-column'
    'tag' = '-l --list -n -n= --sort= --contains --no-contains --merged --no-merged --points-at --format= -a --annotate -m+ --message+ -d --delete -f --force --column --no-column -i --ignore-case --color --color='
    'remote' = '-v --verbose -f --tags --no-tags -t+ -m+ --push --add --delete'
    'add' = '-A --all -u --update -f --force -N --intent-to-add -n --dry-run -v --verbose --ignore-errors --no-all --ignore-removal'
    'commit' = '-m+ --message+ -a --all --amend --no-edit --allow-empty --allow-empty-message -q --quiet -v --verbose -s --signoff --no-signoff --no-verify -n --author+ --date+ --fixup= --squash= --only -o --include -i --cleanup= --no-gpg-sign --dry-run --short --porcelain --reset-author --no-status --status'
    'checkout' = '-b+ -B+ --orphan+ -f --force --detach -q --quiet --track --no-track -t --ours --theirs -m --merge --no-overlay --progress --no-progress'
    'switch' = '-c+ -C+ --create+ --force-create+ --orphan+ --detach -d -f --force --discard-changes -q --quiet --track -t --no-track -m --merge --guess --no-guess --progress --no-progress'
    'restore' = '-s+ --source+ -S --staged -W --worktree --ours --theirs -m --merge -q --quiet --no-overlay --overlay --progress --no-progress'
    'reset' = '--hard --soft --mixed --keep --merge -q --quiet --no-refresh'
    'stash' = '-m+ --message+ -u --include-untracked -a --all -k --keep-index --no-keep-index -q --quiet --index --staged -S'
    'merge' = '--no-ff --ff --ff-only --squash --no-squash --abort --continue --quit -m+ --no-edit --no-commit --commit -q --quiet -v --stat --no-stat --allow-unrelated-histories --autostash --no-verify'
    'cherry-pick' = '--continue --abort --skip --quit -n --no-commit --no-edit -m+ --mainline+ --ff --allow-empty --keep-redundant-commits -x'
    'revert' = '--continue --abort --skip --quit -n --no-commit --no-edit -m+ --mainline+'
    'fetch' = '--all --prune -p --prune-tags --tags -t --no-tags -q --quiet -v --verbose --depth+ --deepen= --unshallow --dry-run -f --force --multiple --progress --no-progress --shallow-since='
    'pull' = '--rebase --no-rebase --ff --ff-only --no-ff --no-edit --autostash --no-autostash --prune --tags --no-tags -q --quiet -v --verbose --depth+ --unshallow --squash --no-commit --commit --progress --no-progress --allow-unrelated-histories'
    'push' = '-u --set-upstream --tags --follow-tags --force-with-lease --force-with-lease= --delete -d --dry-run -n -q --quiet -v --verbose --no-verify --atomic --porcelain --all --prune'
    'clone' = '--depth+ -b+ --branch+ --single-branch --no-single-branch --no-tags -q --quiet -v --verbose --no-checkout -n --filter= --progress --no-progress --shallow-since= --sparse'
    'init' = '-q --quiet -b+ --initial-branch+ --object-format='
    'mv' = '-f --force -k -n --dry-run -v --verbose'
    'rm' = '-r -f --force --cached -n --dry-run -q --quiet --ignore-unmatch'
}
$SafeGit = @('--no-pager', '-c', "core.hooksPath=$NoHooks", '-c', 'core.fsmonitor=false', '-c', 'safe.bareRepository=explicit',
    '-c', 'protocol.allow=never', '-c', 'protocol.https.allow=always', '-c', 'protocol.http.allow=always',
    '-c', 'protocol.ssh.allow=always', '-c', 'protocol.git.allow=always', '-c', 'core.pager=cat')
function Get-GitOpt($sub, $a) {
    foreach ($t in ($GitAllow[$sub] -split ' ')) {
        if (-not $t) { continue }
        $k = $t.Substring($t.Length - 1)
        if ($k -ne '+' -and $k -ne '=') { if ($a -ceq $t) { return 'ok' }; continue }
        $b = $t.Substring(0, $t.Length - 1)
        if ($k -eq '+' -and $a -ceq $b) { return 'next' }
        if ($b.StartsWith('--')) { if ($a.StartsWith($b + '=', [StringComparison]::Ordinal)) { return 'ok' } }
        elseif ($a.StartsWith($b, [StringComparison]::Ordinal) -and $a.Length -gt $b.Length) { return 'ok' }
    }
    return ''
}
# Windows PowerShell 5.1 joins native arguments into one command line without escaping quotes: a word with a double
# quote, a trailing backslash or no text at all could split into other words for git, so such words are refused.
function Test-GitQuote($a) {
    if ($a -eq '' -or $a.Contains('"') -or $a.EndsWith('\')) { Refuse 'git words must not be empty, contain a double quote or end with a backslash on this level' }
}
function Test-GitWord($a) {
    if ($a.Contains('::')) { Refuse 'git remote helpers are not allowed on this level' }
    $parts = ($a -replace '\\', '/') -split '/'
    if ($a.StartsWith('/') -or $a.StartsWith('\') -or $a.StartsWith('~') -or $a -match '^[A-Za-z]:' -or $parts -contains '..') { Refuse "git paths must be relative and stay inside the folder ($a)" }
}
function Test-GitArgs($ga) {
    if ($ga.Count -eq 0 -or $ga[0].StartsWith('-')) { Refuse 'git needs a subcommand first' }
    $sub = $ga[0]; $rest = @($ga | Select-Object -Skip 1)
    if ($GitRead -ccontains $sub) { $want = 'read' }
    elseif ($GitList -ccontains $sub) { $want = 'read'; foreach ($a in $rest) { if ($GitListOpts -cnotcontains $a) { $want = 'folders' } } }
    elseif ($GitFolders -ccontains $sub) { $want = 'folders' }
    else { $want = 'full' }
    Need $want
    if ($Level -eq 'full') { return }
    $pos = @(); $skip = $false; $ends = $false
    foreach ($a in $rest) {
        Test-GitQuote $a
        if ($skip) { $skip = $false; continue }
        if ($ends -or $a -eq '-' -or -not $a.StartsWith('-')) { Test-GitWord $a; $pos += $a; continue }
        if ($a -eq '--') { $ends = $true; continue }
        $how = Get-GitOpt $sub $a
        if (-not $how) { Refuse "git option $a is not allowed on this level (spell options out in full, one per word)" }
        if ($how -eq 'next') { $skip = $true }
    }
    if ($sub -eq 'clone' -or $sub -eq 'init') {
        $min = 0; if ($sub -eq 'clone') { $min = 2 }
        if ($pos.Count -lt $min) { Refuse "git $sub needs a folder name (relative, inside the task's folder)" }
        if ($pos.Count -gt 0) { Test-NoGit ($pos[-1] -replace '/', '\') }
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
        $limit = ''
        if (Arg 1) {
            $limit = Get-Checked (Arg 1)
            if (-not (($cwd + '\').StartsWith($limit + '\', [StringComparison]::OrdinalIgnoreCase))) { Refuse "the folder $cwd is outside $limit" }
        }
        $ga = @($A | Select-Object -Skip 2)
        Test-GitArgs $ga
        if (-not (Get-Command git -ErrorAction SilentlyContinue)) { NotFound 'git is not installed on this machine' }
        Set-Location -LiteralPath $cwd
        $env:GIT_TERMINAL_PROMPT = '0'; $env:GIT_EDITOR = 'true'; $env:GIT_SEQUENCE_EDITOR = 'true'; $env:GIT_PAGER = 'cat'
        if ($Level -eq 'full') { & git --no-pager @ga; exit $LASTEXITCODE }
        New-Item -ItemType Directory -Force -Path $NoHooks | Out-Null
        # the whole repository (work tree and git folder) must lie inside the folders: git changes and shows all of it
        $where = @(& git @SafeGit rev-parse --show-toplevel --absolute-git-dir 2>$null)
        if ($LASTEXITCODE -eq 0) {
            foreach ($w in $where) {
                if (-not $w) { continue }
                $wp = [IO.Path]::GetFullPath(($w -replace '/', '\')).TrimEnd('\')
                $ok = $false
                foreach ($r in $Roots) { if (($wp + '\').StartsWith($r + '\', [StringComparison]::OrdinalIgnoreCase)) { $ok = $true } }
                if ($limit -and -not (($wp + '\').StartsWith($limit + '\', [StringComparison]::OrdinalIgnoreCase))) { $ok = $false }
                if (-not $ok) { Refuse "the repository at $cwd reaches outside the shared folder; share the repository's own folder" }
            }
        }
        & git @SafeGit @ga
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
