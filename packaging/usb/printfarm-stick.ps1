# printfarm-stick: makes an installer USB stick for a Linux printfarm machine with no internet (scenario B in
# docs/design/installer-docker.md, step I3b). Run it on a Windows PC that is online:
#
#   powershell -ExecutionPolicy Bypass -File printfarm-stick.ps1
#
# The screen (operator 2026-12-18, docs/operations/install-usb.md): two questions with a default (which Linux
# computer; the add-ons as a yes/no list), the choice of stick, "Ready to make the stick", one progress line with
# the total and the time left, and what to do next. Everything technical goes to printfarm-stick.txt on the stick.
# At the keyboard it waits instead of stopping when it can: for a stick to be put in, for a stick the Linux computer
# cannot read (which it offers to format as exFAT, default no, as administrator), and for the internet to come back.
#
# It fetches printfarm's files from the release of its own version (SHA256SUMS signed with the release key, checked
# with OpenSSL 3 where there is one, else with the ssh-keygen that comes with Windows and SHA256SUMS.sshsig),
# Docker's own packages from download.docker.com (each checked against the checksum in Docker's package list; the
# installer checks Docker's signature on the list before it installs anything), and with automatic slicing
# printfarm's slicer image from ghcr.io into slicer, and the OrcaSlicer AppImage it uses, locked in slicer.txt, into
# third-party. The full OrcaSlicer for the browser (lscr.io/linuxserver/orcaslicer) only when chosen. The images need
# tar, which comes with Windows 10 and later. The camera add-on (ffmpeg, locked in ffmpeg.txt) goes into
# third-party/ffmpeg/<processor> with its licence and where its source code is. "-Help" says what it does.
#
# Written for the PowerShell that comes with Windows (5.1) and for PowerShell 7, in ASCII only (5.1 reads a file
# without a BOM as ANSI).
# Settings: -System (ubuntu, debian, ubuntu-24.04, ubuntu-26.04, debian-12, debian-13, pios, all or desktop, default
# all), -Arch (amd64, arm64 or both, default both), -Orca (no or yes, default no), -Slicer (yes or no, default yes),
# -Camera (yes or no, default yes), -Desktop (mac-arm64, mac-amd64, windows or any: which Mac or Windows PC, for
# -System desktop), -DockerDesktop (no, yes for that computer, mac-arm64, mac-amd64 or windows, default no), -Dest,
# -SubDir (the folder's place on the stick, when it is copied onto one later) and -Yes.
# For a Mac or a Windows PC (-System desktop, operator 2026-12-18): no Docker packages; the installers of the one-line
# way and the files to double-click, printfarm-install-mac.command and printfarm-install-windows.cmd, at the top.
# Keep it in step with printfarm-stick.sh.
param(
  [string]$System = $env:PRINTFARM_STICK_SYSTEM,
  [string]$Arch = $env:PRINTFARM_STICK_ARCH,
  [string]$Orca = $env:PRINTFARM_STICK_ORCA,
  [string]$Slicer = $env:PRINTFARM_STICK_SLICER,
  [string]$Camera = $env:PRINTFARM_STICK_CAMERA,
  [string]$Desktop = $env:PRINTFARM_STICK_DESKTOP,
  [string]$DockerDesktop = $env:PRINTFARM_STICK_DOCKER_DESKTOP,
  [string]$Way = $env:PRINTFARM_STICK_WAY,
  [string]$Dest = $env:PRINTFARM_STICK_DEST,
  [string]$SubDir = $env:PRINTFARM_STICK_SUBDIR,
  [switch]$Yes,
  [switch]$Help
)
$ErrorActionPreference = 'Stop'
if ($Help) {
  @(
    'Make an installer USB stick: printfarm in Docker, for a computer with no internet.',
    '',
    '  powershell -ExecutionPolicy Bypass -File printfarm-stick.ps1',
    '',
    'Run it on a Windows PC that is online. It asks which computer will run printfarm (press Enter for any:',
    'Linux, a Mac or a Windows PC),',
    'and the add-ons as a list (press Enter for automatic slicing and the camera add-on, not OrcaSlicer in the browser),',
    'then fetches what they need, checked against their checksums:',
    '  printfarm-install-linux.sh, printfarm-docker-<version>\   printfarm, from its release page',
    '  docker\        Docker''s own packages (and iptables and nftables for Debian)',
    '  slicer\        printfarm''s slicer for automatic slicing, from ghcr.io',
    '  third-party\   the OrcaSlicer it uses, and ffmpeg for the cameras of X1, H2 and P2S printers, from GitHub',
    'For any Linux computer, with automatic slicing and the camera, that is about 1.9 GB. Making the stick is the only',
    'step that uses the internet. What it did, file by file, is in printfarm-stick.txt on the stick.',
    '',
    'For a Mac or a Windows PC (choice 3, or -System desktop): printfarm runs in Docker Desktop there, which must be',
    'installed first. The stick gets printfarm and the add-ons, as for Linux, and printfarm-install-mac.command and',
    'printfarm-install-windows.cmd to double-click. It asks which one (-Desktop mac-arm64, mac-amd64, windows, or any',
    'for all of them), and fetches the add-ons for that computer''s processor only. Docker Desktop''s installer only',
    'when asked (-DockerDesktop yes for that computer, or mac-arm64, mac-amd64 or windows).',
    '',
    'A smaller stick for one kind of computer (about 750 MB): choose "Choose one Linux system to save space", or say which, for example',
    '  powershell -ExecutionPolicy Bypass -File printfarm-stick.ps1 -System ubuntu -Arch amd64',
    '-System: ubuntu, debian, ubuntu-24.04, ubuntu-26.04, debian-12, debian-13, pios, all or desktop (default all).',
    '-Arch: amd64 (an ordinary PC), arm64 (a Raspberry Pi) or both (default both).',
    'Other files on the same stick: printfarm may go into a folder of its own on the stick. The steps it writes then',
    'name that folder; it finds the folder by itself when it writes to the stick. For a folder made on this computer and',
    'copied onto a stick later, say where it will be: -SubDir printfarm (or Course\printfarm; \ for the top). Without',
    'it, the steps work wherever on the stick the files are copied.',
    'The add-ons without questions: -Slicer yes or no, -Orca yes or no, -Camera yes or no.',
    'Without a keyboard: also -Yes; then it never waits, and never formats a stick.'
  ) | ForEach-Object { Write-Host $_ }
  exit 0
}
[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
Add-Type -AssemblyName System.Net.Http

$Source = 'https://download.docker.com/linux'
$Pkgs = @('containerd.io', 'docker-ce', 'docker-ce-cli', 'docker-buildx-plugin', 'docker-compose-plugin')
# Docker needs iptables and nftables from the system. Ubuntu has both. Debian and Raspberry Pi OS may lack
# them (Raspberry Pi OS lacks iptables), so for those the tool also brings the two and what they depend on,
# from Debian's own package source. The installer installs only the ones the machine does not have.
$SysSource = 'https://deb.debian.org/debian'
$SysRoots = @('iptables', 'nftables')
# The full OrcaSlicer in the browser: LinuxServer.io's image, fetched from its registry by the person who
# runs this. It is never part of printfarm's own packages (docs/design/licence-slicing.md).
$OrcaImage = 'lscr.io/linuxserver/orcaslicer:latest'
$OrcaRepo = 'linuxserver/orcaslicer'
$OrcaTag = 'latest'
$Registry = 'https://lscr.io'
# Automatic slicing without internet: printfarm's slicer image from ghcr.io and the OrcaSlicer AppImage it uses,
# both named in slicer.txt in the Docker folder (operator 2026-12-09).
$SRegistry = 'https://ghcr.io'
$Accept = @(
  'application/vnd.oci.image.index.v1+json', 'application/vnd.docker.distribution.manifest.list.v2+json',
  'application/vnd.oci.image.manifest.v1+json', 'application/vnd.docker.distribution.manifest.v2+json')
$Guide = 'https://github.com/graabror/printfarm/blob/main/docs/operations/install-usb.md'
# Characters outside ASCII, made here so that this file stays ASCII
$Dot = [string][char]0x00B7
$Dots = [string][char]0x2026
$Full = [string][char]0x2588
$Light = [string][char]0x2591

$ToolDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$TStart = Get-Date
$Tty = [Environment]::UserInteractive -and -not [Console]::IsInputRedirected
$Show = $Tty -and -not [Console]::IsOutputRedirected

# --- the screen and the log ------------------------------------------------------------------------------------
# Say: what a person reads. Step and Note: the details, for printfarm-stick.txt only. The log starts in the temporary
# folder and moves to the stick (or the folder written to) as soon as that is known.
$script:Log = Join-Path ([IO.Path]::GetTempPath()) ('printfarm-stick.' + [Guid]::NewGuid().ToString('N') + '.txt')
$script:LogHome = $null
$Utf8 = New-Object System.Text.UTF8Encoding $false
function Log([string]$Text) { [IO.File]::AppendAllText($script:Log, ((Get-Date).ToString('HH:mm:ss') + '  ' + $Text + "`n"), $Utf8) }
function Step([string]$Text) { Log "== $Text" }
function Note([string]$Text) { Log "   $Text" }
function Say([string]$Text) { Write-Host $Text; Log "[screen] $Text" }
function LogHome([string]$Dir) {
  try {
    $to = Join-Path $Dir 'printfarm-stick.txt'
    Copy-Item -LiteralPath $script:Log -Destination $to -Force
    Remove-Item -LiteralPath $script:Log -Force -ErrorAction SilentlyContinue
    $script:Log = $to; $script:LogHome = $Dir
  } catch { }
}
function Fail([string[]]$Lines) {
  Log ('STOP: ' + ($Lines -join ' '))
  ProgressEnd
  Write-Host ''
  Write-Host "Stopped: $($Lines[0])"
  foreach ($l in $Lines | Select-Object -Skip 1) { Write-Host $l }
  if (-not $script:LogHome) { LogHome $ToolDir }
  if ($script:LogHome) { Write-Host "Details: $($script:Log)" }
  exit 1
}
Log "printfarm-stick, started $((Get-Date).ToString('yyyy-MM-dd HH:mm zzz')), on Windows $([Environment]::OSVersion.Version)"

# --- the progress line -----------------------------------------------------------------------------------------
# One line with the share done, the amount, and the time left once there is a speed to go by, and under it what
# is being fetched now. At the keyboard it is redrawn in place, at most once a second; in a log, a line every 10 %.
$script:PTotal = [long]0; $script:PDone = [long]0; $script:PT0 = Get-Date; $script:PLabel = ''
$script:PDrawn = $false; $script:PStep = -1; $script:PLast = [DateTime]::MinValue; $script:PTop = 0; $script:PBase = [long]0
function ProgressStart([long]$Total, [string]$Label) {
  $script:PTotal = $Total; $script:PDone = 0; $script:PT0 = Get-Date; $script:PLabel = $Label; $script:PStep = -1; $script:PBase = [long]0
}
function ProgressEnd { if ($script:PDrawn) { Write-Host ''; $script:PDrawn = $false } }
function Amount([long]$Done, [long]$Total) {
  if ($Total -ge 1GB) { return ('{0:0.0} of {1:0.0} GB' -f ($Done / 1GB), ($Total / 1GB)) }
  if ($Total -gt 0) { return ('{0} of {1} MB' -f [Math]::Floor($Done / 1MB), [Math]::Floor($Total / 1MB)) }
  return ('{0} MB' -f [Math]::Floor($Done / 1MB))
}
function Progress([long]$Done, [switch]$Force) {
  if ($script:PTotal -le 0) { return }
  $now = Get-Date
  if ($Show) {
    if (-not $Force -and ($now - $script:PLast).TotalSeconds -lt 1) { return }
    $script:PLast = $now
    $pct = -1
    if ($script:PTotal -gt 0) { $pct = [Math]::Min(100, [int][Math]::Floor($Done * 100 / $script:PTotal)) }
    $left = ''
    $e = ($now - $script:PT0).TotalSeconds
    # The time left goes by the speed since PT0, from PBase bytes: both start again when a download does
    if ($e -ge 10 -and $Done -gt $script:PBase -and $script:PTotal -gt $Done) {
      $s = ($script:PTotal - $Done) * $e / ($Done - $script:PBase)
      if ($s -lt 60) { $left = 'less than a minute left' } else { $left = "about $([Math]::Ceiling($s / 60)) min left" }
    }
    if ($pct -ge 0) {
      $n = [int][Math]::Floor($pct / 5)
      $l1 = '  ' + ($Full * $n) + ($Light * (20 - $n)) + ('  {0,3} %   ' -f $pct) + (Amount $Done $script:PTotal) + '   ' + $left
    } else { $l1 = '  ' + (Amount $Done 0) }
    $l2 = "  Now: $($script:PLabel)"
    $w = [Math]::Max(20, [Console]::WindowWidth - 1)
    if ($script:PDrawn) { [Console]::SetCursorPosition(0, $script:PTop) }
    else { $script:PTop = [Console]::CursorTop; $script:PDrawn = $true }
    Write-Host $l1.PadRight($w)
    Write-Host $l2.PadRight($w) -NoNewline
    $script:PTop = [Console]::CursorTop - 1
  } else {
    if ($script:PTotal -le 0) { return }
    $st = [Math]::Min(10, [int][Math]::Floor($Done * 10 / $script:PTotal))
    if ($st -le $script:PStep) { return }
    $script:PStep = $st
    Write-Host ('  {0} %  {1}  (now: {2})' -f ($st * 10), (Amount $Done $script:PTotal), $script:PLabel)
  }
}
# TargetSteps <first number>: what to do on the printfarm machine, for the computer chosen. On the screen after the
# first step, and in READ-ME-FIRST.txt on the stick (operator 2026-12-20: which stick is for which computer).
# Where the files are on the stick (operator 2026-12-20: printfarm in a subfolder of a course folder). LinuxLine: the
# line to type; at the top it is the same line as always. A folder name of letters, digits and ._/+,:@%- only (any
# non-ASCII letter too) is written bare; another is put in double quotes, unless it has one of " $ ` \ ! or a control
# character; that one, or a folder not known, gets a line that finds the installer wherever it is on the stick, never
# in a trash folder (Kvalitet 2 L1, L2). So does a name with a space or an invisible character that is not ASCII (a
# no-break space, a zero-width space, a byte order mark): a person types an ordinary space there (Kvalitet 2 N2).
# \z, not $, which .NET lets match before a newline at the end (Kvalitet 2 N1). OnStick: "on the stick", or "in the folder X on the stick", with / or \.
# Keep it in step with printfarm-stick.sh.
function LinuxLine {
  if ($SubKnown -and -not $StickSub) { return 'sudo sh /media/*/*/printfarm-install-linux.sh' }
  if ($SubKnown -and $StickSub -notmatch '[\u00A0\u2000-\u200F\u2028\u2029\u202F\u205F\u2060\u3000\uFEFF]') {
    if ($StickSub -cmatch '^[A-Za-z0-9._/+,:@%\u0080-\uFFFF-]+\z') { return "sudo sh /media/*/*/$StickSub/printfarm-install-linux.sh" }
    if ($StickSub -notmatch '["$`\\!\x00-\x1f\x7f]') { return "sudo sh /media/*/*/`"$StickSub`"/printfarm-install-linux.sh" }
  }
  return 'sudo sh "$(find /media /run/media -path ''*/.Trash*'' -prune -o -name printfarm-install-linux.sh -print 2>/dev/null | head -n 1)"'
}
function OnStick([string]$Sep) {
  if ($SubKnown -and -not $StickSub) { return 'on the stick' }
  if ($SubKnown) { return "in the folder $($StickSub.Replace('/', $Sep)) on the stick" }
  return 'on the stick, in the same folder as READ-ME-FIRST.txt'
}
function TargetSteps([int]$n) {
  $l = @()
  if ($Universal) {
    $l += "  $n. Put it in the computer that will run printfarm. Then:", '', '     On Linux: open Terminal, and type:',
      "       $(LinuxLine)", '     It asks before it installs anything. It brings Docker too.', '',
      '     On a Mac: Docker Desktop must be installed and running. Double-click printfarm-install-mac.command',
      "     $(OnStick '/').", '',
      '     On a Windows PC: Docker Desktop must be installed and running. Double-click printfarm-install-windows.cmd',
      "     $(OnStick '\').", '',
      '     It needs no internet. Docker Desktop is not on the stick: get it from docker.com first.'
    return $l
  }
  if ($System -ne 'desktop') {
    $l += "  $n. Put it in the Linux computer. Open Terminal there, and type:", '', "       $(LinuxLine)", '', '     It asks before it installs anything.'
    return $l
  }
  $where = switch -Wildcard ($Desktop) { 'mac-*' { 'the Mac' } 'windows' { 'the Windows PC' } default { 'the Mac or the Windows PC' } }
  $l += "  $n. Put it in $where. Docker Desktop must be installed and running there."
  if ($DdName) { $l += "     Its installer is on the stick: third-party/docker-desktop/$DdName" }
  switch -Wildcard ($Desktop) {
    'mac-*' { $l += "  $($n + 1). Double-click printfarm-install-mac.command $(OnStick '/')." }
    'windows' { $l += "  $($n + 1). Double-click printfarm-install-windows.cmd $(OnStick '\')." }
    default { $l += "  $($n + 1). Double-click printfarm-install-mac.command $(OnStick '/') (on a Mac),", '     or printfarm-install-windows.cmd (on a Windows PC).' }
  }
  $l += '', '     It asks who must log in, then installs printfarm. It needs no internet.'
  return $l
}
function Gb([long]$Bytes) { if ($Bytes -ge 1GB) { return ('{0:0.0} GB' -f ($Bytes / 1GB)) } return "$([Math]::Floor($Bytes / 1MB) + 1) MB" }

function Sha([string]$Path) { return (Get-FileHash -Algorithm SHA256 -LiteralPath $Path).Hash.ToLower() }
# ReadLine: the answer typed. At the end of the input (ReadLine gives null) three times in a row it stops, so that a
# question with no default never loops for ever (Kvalitet 2026-12-18).
$script:Eof = 0
function ReadLine {
  Write-Host '> ' -NoNewline
  $a = [Console]::ReadLine()
  if ($null -eq $a) {
    $script:Eof++
    if ($script:Eof -ge 3) { Fail 'nobody answered: the input ended.', 'Run it again in a window you can type in.' }
    $a = ''
  } else { $script:Eof = 0 }
  Log "[answer] $a"
  return $a.Trim()
}
function Ask([int]$Highest, [int]$Default, [int]$Lowest = 1, [string]$Enter = '') {
  # A $Default of -1: no default, a number must be typed
  while ($true) {
    if ($Enter) { Write-Host "Type a number and press Enter. $Enter" }
    elseif ($Default -ge 0) { Write-Host "Type a number and press Enter, or press Enter for $Default." }
    else { Write-Host 'Type a number and press Enter.' }
    $a = ReadLine
    if (-not $a -and $Default -ge 0) { return $Default }
    $n = 0
    if ([int]::TryParse($a, [ref]$n) -and $n -ge $Lowest -and $n -le $Highest) { return $n }
    Write-Host 'Type a number from the list.'
  }
}
function AskYesNo([string]$Default, [string]$Question) {
  # Returns 'yes' or 'no'. $Default is y or n: what Enter alone gives.
  while ($true) {
    if ($Default -eq 'y') { Write-Host "$Question Type y or n and press Enter, or press Enter for yes." }
    else { Write-Host "$Question Type y or n and press Enter, or press Enter for no." }
    $a = ReadLine
    if (-not $a) { $a = $Default }
    if (@('y', 'yes') -contains $a) { return 'yes' }
    if (@('n', 'no') -contains $a) { return 'no' }
    Write-Host 'Type y or n.'
  }
}

$client = New-Object System.Net.Http.HttpClient
$client.Timeout = [Threading.Timeout]::InfiniteTimeSpan  # a big file takes long; a stall is caught in Save
# Save: the answer's body to a file, read in parts so that the progress line moves while a big file comes. A read
# that brings nothing for 60 s is cancelled, so that a stalled download reaches the wait-and-retry of Download
# (Kvalitet 2026-12-18); the timer starts again after each part.
$StallSeconds = 60
function Save($Res, [string]$Path, [long]$From = 0) {
  $in = $Res.Content.ReadAsStreamAsync().GetAwaiter().GetResult()
  if ($From -gt 0) { $file = New-Object IO.FileStream $Path, ([IO.FileMode]::Append), ([IO.FileAccess]::Write) }
  else { $file = [IO.File]::Create($Path) }
  try {
    $buf = New-Object byte[] 262144
    $got = $From
    while ($true) {
      $cts = New-Object Threading.CancellationTokenSource
      $cts.CancelAfter([TimeSpan]::FromSeconds($StallSeconds))
      try {
        $task = $in.ReadAsync($buf, 0, $buf.Length, $cts.Token)
        if (-not $task.Wait([TimeSpan]::FromSeconds($StallSeconds + 5))) { throw 'the download stalled' }
        $n = $task.Result
      } finally { $cts.Dispose() }
      if ($n -le 0) { break }
      $file.Write($buf, 0, $n); $got += $n; Progress ($script:PDone + $got)
    }
  } finally { $file.Dispose(); $in.Dispose(); $Res.Dispose() }
}
function Fetch([string]$Url, [string]$Path, [switch]$Resume) {
  # Returns $true when the file is fetched. Never throws: the caller says what went wrong. -Resume asks for the rest
  # of a file begun; a server that sends the whole file instead starts it again (the checksum after says if it is right).
  try {
    $req = New-Object System.Net.Http.HttpRequestMessage ([System.Net.Http.HttpMethod]::Get), $Url
    $from = [long]0
    if ($Resume -and (Test-Path -LiteralPath $Path)) {
      $from = (Get-Item -LiteralPath $Path).Length
      if ($from -gt 0) { $req.Headers.Range = New-Object System.Net.Http.Headers.RangeHeaderValue $from, $null }
    }
    $res = $client.SendAsync($req, [System.Net.Http.HttpCompletionOption]::ResponseHeadersRead).GetAwaiter().GetResult()
    if (-not $res.IsSuccessStatusCode) { $res.Dispose(); return $false }
    if ([int]$res.StatusCode -ne 206) { $from = 0 }
    Save $res $Path $from
    return $true
  } catch { return $false }
}

# The registry: a 401 is an answer, not an error, and HttpClient drops the Authorization header by itself
# when a part redirects to another host.
$script:Token = $null
function RegSend([string]$Url, [bool]$WithAccept) {
  $req = New-Object System.Net.Http.HttpRequestMessage ([System.Net.Http.HttpMethod]::Get), $Url
  if ($WithAccept) { foreach ($m in $Accept) { [void]$req.Headers.Accept.ParseAdd($m) } }
  if ($script:Token) { $req.Headers.Authorization = New-Object System.Net.Http.Headers.AuthenticationHeaderValue 'Bearer', $script:Token }
  return $client.SendAsync($req, [System.Net.Http.HttpCompletionOption]::ResponseHeadersRead).GetAwaiter().GetResult()
}
function RegSave([string]$Url, [string]$Path, [bool]$WithAccept) {
  try {
    $res = RegSend $Url $WithAccept
    if (-not $res.IsSuccessStatusCode) { $res.Dispose(); return $false }
    Save $res $Path
    return $true
  } catch { return $false }
}
function Site([string]$Url) {
  if ($Url -match 'download\.docker\.com') { return 'Docker''s website' }
  if ($Url -match 'deb\.debian\.org') { return 'Debian''s website' }
  if ($Url -match 'ghcr\.io|github\.com|githubusercontent\.com') { return 'GitHub' }
  if ($Url -match 'lscr\.io') { return 'LinuxServer.io''s website' }
  return 'the website'
}
function FailNet([string]$Url) {
  Fail "the download stopped: this computer lost the internet, or $(Site $Url) did not answer.",
    'Files already fetched are kept. Run this again when the computer is online.'
}
# Again: a download broke off and is tried again. Said on the screen for a big file that had begun, always in the
# log; the time left then goes by the new speed only (install test 2026-12-20: "0 %, about 137581 min left").
function Again([string]$Path, [bool]$Resume) {  # $Resume: whether the next try goes on from where this one stopped
  $got = if (Test-Path -LiteralPath $Path) { (Get-Item -LiteralPath $Path).Length } else { [long]0 }
  Log "the download of $(Split-Path -Leaf $Path) stopped at $got bytes; trying again ($(if ($Resume) { 'resume' } else { 'over' }))"
  if ($got -gt 0 -and $script:PTotal -ge 2MB) {
    ProgressEnd
    # "from where it stopped" only when the next try does so (Kvalitet N2)
    if ($Resume) { Say "The download broke off at $(Gb $got). Trying again, from where it stopped." }
    else { Say "The download broke off at $(Gb $got). Trying again." }
  }
  $script:PT0 = Get-Date; $script:PBase = $script:PDone
  if ($Resume) { $script:PBase = $script:PDone + $got }
}
# Download: three tries, the second from where the first stopped; then, at the keyboard, Enter tries again. $Reg:
# through the registry (with its token), never resumed. $NoResume: never from where it stopped, for a file with no
# checksum at a moving address, where a resume could join two versions (Docker Desktop's installer, Kvalitet N1).
function Download([string]$Url, [string]$Path, [bool]$Reg = $false, [bool]$NoResume = $false) {
  while ($true) {
    for ($t = 0; $t -lt 3; $t++) {
      $resume = ($t -eq 1) -and -not $Reg -and -not $NoResume
      if ($Reg) { if (RegSave $Url $Path $false) { return $true } }
      elseif (Fetch $Url $Path -Resume:$resume) { return $true }
      if ($t -lt 2) {
        $next = ($t -eq 0) -and -not $Reg -and -not $NoResume
        Again $Path $next
        if (-not $next) { Remove-Item -LiteralPath $Path -Force -ErrorAction SilentlyContinue }
      }
      Start-Sleep -Seconds 1
    }
    Log "could not fetch $Url"
    if (-not $Tty) { return $false }
    ProgressEnd
    Say ''
    Say "The download stopped: this computer lost the internet, or $(Site $Url) did not answer."
    Say 'Files already fetched are kept. Check the connection, and press Enter to go on.'
    Say 'Or close this window, and run it again later.'
    [void](ReadLine)
  }
}
# GetSum: fetch to <file>.part, check it, and keep it. 'ok', 'net' (the download stopped) or 'damaged'; at the
# keyboard, Enter fetches a damaged file again.
function GetSum([string]$Url, [string]$Path, [string]$Sum, [bool]$Reg = $false) {
  while ($true) {
    if (-not (Download $Url "$Path.part" $Reg)) { return 'net' }
    if ((Sha "$Path.part") -eq $Sum) { Move-Item -LiteralPath "$Path.part" -Destination $Path -Force; return 'ok' }
    Remove-Item -LiteralPath "$Path.part" -Force
    Log "$(Split-Path -Leaf $Path) does not match its checksum (from $Url)"
    if (-not $Tty) { return 'damaged' }
    ProgressEnd
    Say ''
    Say 'A downloaded file failed its check and was discarded.'
    Say 'Press Enter to download it again.'
    [void](ReadLine)
  }
}
function Need([string]$Got, [string]$Url, [string]$What) {
  if ($Got -eq 'net') { FailNet $Url }
  if ($Got -eq 'damaged') { Fail "a downloaded file failed its check: $What.", 'Run this again.' }
}
function WriteText([string]$Path, [string]$Text) { [IO.File]::WriteAllText($Path, $Text, $Utf8) }

# The checksum a signed list (InRelease) gives for one of its files, from its SHA256 part.
function ListedSum([string]$Release, [string]$Name) {
  $in256 = $false
  foreach ($line in [IO.File]::ReadAllLines($Release)) {
    if ($line.StartsWith('-----BEGIN PGP SIGNATURE-----')) { break }
    if ($line.StartsWith('SHA256:')) { $in256 = $true; continue }
    if ($line.Length -gt 0 -and $line[0] -ne ' ') { $in256 = $false }
    if ($in256) {
      $f = $line.Trim() -split '\s+'
      if ($f.Count -eq 3 -and $f[2] -eq $Name) { return $f[0] }
    }
  }
  return $null
}

# The newest of two version strings such as 5:29.10.1-1~ubuntu.24.04~noble: the numbers before the first
# "~" decide, compared one by one. Docker's versions in one list differ only there.
function VersionKey([string]$V) {
  $core = ($V -replace '^\d+:', '') -replace '~.*$', ''
  return ,@([regex]::Matches($core, '\d+') | ForEach-Object { [long]$_.Value })
}
function Newer([string]$A, [string]$B) {
  $x = VersionKey $A; $y = VersionKey $B
  for ($i = 0; $i -lt [Math]::Max($x.Count, $y.Count); $i++) {
    $p = 0; $q = 0
    if ($i -lt $x.Count) { $p = $x[$i] }
    if ($i -lt $y.Count) { $q = $y[$i] }
    if ($p -ne $q) { return $p -gt $q }
  }
  return $false
}

# The release this copy belongs to, and its key, filled in by packaging/usb/build.py. The tool fetches that
# release's files, never "latest", so the stick holds the version the tool came with.
$ReleaseTag = '@RELEASE_TAG@'
$ReleaseKey = @'
@RELEASE_KEY@
'@
# The same key as an OpenSSH public key, for ssh-keygen -Y verify where there is no OpenSSL 3 (Windows).
$ReleaseSshKey = '@RELEASE_SSH_KEY@'
$Release = if ($env:PRINTFARM_STICK_RELEASE) { $env:PRINTFARM_STICK_RELEASE } else { "https://github.com/graabror/printfarm/releases/download/$ReleaseTag" }
$Released = $ReleaseTag -and $ReleaseTag -notmatch '@'
function FreeMb([string]$Path) { return [int]((New-Object IO.DriveInfo ([IO.Path]::GetPathRoot((Resolve-Path -LiteralPath $Path).Path))).AvailableFreeSpace / 1MB) }

$versionText = if ($Released) { $ReleaseTag -replace '^v', '' } else { '(a copy that is not from a release)' }
Say ''
Say "printfarm $versionText $Dot Make an installer USB stick"
Say ''
Say 'Make a USB stick to install printfarm on a machine without internet access.'
Say 'Only this computer uses the internet, and only now.'

# --- which computer, and the add-ons (operator 2026-12-18) -------------------------------------------------------
# Any Linux computer by default; "one kind" has four plain choices, each with both versions of its system.
if ($Tty -and -not $System -and -not $Arch) {
  while ($true) {
    Say ''
    Say 'Which computer will run printfarm?'
    Say 'The computer that gets the stick, not this one.'
    Say ''
    Say '  1) Any computer: Linux, a Mac or a Windows PC (recommended)'
    Say '     You need not know which. The stick brings Docker for Linux; a Mac or a Windows PC needs Docker Desktop.'
    Say '  2) Choose one Linux system to save space'
    Say '  3) A Mac or a Windows PC with Docker Desktop'
    Say '     Docker Desktop must be installed there first.'
    $q = Ask 3 1
    if ($q -eq 3) {
      # Which one: the add-ons are then fetched for its processor only (about 450 MB less), and the end names its
      # installer (operator 2026-12-20)
      Say ''
      Say 'Which one?'
      Say '  1) A Mac with an Apple chip (M1 or newer)'
      Say '  2) A Mac with an Intel processor'
      Say '  3) A Windows PC'
      Say '  4) Not sure, or more than one: the stick then works on all of them (about 450 MB more)'
      $w = Ask 4 0 0 'Press Enter to go back.'
      if ($w -eq 0) { continue }
      $Desktop = @('', 'mac-arm64', 'mac-amd64', 'windows', 'any')[[int]$w]
      $System = 'desktop'
      break
    }
    if ($q -ne 2) { break }
    Say ''
    Say 'Which kind?'
    Say '  1) A PC with Ubuntu'
    Say '  2) A PC with Debian'
    Say '  3) A Raspberry Pi 4 or 5 with Raspberry Pi OS'
    Say '  4) A Raspberry Pi 4 or 5 with Ubuntu or Debian'
    $k = Ask 4 0 0 'Press Enter to go back.'
    if ($k -eq 1) { $System = 'ubuntu'; $Arch = 'amd64'; break }
    if ($k -eq 2) { $System = 'debian'; $Arch = 'amd64'; break }
    if ($k -eq 3) { $System = 'pios'; break }
    if ($k -eq 4) { $System = 'all'; $Arch = 'arm64'; break }
  }
}
# The add-ons as a list of what will happen; 1 takes it as it is (operator 2026-12-18).
if ($Tty -and -not $Slicer -and -not $Orca -and -not $Camera) {
  Say ''
  Say 'Add-ons. The stick will bring:'
  Say ''
  Say '  yes  Automatic slicing           printfarm makes the print file from a 3D model'
  Say '  yes  Camera add-on               for X1, H2 and P2S printers'
  Say '  no   OrcaSlicer in the browser   to fix a model by hand (+1.3 GB)'
  Say ''
  Say 'Each can be added later, from a new stick or over the internet.'
  Say '  1) Yes, as listed (recommended)'
  Say '  2) Change the list'
  if ((Ask 2 1) -eq 1) { $Slicer = 'yes'; $Orca = 'no'; $Camera = 'yes' }
}
if ($Tty -and -not $Slicer) {
  Say ''
  Say 'Automatic slicing: printfarm makes the print file itself from a 3D model (STL, or 3MF without print settings).'
  Say 'About 400 MB for each kind of processor.'
  $Slicer = AskYesNo 'y' 'Include automatic slicing on the stick?'
}
if ($Tty -and -not $Camera) {
  Say ''
  Say 'Camera add-on: needed for the cameras of X1, H2 and P2S printers, not for P1 and A1. It is a program that'
  Say 'is not part of printfarm (ffmpeg). About 60 MB for each kind of processor.'
  $Camera = AskYesNo 'y' 'Include the camera add-on?'
}
if ($Tty -and -not $Orca) {
  Say ''
  Say 'OrcaSlicer in the browser: OrcaSlicer itself, behind printfarm''s login, to fix a model by hand. It is not part'
  Say 'of printfarm. About 1.3 GB for each kind of processor.'
  if ($System -eq 'desktop') { Say 'On a Mac or a Windows PC it needs about 4 GB of memory for Docker Desktop.' }
  $Orca = AskYesNo 'n' 'Include OrcaSlicer in the browser on the stick?'
}

# A Mac or a Windows PC (operator 2026-12-18): printfarm in Docker Desktop, with the same add-ons and defaults as Linux. Then
# Docker Desktop's own installer, asked after the add-ons.
if ($System -eq 'desktop') {
  # Docker Desktop's own installer on the stick, for a computer without internet: default no (operator 2026-12-18)
  if ($Tty -and -not $DockerDesktop) {
    Say ''
    Say 'Docker Desktop must be installed on that computer before printfarm. Its installer can go on the stick too'
    Say '(about 600 MB), for a computer that has no internet.'
    Say 'Docker Desktop is Docker''s, not printfarm''s. Docker''s own terms say who may use it for free and who needs a'
    Say 'paid subscription: https://www.docker.com/legal/docker-subscription-service-agreement/'
    $DockerDesktop = 'no'
    $ddYes = (AskYesNo 'n' 'Put the Docker Desktop installer on the stick?') -eq 'yes'
    if ($ddYes -and $Desktop -and $Desktop -ne 'any') { $DockerDesktop = $Desktop; $ddYes = $false }
    if ($ddYes) {
      Say ''
      Say 'Which computer will run Docker Desktop?'
      Say '  1) A Mac with an Apple chip (M1 or newer)'
      Say '  2) A Mac with an Intel processor'
      Say '  3) A Windows PC'
      switch (Ask 3 0 0 'Press Enter to skip the Docker Desktop installer.') { 1 { $DockerDesktop = 'mac-arm64' } 2 { $DockerDesktop = 'mac-amd64' } 3 { $DockerDesktop = 'windows' } }
    }
  }
}

# --- where to write: a USB stick, or a folder (never a disk that is not removable) ------------------------------
$SystemDrive = ($env:SystemDrive + '\').ToUpper()
function Sticks {
  if ($null -ne $env:PRINTFARM_STICK_VOLUMES) {
    return @($env:PRINTFARM_STICK_VOLUMES -split "`n" | Where-Object { $_ } | ForEach-Object {
      New-Object PSObject -Property @{ Path = $_; Label = (Split-Path -Leaf $_); Size = [long]0; Fs = $null; Letter = $null } })
  }
  # Removable volumes with a drive letter, never the system's own drive (round 4, L2)
  return @(Get-Volume -ErrorAction SilentlyContinue | Where-Object { $_.DriveType -eq 'Removable' -and $_.DriveLetter } |
    ForEach-Object {
      $label = $_.FileSystemLabel
      if (-not $label) { $label = "USB stick ($($_.DriveLetter):)" }
      New-Object PSObject -Property @{ Path = "$($_.DriveLetter):\"; Label = $label; Size = [long]$_.Size; Fs = $_.FileSystem; Letter = [string]$_.DriveLetter } } |
    Where-Object { $_.Path.ToUpper() -ne $SystemDrive })
}
function Writable([string]$Path) {
  try { $t = Join-Path $Path ('.printfarm-write-test-' + [Guid]::NewGuid().ToString('N')); [IO.File]::WriteAllText($t, 'x'); Remove-Item -LiteralPath $t -Force; return $true }
  catch { return $false }
}
function GbOf([string]$Path) { return [Math]::Round((New-Object IO.DriveInfo ([IO.Path]::GetPathRoot((Resolve-Path -LiteralPath $Path).Path))).AvailableFreeSpace / 1GB) }
# SafeDisk: the stick's disk may be formatted only when it is a USB disk, not the disk Windows starts from or runs on,
# and not the system drive. Anything else gets no offer.
function SafeDisk($Vol) {
  if (-not $Vol.Letter) { return $false }
  if ($Vol.Path.ToUpper() -eq $SystemDrive) { return $false }
  try {
    $part = Get-Partition -DriveLetter $Vol.Letter -ErrorAction Stop
    $disk = Get-Disk -Number $part.DiskNumber -ErrorAction Stop
    $sys = Get-Partition -DriveLetter $env:SystemDrive.Substring(0, 1) -ErrorAction Stop
    Note "disk $($disk.Number): bus $($disk.BusType), boot $($disk.IsBoot), system $($disk.IsSystem), size $($disk.Size)"
    if (-not ($disk.BusType -eq 'USB' -and -not $disk.IsBoot -and -not $disk.IsSystem -and $disk.Number -ne $sys.DiskNumber)) { return $false }
    # The volume as it is now, by its own id, so that the format below finds this one and no other (Kvalitet 2026-12-18)
    $Vol | Add-Member -Force NoteProperty UniqueId ([string](Get-Volume -DriveLetter $Vol.Letter -ErrorAction Stop).UniqueId)
    $Vol | Add-Member -Force NoteProperty DiskNumber ([int]$disk.Number)
    return [bool]$Vol.UniqueId
  } catch { return $false }
}
# FormatStick: exFAT named PRINTFARM, as administrator (Windows asks: User Account Control). The volume is found by
# the id SafeDisk took when it asked, and its disk is checked again there, as administrator, right before: the same
# disk number, on USB, not a boot or system disk. Otherwise nothing is formatted (exit 3).
function FormatStick($Vol) {
  $id = $Vol.UniqueId -replace "'", "''"
  $cmd = "`$v = Get-Volume -UniqueId '$id' -ErrorAction Stop; `$d = `$v | Get-Partition | Get-Disk; " +
    "if (@(`$d).Count -ne 1 -or `$d.Number -ne $($Vol.DiskNumber) -or `$d.BusType -ne 'USB' -or `$d.IsBoot -or `$d.IsSystem) { exit 3 }; " +
    "`$v | Format-Volume -FileSystem exFAT -NewFileSystemLabel PRINTFARM -Force -Confirm:`$false | Out-Null"
  Log "format as administrator: $cmd"
  try {
    $enc = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($cmd))
    $p = Start-Process powershell -Verb RunAs -Wait -PassThru -WindowStyle Hidden -ArgumentList @('-NoProfile', '-EncodedCommand', $enc)
    if ($p.ExitCode -eq 3) { Log 'not formatted: the stick changed after the question' }
    return ($p.ExitCode -eq 0)
  } catch { Log "format: $($_.Exception.Message)"; return $false }
}

function PickStick {
  $pickLetter = $null
  while ($true) {
    $vols = @()
    foreach ($v in Sticks) {
      if (Writable $v.Path) { $vols += $v }
      else { Say "$($v.Label) is read-only or locked and cannot be used."; Note "read-only: $($v.Path)" }  # round 4, N4
    }
    if ($vols.Count -eq 0) {
      if (-not $Tty) {
        Say "No USB stick found. Saving files to $ToolDir to copy to a stick later."
        return $null
      }
      Say ''
      Say 'No USB stick found.'
      Say ''
      Say 'Put a USB stick in now (at least 4 GB), and press Enter.'
      Say 'Or type 0 to put the files in a folder on this computer, and copy them to a stick later.'
      if ((ReadLine) -eq '0') { return $null }
      Say "Looking again $Dots"
      Start-Sleep -Seconds 2
      continue
    }
    $chosen = $null
    if ($pickLetter) { $chosen = $vols | Where-Object { $_.Letter -eq $pickLetter } | Select-Object -First 1 }
    if ($chosen) { Say "Using $($chosen.Label)." }
    elseif ($Tty) {
      Say ''
      Say 'Which USB stick?'
      for ($i = 0; $i -lt $vols.Count; $i++) {
        $size = if ($vols[$i].Size) { "$([Math]::Round($vols[$i].Size / 1GB)) GB, " } else { '' }
        Say "  $($i + 1)) $($vols[$i].Label)   $size$(GbOf $vols[$i].Path) GB free"
        Note "$($i + 1)) $($vols[$i].Path) ($($vols[$i].Fs))"
      }
      Say '  0) None: put the files in a folder on this computer, and copy them later'
      Say ''
      Say 'Choosing a stick here does not format it.'
      # No default when there is more than one
      if ($vols.Count -eq 1) { $n = Ask 1 1 0 } else { $n = Ask $vols.Count -1 0 }
      if ($n -eq 0) { return $null }
      $chosen = $vols[$n - 1]
    } elseif ($vols.Count -eq 1) { $chosen = $vols[0] }
    else { Fail 'more than one USB stick is in, and nobody is at the keyboard.', 'Set -Dest to the one to use.' }
    $pickLetter = $null
    # The stick's file system (1.0.14): FAT32 and exFAT are what the guides ask for; Linux reads NTFS too. Another
    # one (ReFS) the Linux computer cannot read: at the keyboard, format it (asked, default no) or wait.
    $fs = "$($chosen.Fs)"
    Note "file system of $($chosen.Path): $fs"
    if (-not $fs -or @('FAT32', 'exFAT', 'FAT', 'FAT16', 'FAT12') -contains $fs) { return $chosen }
    if ($fs -eq 'NTFS') {
      Say "$($chosen.Label) is formatted NTFS. Most Linux computers read it; if this one cannot, format the stick as exFAT."
      return $chosen
    }
    if (-not $Tty) {
      Fail "$($chosen.Label) is formatted $fs, and the Linux computer cannot read it.",
        'Format it as exFAT (in File Explorer: right-click the stick, Format), and run this again.',
        'Formatting deletes everything on the stick. Without a keyboard this tool never formats a stick.'
    }
    Say ''
    Say "The Linux computer cannot read $($chosen.Label): it is formatted $fs."
    Say 'To use this stick, it must be formatted as exFAT. That deletes everything on it.'
    if (SafeDisk $chosen) {
      Say ''
      $size = if ($chosen.Size) { "$([Math]::Round($chosen.Size / 1GB)) GB" } else { 'size unknown' }
      if ((AskYesNo 'n' "Erase $($chosen.Label) ($size) and format it as exFAT named PRINTFARM?") -eq 'yes') {
        Say "Formatting $($chosen.Label) $Dots Windows asks for permission."
        if (FormatStick $chosen) {
          Say 'Done: the stick is now called PRINTFARM.'
          $pickLetter = $chosen.Letter
          continue
        }
        Say 'It could not be formatted here.'
      }
    } else { Log "not offered to format $($chosen.Path): not a USB disk apart from the computer's own" }
    Say ''
    Say 'Formatting erases everything on the stick''s drive.'
    Say '  1. Open File Explorer, and right-click the stick under This PC.'
    Say '  2. Choose Format, then the file system exFAT, and press Start.'
    Say ''
    Say 'Then press Enter here to look again.'
    Say 'Or type 0 to put the files in a folder on this computer instead.'
    if ((ReadLine) -eq '0') { return $null }
  }
}

$Chosen = $null
if (-not $Dest) {
  $Chosen = PickStick
  $Dest = if ($Chosen) { $Chosen.Path } else { $ToolDir }
}
if (-not (Test-Path -LiteralPath $Dest -PathType Container) -or -not (Writable $Dest)) { Fail "cannot write to $Dest." }
$Here = (Resolve-Path -LiteralPath $Dest).Path
LogHome $Here
$Out = Join-Path $Here 'docker'
$Tp = Join-Path $Here 'third-party'
$Sl = Join-Path $Here 'slicer'
$StickName = if ($Chosen) { $Chosen.Label } else { Split-Path -Leaf $Here }
# A folder on this computer, or a stick: this tool's own folder, and any folder on no removable volume, are said to be
# a folder, so the end does not tell anyone to remove a stick that is not there (install test 2026-12-20)
$OnVol = @(Sticks | Where-Object {
  ($Here.TrimEnd('\') + '\').StartsWith($_.Path.TrimEnd('\') + '\', [StringComparison]::OrdinalIgnoreCase) }) | Select-Object -First 1
$InFolder = ($Here -eq $ToolDir) -or -not $OnVol
# Where the folder is on the stick (operator 2026-12-20): its path from the top of the stick, with /, '' at the top.
# Not known for a folder on this computer, to be copied onto a stick later, unless -SubDir says it.
$SubKnown = $false
$StickSub = ''
if ($OnVol) {
  $SubKnown = $true
  $StickName = $OnVol.Label
  $StickSub = $Here.Substring($OnVol.Path.TrimEnd('\').Length).Trim('\').Replace('\', '/')
}
if ($PSBoundParameters.ContainsKey('SubDir') -or $null -ne $env:PRINTFARM_STICK_SUBDIR) {
  $SubKnown = $true
  $StickSub = (($SubDir -replace '^[A-Za-z]:', '').Replace('\', '/') -replace '/+', '/').Trim('/')
  if ($StickSub -eq '.') { $StickSub = '' }
  $StickSub = $StickSub -replace '^\./', ''
}
if ($StickSub) { Note "The folder on the stick: $StickSub" }
Note "Writing installer files to $Here ($(FreeMb $Here) MB free)."
Say ''
Say "Fetching printfarm, then looking up what else to download $Dots"

# --- printfarm in Docker is the only way on the stick (operator 2026-12-11) ------------------------------------
# The .deb has its own installer, printfarm-deb-installer.sh, which needs no stick tool.
if ($Way -and $Way -ne 'docker') { Fail "-Way $Way is gone: the stick is for printfarm in Docker. For the .deb, use printfarm-deb-installer.sh alone." }
$Way = 'docker'

# --- printfarm's own files, from the release of this tool's version --------------------------------------------
$Sums = Join-Path $Here 'SHA256SUMS'
$ThisBundle = $null
function Listed([string]$Name) {
  if (-not (Test-Path -LiteralPath $Sums)) { return '' }
  foreach ($l in [IO.File]::ReadAllLines($Sums)) {
    $parts = $l -split '\s+', 2
    if ($parts.Count -eq 2 -and ($parts[1] -eq $Name -or $parts[1] -eq "*$Name")) { return $parts[0] }
  }
  return ''
}
function ReleaseFile([string]$Name) {
  # A name from SHA256SUMS is only ever a plain file name here (round 4, L4).
  if (-not $Name -or $Name -match '[/\\]|^\.|\.\.') { Fail "the release's SHA256SUMS names a file oddly: $Name" }
  $want = Listed $Name
  if (-not $want) { Fail "the release's SHA256SUMS does not list $Name." }
  $f = Join-Path $Here $Name
  if ((Test-Path -LiteralPath $f) -and (Sha $f) -eq $want) { Note "already here and checked: $Name"; return }
  Note "fetching $Name"
  Need (GetSum "$Release/$Name" $f $want) "$Release/$Name" "$Name does not match the release's SHA256SUMS"
}
# Optional: a signature file of the release; a 404 (an older release) is no file. Any other failure is said as such,
# not as "no signature" (N1).
function Optional([string]$Url, [string]$Path) {
  while ($true) {
    try {
      $res = $client.GetAsync($Url).GetAwaiter().GetResult()
      if ($res.IsSuccessStatusCode) { [IO.File]::WriteAllBytes($Path, $res.Content.ReadAsByteArrayAsync().GetAwaiter().GetResult()); $res.Dispose(); return $true }
      $code = [int]$res.StatusCode
      $res.Dispose()
      if ($code -eq 404) { return $false }
      Log "could not fetch $Url ($code)"
    } catch { Log "could not fetch $Url" }
    if (-not $Tty) { FailNet $Url }
    Say ''
    Say 'The download stopped: this computer lost the internet, or GitHub did not answer.'
    Say 'Check your internet connection and press Enter to retry, or close this window and run the stick maker later.'
    [void](ReadLine)
  }
}
# CheckSignature: the release key's signature over the list. OpenSSL 3 where the computer has one, else ssh-keygen
# -Y verify (Windows 10 and 11 come with it). Only a signature that does not match is said on the screen.
function CheckSignature([string]$List, [string]$Sig, [string]$SshSig) {
  $hasSig = Test-Path -LiteralPath $Sig
  $hasSsh = Test-Path -LiteralPath $SshSig
  $osslMajor = 0
  if (Get-Command openssl -ErrorAction SilentlyContinue) { $v = (& openssl version 2>$null); if ($v -match '^OpenSSL (\d+)\.') { $osslMajor = [int]$Matches[1] } }
  if ($hasSig -and $osslMajor -ge 3) {
    WriteText "$List.pem" ($ReleaseKey.Trim() + "`n")
    & openssl pkeyutl -verify -pubin -inkey "$List.pem" -rawin -in $List -sigfile $Sig *> $null
    if ($LASTEXITCODE -eq 0) { Note 'SHA256SUMS: the release key''s signature matches (OpenSSL).'; return $true }
    return $false
  }
  $keygen = Get-Command ssh-keygen -ErrorAction SilentlyContinue
  if ($hasSsh -and $keygen -and $ReleaseSshKey -notmatch '@') {
    WriteText "$List.allowed" ("printfarm $ReleaseSshKey`n")
    try {
      $p = Start-Process -FilePath $keygen.Source -NoNewWindow -Wait -PassThru -RedirectStandardInput $List `
        -RedirectStandardOutput "$List.out" -RedirectStandardError "$List.err" `
        -ArgumentList @('-Y', 'verify', '-f', "`"$List.allowed`"", '-I', 'printfarm', '-n', 'printfarm-release', '-s', "`"$SshSig`"")
      $said = ([IO.File]::ReadAllText("$List.out") + ' ' + [IO.File]::ReadAllText("$List.err")).Trim()
      Note "ssh-keygen: $said"
      if ($p.ExitCode -eq 0 -and $said -match '^Good') { Note 'SHA256SUMS: the release key''s signature matches (ssh-keygen).'; return $true }
      # An ssh-keygen too old for -Y cannot check it; a signature it read and refused does not match.
      if ($said -match 'verification failed|could not verify|incorrect signature|not in allowed') { return $false }
    } catch { Note "ssh-keygen: $($_.Exception.Message)" }
  }
  if (-not $hasSig -and -not $hasSsh) { Note 'The release has no SHA256SUMS.sig. File checks use SHA256SUMS without verifying who signed it.' }
  else {
    Note 'This computer cannot verify the SHA256SUMS signature. It needs OpenSSL 3 or a compatible ssh-keygen.'
    Note 'This computer checks each file against SHA256SUMS from GitHub over HTTPS.'
    Note 'The installer checks the signature on the printfarm machine.'
  }
  return $true
}
if ($Released) {
  Step "Fetching printfarm $ReleaseTag from its release page"
  $tmpSums = Join-Path ([IO.Path]::GetTempPath()) ('printfarm-sums.' + [Guid]::NewGuid().ToString('N'))
  if (-not (Download "$Release/SHA256SUMS" $tmpSums)) { FailNet "$Release/SHA256SUMS" }
  [void](Optional "$Release/SHA256SUMS.sig" "$tmpSums.sig")
  [void](Optional "$Release/SHA256SUMS.sshsig" "$tmpSums.sshsig")
  if (-not (CheckSignature $tmpSums "$tmpSums.sig" "$tmpSums.sshsig")) {
    Fail 'these files are not printfarm''s own.',
      'The download does not match printfarm''s signature. No printfarm files were put on the stick.',
      'Download the stick maker again from https://github.com/graabror/printfarm/releases, and run that one.',
      'If this happens again, tell us.'
  }
  Copy-Item -LiteralPath $tmpSums -Destination $Sums -Force
  # A signature from an earlier release must not stay beside the new list: the installer would stop on it (L6).
  foreach ($s in @('SHA256SUMS.sig', 'SHA256SUMS.sshsig')) {
    $from = $tmpSums + $s.Substring(10)
    $to = Join-Path $Here $s
    if (Test-Path -LiteralPath $from) { Copy-Item -LiteralPath $from -Destination $to -Force }
    elseif (Test-Path -LiteralPath $to) {
      Remove-Item -LiteralPath $to -Force
      Note "Removed $s from an earlier release: it does not belong to the new SHA256SUMS."
    }
  }
  Remove-Item -Path "$tmpSums*" -Force -ErrorAction SilentlyContinue
  ReleaseFile 'printfarm-install-linux.sh'
  $tgz = ''
  foreach ($l in [IO.File]::ReadAllLines($Sums)) { if ($l -match '\s\*?(printfarm-docker-[A-Za-z0-9.+_-]*\.tar\.gz)$') { $tgz = $Matches[1]; break } }
  if (-not $tgz) { Fail 'the release''s SHA256SUMS lists no printfarm-docker-<version>.tar.gz.' }
  $unpacked = Join-Path $Here ($tgz -replace '\.tar\.gz$', '')
  # Unpacked and complete already (checked against the folder's own SHA256SUMS): the archive is not needed.
  $complete = Test-Path -LiteralPath (Join-Path $unpacked 'SHA256SUMS')
  if ($complete) {
    foreach ($l in [IO.File]::ReadAllLines((Join-Path $unpacked 'SHA256SUMS'))) {
      $parts = $l -split '\s+', 2
      if ($parts.Count -ne 2) { continue }
      $f = Join-Path $unpacked ($parts[1] -replace '^\*', '')
      if (-not (Test-Path -LiteralPath $f) -or (Sha $f) -ne $parts[0]) { $complete = $false; break }
    }
  }
  if ($complete) { Note "already here and checked: $($tgz -replace '\.tar\.gz$', '')" }
  else {
    $tgzSize = [long]0
    try {
      $head = $client.SendAsync((New-Object System.Net.Http.HttpRequestMessage ([System.Net.Http.HttpMethod]::Head), "$Release/$tgz")).GetAwaiter().GetResult()
      if ($head.Content.Headers.ContentLength) { $tgzSize = [long]$head.Content.Headers.ContentLength }
      $head.Dispose()
    } catch { }
    ProgressStart $tgzSize 'printfarm'
    ReleaseFile $tgz
    ProgressEnd
    $script:TgzGot = (Get-Item -LiteralPath (Join-Path $Here $tgz)).Length
    Note "unpacking $tgz"
    & tar -xzf (Join-Path $Here $tgz) -C $Here
    if ($LASTEXITCODE -ne 0) { Fail "could not unpack $tgz.", 'The stick may be full or damaged. Try another USB stick.' }
  }
  # The archive is not used on the machine: it goes once the folder is unpacked (round 4, N2).
  Remove-Item -LiteralPath (Join-Path $Here $tgz) -Force -ErrorAction SilentlyContinue
  $ThisBundle = $unpacked
} else {
  Note 'This copy of printfarm-stick is not from a release, so it fetches no printfarm files: it uses the ones here.'
  if (-not (Test-Path -LiteralPath (Join-Path $Here 'printfarm-install-linux.sh'))) {
    Fail "printfarm-install-linux.sh is not in $Here.", 'Use printfarm-stick from a release, or put the file there yourself, and run it again.'
  }
}

if (-not (Test-Path -LiteralPath (Join-Path $Here 'printfarm-install-linux.sh'))) { Fail "printfarm-install-linux.sh is not in $Here." }
# The folder of this release; for a copy from the repository the newest by version (round 4, L5).
$all = @(Get-ChildItem -LiteralPath $Here -Directory -Filter 'printfarm-docker-*' |
  Where-Object { Test-Path -LiteralPath (Join-Path $_.FullName 'SHA256SUMS') })
if ($ThisBundle) { $Bundle = $all | Where-Object { $_.FullName -eq $ThisBundle } | Select-Object -First 1 }
else {
  $Bundle = $all | Sort-Object { $v = [regex]::Match($_.Name, '\d+(\.\d+)+').Value; if ($v) { [version]$v } else { [version]'0.0' } } | Select-Object -Last 1
}
# Folders of other versions go to old/ (never deleted), so that nothing picks them by mistake (round 4, L5)
foreach ($d in $all) {
  if (-not $Bundle -or $d.FullName -eq $Bundle.FullName) { continue }
  $old = Join-Path $Here 'old'
  [void][IO.Directory]::CreateDirectory($old)
  try { Move-Item -LiteralPath $d.FullName -Destination $old; Note "Moved a Docker folder from another version to old/: $($d.Name)" }
  catch { Note "Also on the USB stick, not used by this version: $($d.Name)" }
}
if (-not $Bundle) {
  Fail "the folder printfarm-docker-<version> is not in $Here.",
    'Use printfarm-stick from a release, which fetches it, or unpack printfarm-docker-<version>.tar.gz there.'
}
Note "Found printfarm-install-linux.sh and $($Bundle.Name)."

# --- what the printfarm machine is ------------------------------------------------------------------------
# E2 (operator 2026-12-10): any Linux computer unless narrowed; few know their system or processor.
if (-not $System) { $System = 'all' }
# Raspberry Pi OS uses Docker's packages for Debian, and can be built on Debian 12 or 13.
switch ($System) {
  'ubuntu' { $Sets = @('ubuntu-noble', 'ubuntu-resolute') }
  'debian' { $Sets = @('debian-bookworm', 'debian-trixie') }
  'ubuntu-24.04' { $Sets = @('ubuntu-noble') }
  'ubuntu-26.04' { $Sets = @('ubuntu-resolute') }
  'debian-12' { $Sets = @('debian-bookworm') }
  'debian-13' { $Sets = @('debian-trixie') }
  'pios' { $Sets = @('debian-bookworm', 'debian-trixie') }
  'all' { $Sets = @('ubuntu-noble', 'ubuntu-resolute', 'debian-bookworm', 'debian-trixie') }
  'desktop' { $Sets = @() }  # Docker Desktop is there already: no Docker packages
  default { Fail "-System must be ubuntu, debian, ubuntu-24.04, ubuntu-26.04, debian-12, debian-13, pios, all or desktop (got: $System)." }
}
# A Mac or a Windows PC: which one (-Desktop), or the one Docker Desktop's installer is for, gives the processor.
# "any" keeps both.
if ($System -eq 'desktop') {
  if (-not $Desktop -and $DockerDesktop -and $DockerDesktop -notin @('no', 'yes')) { $Desktop = $DockerDesktop }
  if (-not $Desktop) { $Desktop = 'any' }
  switch ($Desktop) {
    'mac-arm64' { $deskArch = 'arm64' } 'mac-amd64' { $deskArch = 'amd64' } 'windows' { $deskArch = 'amd64' } 'any' { $deskArch = 'both' }
    default { Fail "-Desktop must be mac-arm64, mac-amd64, windows or any (got: $Desktop)." }
  }
  if (-not $Arch) { $Arch = $deskArch }
} elseif ($Desktop) { Fail '-Desktop is for a stick for a Mac or a Windows PC (-System desktop).' }
if ($System -eq 'pios') { $Arch = 'arm64' }
if (-not $Arch) { $Arch = 'both' }
switch ($Arch) {
  'amd64' { $Archs = @('amd64') }
  'arm64' { $Archs = @('arm64') }
  'both' { $Archs = @('amd64', 'arm64') }
  default { Fail "-Arch must be amd64, arm64 or both (got: $Arch)." }
}
# What the person chose, in their words, for "Ready to make the stick"
switch ("$System $Arch") {
  'all both' { $ForText = 'Linux: Ubuntu, Debian and Raspberry Pi OS' }
  'ubuntu amd64' { $ForText = 'a PC with Ubuntu' }
  'debian amd64' { $ForText = 'a PC with Debian' }
  'pios arm64' { $ForText = 'a Raspberry Pi with Raspberry Pi OS' }
  'all arm64' { $ForText = 'a Raspberry Pi with Ubuntu or Debian' }
  { $_ -like 'desktop *' } {
    $ForText = switch ($Desktop) { 'mac-arm64' { 'a Mac with an Apple chip, with Docker Desktop' } 'mac-amd64' { 'a Mac with an Intel processor, with Docker Desktop' }
      'windows' { 'a Windows PC with Docker Desktop' } default { 'a Mac or a Windows PC with Docker Desktop' } }
    break
  }
  default { $ForText = "Linux: $System, $((($Archs -join ' and ') -replace 'amd64', 'PC') -replace 'arm64', 'ARM')" }
}
$forSets = if ($Sets.Count) { " ($($Sets -join ' '))" } elseif ($Desktop) { " ($Desktop)" } else { '' }
Note "For: $System$forSets, $($Archs -join ' ')"
foreach ($a in $Archs) {
  if (-not (Get-ChildItem -LiteralPath $Bundle.FullName -Filter "printfarm-*-$a.tar")) {
    Note "Note: $($Bundle.Name) has no printfarm image for $a."
    $kind = if ($a -eq 'amd64') { 'a PC' } else { 'a Raspberry Pi or another ARM computer' }
    Say "This stick cannot install printfarm on $kind. Choose a supported printfarm machine."
  }
}

# --- a Mac or a Windows PC: the installers of the one-line way, and Docker Desktop's installer if asked -----------
if ($System -eq 'desktop') {
  foreach ($f in 'install-docker.sh', 'install-docker.ps1', 'printfarm-install-mac.command', 'printfarm-install-windows.cmd') {
    if (-not (Test-Path -LiteralPath (Join-Path $Bundle.FullName $f))) {
      Fail 'these printfarm files cannot install on a Mac or a Windows PC from a stick: they are from before 1.0.22.', 'Use the stick maker of 1.0.22 or newer.'
    }
  }
}
# Any computer (operator 2026-12-20): the stick for all of Linux, with both processors, is also a stick for a Mac or a
# Windows PC. They use the same printfarm folder, slicer\ and third-party\; Docker Desktop's installers leave docker\
# alone. It only needs the files to double-click at the top.
$Universal = $false
if ("$System $Arch" -eq 'all both') {
  $Universal = $true
  foreach ($f in 'install-docker.sh', 'install-docker.ps1', 'printfarm-install-mac.command', 'printfarm-install-windows.cmd') {
    if (-not (Test-Path -LiteralPath (Join-Path $Bundle.FullName $f))) { $Universal = $false }
  }
  if ($Universal) { $ForText = 'any computer: Linux (Ubuntu, Debian, Raspberry Pi OS), a Mac or a Windows PC' }
  else { Note "$($Bundle.Name) has no installers for a Mac or a Windows PC: a stick for Linux only." }
}
if (-not $DockerDesktop) { $DockerDesktop = 'no' }
if ($DockerDesktop -eq 'yes') {
  if (-not $Desktop -or $Desktop -eq 'any') { Fail '-DockerDesktop yes needs -Desktop: mac-arm64, mac-amd64 or windows.' }
  $DockerDesktop = $Desktop
}
$DdUrl = ''; $DdName = ''; $DdFor = ''
switch ($DockerDesktop) {
  'no' { }
  'mac-arm64' { $DdUrl = 'https://desktop.docker.com/mac/main/arm64/Docker.dmg'; $DdName = 'Docker.dmg'; $DdFor = 'a Mac with an Apple chip' }
  'mac-amd64' { $DdUrl = 'https://desktop.docker.com/mac/main/amd64/Docker.dmg'; $DdName = 'Docker.dmg'; $DdFor = 'a Mac with an Intel processor' }
  'windows' { $DdUrl = 'https://desktop.docker.com/win/main/amd64/Docker%20Desktop%20Installer.exe'; $DdName = 'Docker Desktop Installer.exe'; $DdFor = 'a Windows PC' }
  default { Fail "-DockerDesktop must be no, mac-arm64, mac-amd64 or windows (got: $DockerDesktop)." }
}
if ($DockerDesktop -ne 'no' -and $System -ne 'desktop') { Fail '-DockerDesktop is for a stick for a Mac or a Windows PC (-System desktop).' }

# The full OrcaSlicer for the browser is an expert's choice (E2): only with -Orca yes.
if (-not $Orca) { $Orca = 'no' }
if (@('no', 'yes') -notcontains $Orca) { Fail "-Orca must be no or yes (got: $Orca)." }

$SlicerTxt = Join-Path $Bundle.FullName 'slicer.txt'
if (Test-Path -LiteralPath $SlicerTxt) {
  # slicer.txt says which slicer to fetch: it must be the one the folder's SHA256SUMS lists (Kvalitet round 3).
  $line = [IO.File]::ReadAllLines((Join-Path $Bundle.FullName 'SHA256SUMS')) | Where-Object { $_ -match '\s\*?slicer\.txt$' } | Select-Object -First 1
  if ($line -and (Sha $SlicerTxt) -ne ($line -split '\s+')[0]) { Fail "slicer.txt in $($Bundle.Name) does not match the folder's SHA256SUMS.", 'Run this again; if it happens again, use another USB stick.' }
}
$SlicerImage = ''; $SlicerVersion = ''; $OrcaVersion = ''; $OrcaRelease = ''; $AppImages = @{}; $SlicerPins = @{}
if (Test-Path -LiteralPath $SlicerTxt) {
  foreach ($line in [IO.File]::ReadAllLines($SlicerTxt)) {
    if ($line -match '^SLICER_IMAGE=(.+)$') { $SlicerImage = $Matches[1] }
    elseif ($line -match '^ORCA_VERSION=(.+)$') { $OrcaVersion = $Matches[1] }
    elseif ($line -match '^ORCA_RELEASE=(.+)$') { $OrcaRelease = $Matches[1] }
    elseif ($line -match '^SLICER_IMAGE_ID_(amd64|arm64)=(sha256:[0-9a-f]{64})$') { $SlicerPins[$Matches[1]] = $Matches[2] }
    elseif ($line -match '^APPIMAGE_(amd64|arm64)=(\S+) (\d+) ([0-9a-f]{64})$') {
      if ($Matches[2] -match '[/\\]|^\.|\.\.') { Fail "slicer.txt names OrcaSlicer for $($Matches[1]) oddly ($($Matches[2]))." }
      $AppImages[$Matches[1]] = New-Object PSObject -Property @{ Name = $Matches[2]; Size = [long]$Matches[3]; Sum = $Matches[4] }
    }
  }
  $SlicerVersion = ($SlicerImage -split ':')[-1]
} else {
  # A Docker folder from before 1.0.13 does not say which slicer belongs to it.
  if ($Slicer -eq 'yes') { Fail "$($Bundle.Name) has no slicer.txt, so automatic slicing cannot be brought.", 'Download the Docker folder of 1.0.13 or newer.' }
  $Slicer = 'no'
}
if (-not $Slicer) { $Slicer = 'yes' }
if (@('no', 'yes') -notcontains $Slicer) { Fail "-Slicer must be no or yes (got: $Slicer)." }

# The camera add-on: ffmpeg's own archive for each processor, locked in ffmpeg.txt in the Docker folder.
if ($Camera -and @('no', 'yes') -notcontains $Camera) { Fail "-Camera must be no or yes (got: $Camera)." }
$FfTxt = Join-Path $Bundle.FullName 'ffmpeg.txt'
$Ff = @{}; $FfFiles = @{}
if (Test-Path -LiteralPath $FfTxt) {
  $line = [IO.File]::ReadAllLines((Join-Path $Bundle.FullName 'SHA256SUMS')) | Where-Object { $_ -match '\s\*?ffmpeg\.txt$' } | Select-Object -First 1
  if ($line -and (Sha $FfTxt) -ne ($line -split '\s+')[0]) { Fail "ffmpeg.txt in $($Bundle.Name) does not match the folder's SHA256SUMS.", 'Run this again; if it happens again, use another USB stick.' }
  if (-not $Camera) { $Camera = 'yes' }
  foreach ($line in [IO.File]::ReadAllLines($FfTxt)) {
    if ($line -match '^FFMPEG_(VERSION|RELEASE|SOURCE|BUILD_SOURCE|LICENCE)=(.+)$') { $Ff[$Matches[1]] = $Matches[2] }
    elseif ($line -match '^FFMPEG_(amd64|arm64)=(\S+) (\d{1,12}) ([0-9a-f]{64}) \S+$') {
      $FfFiles[$Matches[1]] = New-Object PSObject -Property @{ Name = $Matches[2]; Size = [long]$Matches[3]; Sum = $Matches[4] }
    }
  }
} else {
  if ($Camera -eq 'yes') { Fail "$($Bundle.Name) has no ffmpeg.txt, so the camera add-on cannot be brought.", 'Download the Docker folder of 1.0.21 or newer.' }
  $Camera = 'no'
}

$Work = Join-Path ([IO.Path]::GetTempPath()) ('printfarm-stick.' + [Guid]::NewGuid().ToString('N'))
[void][IO.Directory]::CreateDirectory($Work)
try {
  # --- Docker's package lists, and what to fetch ----------------------------------------------------------
  Step "Reading Docker's package lists from download.docker.com"
  $Plan = @()
  foreach ($s in $Sets) {
    $dist, $code = $s -split '-', 2
    $rel = Join-Path $Work "$s.InRelease"
    if (-not (Download "$Source/$dist/dists/$code/InRelease" $rel)) { FailNet $Source }
    foreach ($a in $Archs) {
      $list = Join-Path $Work "$s.$a.Packages"
      if (-not (Download "$Source/$dist/dists/$code/stable/binary-$a/Packages" $list)) {
        Log "Could not fetch Docker's package list for $dist $code ($a)."
        FailNet $Source
      }
      $want = ListedSum $rel "stable/binary-$a/Packages"
      if (-not $want -or (Sha $list) -ne $want) {
        Fail "Docker's package list for $dist $code ($a) does not match its checksum.", 'Run this again.'
      }
      # The newest version of each package.
      $best = @{}
      $text = [IO.File]::ReadAllText($list) -replace "`r", ''
      foreach ($para in $text -split "`n`n+") {
        $e = @{}
        foreach ($line in $para -split "`n") {
          if ($line -match '^(Package|Version|Filename|Size|SHA256): (.*)$') { $e[$Matches[1]] = $Matches[2].Trim() }
        }
        if ($e.Package -and $Pkgs -contains $e.Package) {
          if (-not $best.ContainsKey($e.Package) -or (Newer $e.Version $best[$e.Package].Version)) { $best[$e.Package] = $e }
        }
      }
      foreach ($p in $Pkgs) {
        if (-not $best.ContainsKey($p)) { Fail "Docker's list for $dist $code ($a) has no package $p." }
        $e = $best[$p]
        $Plan += New-Object PSObject -Property @{ Set = $s; Arch = $a; Size = [long]$e.Size; Sum = $e.SHA256; Path = $e.Filename; Name = ($e.Filename -split '/')[-1]; Kind = 'docker' }
        if ($p -eq 'docker-ce') { Note "$dist $code, ${a}: Docker $($e.Version -replace '^\d+:', '')" }
      }
    }
  }

  # The system's own packages that Docker needs, for Debian and Raspberry Pi OS: the roots and everything
  # they depend on (the first alternative of each), stopping at what every installation has (libc6, and
  # packages that are Essential or of priority required).
  foreach ($s in $Sets) {
    $dist, $code = $s -split '-', 2
    if ($dist -ne 'debian') { continue }
    $rel = Join-Path $Work "sys.$code.InRelease"
    if (-not (Test-Path -LiteralPath $rel) -and -not (Download "$SysSource/dists/$code/InRelease" $rel)) { FailNet $SysSource }
    foreach ($a in $Archs) {
      $gz = Join-Path $Work "sys.$s.$a.Packages.gz"
      if (-not (Download "$SysSource/dists/$code/main/binary-$a/Packages.gz" $gz)) { Log "Could not fetch Debian's package list for $code ($a)."; FailNet $SysSource }
      $want = ListedSum $rel "main/binary-$a/Packages.gz"
      if (-not $want -or (Sha $gz) -ne $want) { Fail "Debian's package list for $code ($a) does not match its checksum.", 'Run this again.' }
      $all = @{}
      $e = @{ Dep = '' }
      $in = New-Object IO.StreamReader (New-Object IO.Compression.GZipStream ([IO.File]::OpenRead($gz)), ([IO.Compression.CompressionMode]::Decompress))
      try {
        while ($null -ne ($line = $in.ReadLine())) {
          if ($line.Length -eq 0) { if ($e.Package) { $all[$e.Package] = $e }; $e = @{ Dep = '' }; continue }
          if ($line -match '^(Package|Priority|Essential|Filename|Size|SHA256): (.*)$') { $e[$Matches[1]] = $Matches[2].Trim() }
          elseif ($line -match '^(Pre-)?Depends: (.*)$') { $e.Dep = $e.Dep + ', ' + $Matches[2] }
        }
        if ($e.Package) { $all[$e.Package] = $e }
      } finally { $in.Dispose() }
      $queue = New-Object System.Collections.Generic.List[string]
      foreach ($r in $SysRoots) {
        if (-not $all.ContainsKey($r)) { Fail "Debian's list for $code ($a) has no package $r." }
        $queue.Add($r)
      }
      for ($i = 0; $i -lt $queue.Count; $i++) {
        foreach ($part in $all[$queue[$i]].Dep -split ',') {
          $x = (($part -replace '\|.*', '') -replace '\(.*', '' -replace ':.*', '').Trim()
          if (-not $x -or $x -eq 'libc6' -or $queue.Contains($x) -or -not $all.ContainsKey($x)) { continue }
          if ($all[$x].Essential -eq 'yes' -or $all[$x].Priority -eq 'required') { continue }
          $queue.Add($x)
        }
      }
      foreach ($q in $queue) {
        $e = $all[$q]
        $Plan += New-Object PSObject -Property @{ Set = $s; Arch = $a; Size = [long]$e.Size; Sum = $e.SHA256; Path = $e.Filename; Name = ($e.Filename -split '/')[-1]; Kind = 'system' }
      }
      Note "debian $code, ${a}: iptables, nftables and what they need ($($queue.Count) small packages)"
    }
  }

  # ImgPlan: read from the registry what the image for each processor is made of, without Docker (I3a). An image
  # already fetched, with the same manifest, is kept (<base>-<arch>.tar and .txt). Returns what is left to fetch.
  function ImgPlan([string]$Key, [string]$Reg, [string]$Repo, [string]$Tag, [string]$Name, [string]$Base) {
    $rbase = "$Reg/v2/$Repo"
    $script:Token = $null
    # The registry says where to ask for a token in the WWW-Authenticate header of a 401. No account is needed.
    $first = $null
    try { $first = RegSend "$rbase/manifests/$Tag" $true } catch { FailNet $Reg }
    if ([int]$first.StatusCode -eq 401) {
      $challenge = ($first.Headers.WwwAuthenticate | ForEach-Object { $_.ToString() }) -join ', '
      if ($challenge -notmatch 'realm="([^"]*)"') { Fail 'the registry asked for a login this tool does not know.' }
      $realm = $Matches[1]
      $service = ''
      if ($challenge -match 'service="([^"]*)"') { $service = $Matches[1] }
      $answer = $null
      try { $answer = RegSend "${realm}?service=${service}&scope=repository:${Repo}:pull" $false } catch { FailNet $realm }
      if (-not $answer.IsSuccessStatusCode) { FailNet $realm }
      $script:Token = ($answer.Content.ReadAsStringAsync().GetAwaiter().GetResult() | ConvertFrom-Json).token
      if (-not $script:Token) { Fail "the answer from $realm had no token." }
    }
    $first.Dispose()
    $topPath = Join-Path $Work "$Key.top"
    if (-not (RegSave "$rbase/manifests/$Tag" $topPath $true)) { FailNet $Reg }
    $top = [IO.File]::ReadAllText($topPath) | ConvertFrom-Json
    $todo = @()
    foreach ($a in $Archs) {
      $entry = @($top.manifests | Where-Object { $_.platform.os -eq 'linux' -and $_.platform.architecture -eq $a })[0]
      if (-not $entry) { Fail "$Name has no image for $a." }
      $mPath = Join-Path $Work "$Key.$a.manifest"
      if (-not (RegSave "$rbase/manifests/$($entry.digest)" $mPath $true)) { FailNet $Reg }
      if (('sha256:' + (Sha $mPath)) -ne $entry.digest) { Fail "the description of the image for $a does not match its checksum.", 'Run this again.' }
      $m = [IO.File]::ReadAllText($mPath) | ConvertFrom-Json
      $layers = @($m.layers)
      if (-not $m.config.digest -or $layers.Count -eq 0) { Fail "could not read the parts of the image for $a." }
      $bytes = ([long]$m.config.size) + ($layers | Measure-Object -Property size -Sum).Sum
      $mb = [Math]::Floor($bytes / 1MB)
      $tar = "$Base-$a.tar"
      $txt = "$Base-$a.txt"
      if ((Test-Path -LiteralPath $tar) -and (Test-Path -LiteralPath $txt) -and ([IO.File]::ReadAllLines($txt) -contains "Manifest: $($entry.digest)")) {
        Note "${a}: already here, and still the newest ($mb MB)"
      } else {
        Note "${a}: $($layers.Count) layers, $mb MB"
        $todo += New-Object PSObject -Property @{ Arch = $a; Digest = $entry.digest; Path = $mPath; Manifest = $m; Layers = $layers;
                                                  Mb = $mb; Bytes = [long]$bytes; RBase = $rbase; Token = $script:Token; Name = $Name; Tag = $Tag; Base = $Base }
      }
    }
    return ,$todo
  }

  $OrcaTodo = @()
  $orcaBytes = [long]0
  if ($Orca -eq 'yes') {
    Step "Reading what the full OrcaSlicer is made of, from $($Registry -replace '^https://', '')"
    $OrcaTodo = ImgPlan 'orca' $Registry $OrcaRepo $OrcaTag $OrcaImage (Join-Path $Tp 'orcaslicer')
    foreach ($o in $OrcaTodo) { $orcaBytes += $o.Bytes }
  }
  $SlicerTodo = @()
  $AppTodo = @()
  $slicerBytes = [long]0; $slImgBytes = [long]0
  if ($Slicer -eq 'yes') {
    Step "Reading what the slicer is made of, from $($SRegistry -replace '^https://', '')"
    $sref = $SlicerImage -replace '^ghcr\.io/', ''
    $SlicerTodo = ImgPlan 'slicer' $SRegistry ($sref -replace ':[^:]*$', '') $SlicerVersion $SlicerImage (Join-Path $Sl "printfarm-slicer-$SlicerVersion")
    foreach ($o in $SlicerTodo) { $slicerBytes += $o.Bytes }
    $slImgBytes = $slicerBytes
    foreach ($a in $Archs) {
      # Only the image this version of printfarm names by its ID (slicer.txt, in the folder's SHA256SUMS).
      $found = ([IO.File]::ReadAllText((Join-Path $Work "slicer.$a.manifest")) | ConvertFrom-Json).config.digest
      if ($SlicerPins[$a]) {
        if ($found -ne $SlicerPins[$a]) { Fail 'the slicer on GitHub is not the one this printfarm names, so it was not fetched.', "Expected the image $($SlicerPins[$a]), found $found. Run this again later, or without automatic slicing." }
      } else { Note "slicer.txt locks no image for $a (a development build): the image is taken as ghcr.io gives it." }
      $ai = $AppImages[$a]
      if (-not $ai) { Fail "slicer.txt in $($Bundle.Name) has no OrcaSlicer for $a." }
      $f = Join-Path $Tp $ai.Name
      if ((Test-Path -LiteralPath $f) -and (Get-Item -LiteralPath $f).Length -eq $ai.Size -and (Sha $f) -eq $ai.Sum) {
        Note "OrcaSlicer $OrcaVersion for ${a}: already here"
      } else {
        Note "OrcaSlicer $OrcaVersion for ${a}: $([Math]::Floor($ai.Size / 1MB)) MB"
        $AppTodo += $a
        $slicerBytes += $ai.Size
      }
    }
  }

  # The camera add-on
  $CamTodo = @()
  $camBytes = [long]0
  if ($Camera -eq 'yes') {
    Step "The camera add-on: ffmpeg $($Ff.VERSION)"
    foreach ($a in $Archs) {
      $c = $FfFiles[$a]
      if (-not $c) { Fail "ffmpeg.txt in $($Bundle.Name) has no ffmpeg for $a." }
      if ($c.Name -match '[/\\]|^\.|\.\.') { Fail "ffmpeg.txt names ffmpeg for $a oddly ($($c.Name))." }
      $f = Join-Path (Join-Path (Join-Path $Tp 'ffmpeg') $a) $c.Name
      if ((Test-Path -LiteralPath $f) -and (Sha $f) -eq $c.Sum) {
        Note "ffmpeg for ${a}: already here"
      } else {
        Note "ffmpeg for ${a}: $([Math]::Floor($c.Size / 1MB)) MB"
        $CamTodo += $a
        $camBytes += $c.Size
      }
    }
  }

  # Docker Desktop's installer: its size from the server, about 600 MB when it does not say
  $ddBytes = [long]0; $ddSize = [long]0; $DdTodo = $false
  $DdFile = if ($DdName) { Join-Path (Join-Path $Tp 'docker-desktop') $DdName } else { '' }
  if ($DdUrl) {
    if ($env:PRINTFARM_STICK_DD_URL) { $DdUrl = $env:PRINTFARM_STICK_DD_URL }  # for the tests
    try {
      $head = $client.SendAsync((New-Object System.Net.Http.HttpRequestMessage ([System.Net.Http.HttpMethod]::Head), $DdUrl)).GetAwaiter().GetResult()
      if ($head.Content.Headers.ContentLength) { $ddSize = [long]$head.Content.Headers.ContentLength }
    } catch { $ddSize = 0 }
    if ((Test-Path -LiteralPath $DdFile) -and $ddSize -gt 0 -and (Get-Item -LiteralPath $DdFile).Length -eq $ddSize) {
      Note "Docker Desktop's installer for ${DdFor}: already here"
    } else {
      $DdTodo = $true
      $ddBytes = if ($ddSize -gt 0) { $ddSize } else { [long]600MB }
      Note "Docker Desktop's installer for ${DdFor}: $([int]($ddBytes / 1MB)) MB, from $DdUrl"
    }
  }
  $planBytes = [long](($Plan | Measure-Object -Property Size -Sum).Sum)
  $totalBytes = $planBytes + $orcaBytes + $slicerBytes + $camBytes + $ddBytes
  $freeBytes = [long](New-Object IO.DriveInfo ([IO.Path]::GetPathRoot($Here))).AvailableFreeSpace
  Step 'What will be fetched'
  if ($Plan.Count) { Note "$($Plan.Count) files, $([int]($planBytes / 1MB)) MB in all, to the folder docker in $Here." }
  if ($OrcaTodo.Count -gt 0) { Note "The full OrcaSlicer, $([int]($orcaBytes / 1MB)) MB, to the folder third-party. It needs twice that while it is put together." }
  if ($slicerBytes -gt 0) { Note "Automatic slicing, $([int]($slicerBytes / 1MB)) MB, to the folders slicer and third-party." }
  if ($camBytes -gt 0) { Note "The camera add-on, $([int]($camBytes / 1MB)) MB, to the folder third-party." }
  Note "Free space there: $([int]($freeBytes / 1MB)) MB."
  # Twice the images while they are put together on the stick; the AppImages and the rest once
  $needBytes = $planBytes + $orcaBytes * 2 + $slicerBytes + [long]$slImgBytes + $camBytes + $ddBytes + 10MB
  $whereText = if ($InFolder) { 'this computer' } else { $StickName }
  if ($freeBytes -le $needBytes) {
    Fail "there is too little room on ${whereText}: it needs about $(Gb $needBytes), and has $(Gb $freeBytes) free.",
      'Use a larger USB stick, fewer add-ons, or "Choose one Linux system to save space" (about 750 MB).'
  }
  $addons = @()
  if ($Slicer -eq 'yes') { $addons += 'automatic slicing' }
  if ($Camera -eq 'yes') { $addons += 'camera add-on' }
  if ($Orca -eq 'yes') { $addons += 'OrcaSlicer in the browser' }
  $addonsText = if ($addons.Count) { $addons -join ', ' } else { 'none' }
  Say ''
  Say 'Ready to make the stick'
  Say "  For:        $ForText"
  Say "  Add-ons:    $addonsText"
  if ($DdName) { Say "  Also:       Docker Desktop's installer, for $DdFor" }
  if ($InFolder) { Say "  Folder:     $Here" } else {
    Say "  USB stick:  $StickName, $(GbOf $Here) GB free"
    if ($StickSub) { Say "  Folder:     $($StickSub.Replace('/', '\')), on the stick" }
  }
  if ($script:TgzGot) { Say "  Download:   about $(Gb $totalBytes) more (printfarm itself, $(Gb $script:TgzGot), is fetched)" }
  else { Say "  Download:   about $(Gb $totalBytes)" }
  if (-not $Yes -and -not $env:PRINTFARM_STICK_YES) {
    if (-not $Tty) { Fail 'nobody is at the keyboard, and -Yes is not given.' }
    Say ''
    Write-Host 'Press Enter to start, or close this window to stop.'
    [void](ReadLine)
  }
  Say ''
  Say 'Making the stick. Leave it plugged in until the files have been checked.'

  # --- fetch and check ------------------------------------------------------------------------------------
  if ($Sets.Count) { ProgressStart $totalBytes 'Docker' } else { ProgressStart $totalBytes 'printfarm' }
  if ($Sets.Count) {
  Step "Fetching Docker's packages"
  [void][IO.Directory]::CreateDirectory($Out)
  # Docker's key is the same file for Ubuntu and Debian. It is taken from the first system chosen.
  if (-not (Download "$Source/$(($Sets[0] -split '-', 2)[0])/gpg" (Join-Path $Out 'docker.asc'))) { FailNet $Source }
  $i = 0
  foreach ($f in $Plan) {
    $i++
    $dir = Join-Path (Join-Path $Out $f.Set) $f.Arch
    $from = "$Source/$(($f.Set -split '-', 2)[0])"
    if ($f.Kind -eq 'system') { $dir = Join-Path $dir 'system'; $from = $SysSource }
    [void][IO.Directory]::CreateDirectory($dir)
    $file = Join-Path $dir $f.Name
    if ((Test-Path -LiteralPath $file) -and (Sha $file) -eq $f.Sum) { Note "$i/$($Plan.Count)  already here: $($f.Name)" }
    else {
      Note "$i/$($Plan.Count)  $($f.Name) ($($f.Size) bytes)"
      Need (GetSum "$from/$($f.Path)" $file $f.Sum) $from "$($f.Name) does not match its checksum"
    }
    $script:PDone += $f.Size
    Progress $script:PDone
  }

  # The lists the installer checks the packages against, and older versions of the packages out of the way.
  foreach ($s in $Sets) {
    foreach ($a in $Archs) {
      $dir = Join-Path (Join-Path $Out $s) $a
      Copy-Item -LiteralPath (Join-Path $Work "$s.InRelease") -Destination (Join-Path $dir 'InRelease') -Force
      Copy-Item -LiteralPath (Join-Path $Work "$s.$a.Packages") -Destination (Join-Path $dir 'Packages') -Force
      $sysGz = Join-Path $Work "sys.$s.$a.Packages.gz"
      $kinds = @(@{ Kind = 'docker'; Dir = $dir })
      if (Test-Path -LiteralPath $sysGz) {
        $sysDir = Join-Path $dir 'system'
        Copy-Item -LiteralPath (Join-Path $Work "sys.$(($s -split '-', 2)[1]).InRelease") -Destination (Join-Path $sysDir 'InRelease') -Force
        Copy-Item -LiteralPath $sysGz -Destination (Join-Path $sysDir 'Packages.gz') -Force
        $kinds += @{ Kind = 'system'; Dir = $sysDir }
      }
      foreach ($k in $kinds) {
        $keep = @($Plan | Where-Object { $_.Set -eq $s -and $_.Arch -eq $a -and $_.Kind -eq $k.Kind } | ForEach-Object { $_.Name })
        foreach ($old in Get-ChildItem -LiteralPath $k.Dir -Filter '*.deb') {
          if ($keep -notcontains $old.Name) { Note "Removing an older package: $($old.Name)"; Remove-Item -LiteralPath $old.FullName -Force }
        }
      }
    }
  }
  $lines = @(
    "Docker's packages, fetched by printfarm-stick from $Source",
    "The packages in the folders named system are Debian's own, fetched from $SysSource",
    "Fetched: $([DateTime]::UtcNow.ToString('yyyy-MM-dd HH:mm')) UTC",
    "They are Docker's and Debian's own files, under their own licences. printfarm does not distribute them.",
    '')
  $lines += $Plan | ForEach-Object { if ($_.Kind -eq 'system') { "$($_.Set)/$($_.Arch)/system/$($_.Name)  sha256:$($_.Sum)" } else { "$($_.Set)/$($_.Arch)/$($_.Name)  sha256:$($_.Sum)" } }
  WriteText (Join-Path $Out 'SOURCE.txt') (($lines -join "`n") + "`n")
  }

  # --- the images ------------------------------------------------------------------------------------------------
  # Every part is checked against its digest and kept between runs, so a run that is cut off goes on where
  # it stopped. The file is an OCI image layout with a manifest.json beside it, as plain ustar: that is what
  # `docker load` takes both with and without the containerd image store (I3a).
  function ImgFetch($o) {
    $a = $o.Arch
    $script:Token = $o.Token
    $parts = "$($o.Base)-$a.parts"
    $blobs = Join-Path (Join-Path $parts 'blobs') 'sha256'
    [void][IO.Directory]::CreateDirectory($blobs)
    $config = $o.Manifest.config.digest
    $all = @(New-Object PSObject -Property @{ digest = $config; size = [long]$o.Manifest.config.size }) + $o.Layers
    $i = 0
    foreach ($b in $all) {
      if ($b.digest -notmatch '^sha256:[0-9a-f]{64}$') { Fail "unexpected digest $($b.digest)." }
      $file = Join-Path $blobs $b.digest.Substring(7)
      if ((Test-Path -LiteralPath $file) -and ('sha256:' + (Sha $file)) -eq $b.digest) {
        Note "$i/$($o.Layers.Count)  already here"
      } else {
        Note "$i/$($o.Layers.Count)  $([Math]::Floor([long]$b.size / 1MB)) MB"
        Need (GetSum "$($o.RBase)/blobs/$($b.digest)" $file $b.digest.Substring(7) $true) $o.RBase "a part of $($o.Name) does not match its checksum"
      }
      $script:PDone += [long]$b.size
      Progress $script:PDone
      $i++
    }
    $built = ([IO.File]::ReadAllText((Join-Path $blobs $config.Substring(7))) | ConvertFrom-Json).architecture
    if ($built -ne $a) { Fail "the image is not built for $a." }
    Copy-Item -LiteralPath $o.Path -Destination (Join-Path $blobs $o.Digest.Substring(7)) -Force
    $mediaType = $o.Manifest.mediaType
    if (-not $mediaType) { $mediaType = 'application/vnd.oci.image.manifest.v1+json' }
    # The JSON is written by hand so that both tools give the same bytes.
    WriteText (Join-Path $parts 'oci-layout') '{"imageLayoutVersion":"1.0.0"}'
    WriteText (Join-Path $parts 'index.json') ('{"schemaVersion":2,"mediaType":"application/vnd.oci.image.index.v1+json","manifests":[{"mediaType":"' + $mediaType + '","digest":"' + $o.Digest + '","size":' + (Get-Item -LiteralPath $o.Path).Length + ',"annotations":{"io.containerd.image.name":"' + $o.Name + '","org.opencontainers.image.ref.name":"' + $o.Tag + '"},"platform":{"architecture":"' + $a + '","os":"linux"}}]}')
    $list = ($o.Layers | ForEach-Object { '"blobs/sha256/' + $_.digest.Substring(7) + '"' }) -join ','
    WriteText (Join-Path $parts 'manifest.json') ('[{"Config":"blobs/sha256/' + $config.Substring(7) + '","RepoTags":["' + $o.Name + '"],"Layers":[' + $list + ']}]')
    Note 'Putting the file together'
    $tar = "$($o.Base)-$a.tar"
    & tar --format=ustar -cf "$tar.part" -C $parts oci-layout index.json blobs manifest.json
    if ($LASTEXITCODE -ne 0) { Fail "could not write the file for $($o.Name).", 'The stick may be full or damaged. Try another USB stick.' }
    Move-Item -LiteralPath "$tar.part" -Destination $tar -Force
    Remove-Item -LiteralPath $parts -Recurse -Force
    return $tar
  }

  $script:PLabel = 'OrcaSlicer in the browser'
  foreach ($o in $OrcaTodo) {
    $a = $o.Arch
    Step "Fetching the full OrcaSlicer for $a"
    [void][IO.Directory]::CreateDirectory($Tp)
    $tar = ImgFetch $o
    WriteText (Join-Path $Tp "orcaslicer-$a.txt") ((@(
      'The full OrcaSlicer for the browser, fetched by printfarm-stick',
      "Image: $OrcaImage",
      "Manifest: $($o.Digest)",
      "Processor: $a",
      "Fetched: $([DateTime]::UtcNow.ToString('yyyy-MM-dd HH:mm')) UTC, from $($Registry -replace '^https://', '')",
      "SHA256: $(Sha $tar)  orcaslicer-$a.tar",
      "Load it with: docker load -i orcaslicer-$a.tar",
      '',
      "The image is LinuxServer.io's (its packaging is GPL-3.0) with OrcaSlicer (AGPL-3.0) inside.",
      'It is their file, fetched by you from its source. printfarm does not distribute it.') -join "`n") + "`n")
    Note "Done: third-party/orcaslicer-$a.tar ($([Math]::Floor((Get-Item -LiteralPath $tar).Length / 1MB)) MB)"
  }

  # --- automatic slicing ------------------------------------------------------------------------------------------
  $script:PLabel = 'automatic slicing'
  foreach ($o in $SlicerTodo) {
    $a = $o.Arch
    Step "Fetching printfarm's slicer for $a"
    [void][IO.Directory]::CreateDirectory($Sl)
    $tar = ImgFetch $o
    $n = "printfarm-slicer-$SlicerVersion-$a.tar"
    WriteText (Join-Path $Sl "printfarm-slicer-$SlicerVersion-$a.txt") ((@(
      "printfarm's slicer for automatic slicing, fetched by printfarm-stick",
      "Image: $SlicerImage",
      "Manifest: $($o.Digest)",
      "Processor: $a",
      "Fetched: $([DateTime]::UtcNow.ToString('yyyy-MM-dd HH:mm')) UTC, from $($SRegistry -replace '^https://', '')",
      "SHA256: $(Sha $tar)  $n",
      "The installer loads it when automatic slicing is chosen: docker load -i $n") -join "`n") + "`n")
    Note "Done: slicer/$n ($([Math]::Floor((Get-Item -LiteralPath $tar).Length / 1MB)) MB)"
  }
  foreach ($a in $AppTodo) {
    $ai = $AppImages[$a]
    Step "Fetching OrcaSlicer $OrcaVersion for $a ($([Math]::Floor($ai.Size / 1MB)) MB)"
    [void][IO.Directory]::CreateDirectory($Tp)
    $f = Join-Path $Tp $ai.Name
    Need (GetSum "$OrcaRelease$($ai.Name)" $f $ai.Sum) $OrcaRelease "$($ai.Name) does not match the checksum in slicer.txt"
    if ((Get-Item -LiteralPath $f).Length -ne $ai.Size) { Remove-Item -LiteralPath $f -Force; Fail "$($ai.Name) does not match the checksum in slicer.txt.", 'Run this again.' }
    $script:PDone += $ai.Size
    Progress $script:PDone
    WriteText (Join-Path $Tp "OrcaSlicer-$a.txt") ((@(
      "OrcaSlicer $OrcaVersion, the official AppImage, fetched by printfarm-stick from $OrcaRelease",
      "SHA256: $($ai.Sum)  $($ai.Name)",
      'OrcaSlicer is AGPL-3.0. The installer puts it in the slicer''s data folder, which unpacks it unchanged.',
      'It is OrcaSlicer''s own file, fetched by you from its source. printfarm does not distribute it.') -join "`n") + "`n")
  }

  # --- the camera add-on ------------------------------------------------------------------------------------------
  $script:PLabel = 'camera add-on'
  foreach ($a in $CamTodo) {
    $c = $FfFiles[$a]
    Step "Fetching ffmpeg $($Ff.VERSION) for $a ($([Math]::Floor($c.Size / 1MB)) MB)"
    $dir = Join-Path (Join-Path $Tp 'ffmpeg') $a
    [void][IO.Directory]::CreateDirectory($dir)
    # An older build from an earlier run of this tool: only its own files, by their name.
    Get-ChildItem -LiteralPath $dir -File | Where-Object { $_.Name -like 'ffmpeg-*.tar.xz' -or $_.Name -like 'ffmpeg-*.tar.xz.part' } |
      ForEach-Object { Remove-Item -LiteralPath $_.FullName -Force }
    $f = Join-Path $dir $c.Name
    Need (GetSum "$($Ff.RELEASE)$($c.Name)" $f $c.Sum) $Ff.RELEASE "$($c.Name) does not match the checksum in ffmpeg.txt"
    $script:PDone += $c.Size
    Progress $script:PDone
  }
  # --- Docker Desktop's installer (operator 2026-12-18) ----------------------------------------------------------
  # Docker's own file, fetched over HTTPS from desktop.docker.com. Docker gives no checksum for it at a fixed
  # address, so only its size is checked; the computer that runs it checks Docker's own signature on it.
  if ($DdTodo) {
    $script:PLabel = "Docker Desktop's installer"
    Step "Fetching Docker Desktop's installer for $DdFor"
    [void][IO.Directory]::CreateDirectory((Split-Path -Parent $DdFile))
    # No checksum, and a "latest" address: never joined from two downloads (Kvalitet N1)
    if (-not (Download $DdUrl "$DdFile.part" $false $true)) { FailNet $DdUrl }
    if ($ddSize -gt 0 -and (Get-Item -LiteralPath "$DdFile.part").Length -ne $ddSize) {
      Remove-Item -LiteralPath "$DdFile.part" -Force
      Fail "Docker Desktop's installer came incomplete.", 'Run this again.'
    }
    Move-Item -LiteralPath "$DdFile.part" -Destination $DdFile -Force
    $script:PDone += $ddBytes
    Progress $script:PDone
    WriteText (Join-Path (Split-Path -Parent $DdFile) 'SOURCE.txt') ((@(
      "Docker Desktop's installer, for $DdFor, fetched by printfarm-stick from $DdUrl",
      "Fetched: $([DateTime]::UtcNow.ToString('yyyy-MM-dd HH:mm')) UTC, $((Get-Item -LiteralPath $DdFile).Length) bytes",
      'Docker Desktop is Docker''s own program, under Docker''s own terms. They say who may use it for free and who',
      'needs a paid subscription: https://www.docker.com/legal/docker-subscription-service-agreement/',
      'It is Docker''s file, fetched by you from its source. printfarm does not distribute it.') -join "`n") + "`n")
  }
  Progress $totalBytes -Force
  ProgressEnd
  # The files to double-click on a Mac or a Windows PC, at the top of the stick
  if ($System -eq 'desktop' -or $Universal) {
    foreach ($f in 'printfarm-install-mac.command', 'printfarm-install-windows.cmd') {
      Copy-Item -LiteralPath (Join-Path $Bundle.FullName $f) -Destination (Join-Path $Here $f) -Force
    }
  }
  if ($Camera -eq 'yes') {
    foreach ($a in $Archs) {
      $c = $FfFiles[$a]
      $dir = Join-Path (Join-Path $Tp 'ffmpeg') $a
      # The licence text beside it too, where this computer's tar can read the archive (not every Windows can).
      $entry = ($c.Name -replace '\.tar\.xz$', '') + '/LICENSE.txt'
      $lic = Join-Path $dir 'LICENSE.txt'
      Remove-Item -LiteralPath $lic -Force -ErrorAction SilentlyContinue
      $un = Join-Path $Work "ffmpeg.$a"
      [void][IO.Directory]::CreateDirectory($un)
      try {
        & tar -xf (Join-Path $dir $c.Name) -C $un $entry 2>$null
        if ($LASTEXITCODE -eq 0) { Copy-Item -LiteralPath (Join-Path $un $entry) -Destination $lic -Force }
      } catch { Remove-Item -LiteralPath $lic -Force -ErrorAction SilentlyContinue }
      $where = if (Test-Path -LiteralPath $lic) { 'inside the archive and beside this file' } else { 'inside the archive' }
      WriteText (Join-Path $dir 'SOURCE-CODE.txt') ((@(
        "ffmpeg $($Ff.VERSION), fetched by printfarm-stick from $($Ff.RELEASE)",
        "SHA256: $($c.Sum)  $($c.Name)",
        "Licence: $($Ff.LICENCE). The text is LICENSE.txt, $where.",
        "Source code: $($Ff.SOURCE)",
        "How it was built: $($Ff.BUILD_SOURCE)",
        'It is their file, fetched by you from its source. printfarm does not distribute it.') -join "`n") + "`n")
    }
  }

  # --- read back what was written ---------------------------------------------------------------------------------
  # Every file read back from where it was written, against its checksum: a stick that loses data is found here.
  Step 'Checking what was written'
  $check = @()
  $want = Listed 'printfarm-install-linux.sh'
  if ($want) { $check += New-Object PSObject -Property @{ Sum = $want; Path = (Join-Path $Here 'printfarm-install-linux.sh') } }
  foreach ($l in [IO.File]::ReadAllLines((Join-Path $Bundle.FullName 'SHA256SUMS'))) {
    $parts = $l -split '\s+', 2
    if ($parts.Count -ne 2) { continue }
    $check += New-Object PSObject -Property @{ Sum = $parts[0]; Path = (Join-Path $Bundle.FullName ($parts[1] -replace '^\*', '')) }
  }
  foreach ($t in @(Get-ChildItem -Path (Join-Path $Sl 'printfarm-slicer-*.tar'), (Join-Path $Tp 'orcaslicer-*.tar') -ErrorAction SilentlyContinue)) {
    $txt = [IO.Path]::ChangeExtension($t.FullName, '.txt')
    $line = [IO.File]::ReadAllLines($txt) | Where-Object { $_ -like 'SHA256: *' } | Select-Object -First 1
    $check += New-Object PSObject -Property @{ Sum = ($line -split ' ')[1]; Path = $t.FullName }
  }
  if ($Camera -eq 'yes') {
    foreach ($a in $Archs) {
      $c = $FfFiles[$a]
      $check += New-Object PSObject -Property @{ Sum = $c.Sum; Path = (Join-Path (Join-Path (Join-Path $Tp 'ffmpeg') $a) $c.Name) }
    }
  }
  $checkBytes = [long]0
  foreach ($c in $check) { if (Test-Path -LiteralPath $c.Path) { $checkBytes += (Get-Item -LiteralPath $c.Path).Length } }
  ProgressStart $checkBytes 'checking what was written to the stick'
  foreach ($c in $check) {
    if (-not (Test-Path -LiteralPath $c.Path) -or (Sha $c.Path) -ne $c.Sum) {
      Fail "$(Split-Path -Leaf $c.Path) does not match its checksum when read back.", 'The stick may be damaged. Use another USB stick.'
    }
    $script:PDone += (Get-Item -LiteralPath $c.Path).Length
    Progress $script:PDone
  }
  Progress $checkBytes -Force
  ProgressEnd
  Note 'Read back and checked.'
  Step 'Done'
  $stickBytes = (Get-Item -LiteralPath (Join-Path $Here 'printfarm-install-linux.sh')).Length
  foreach ($d in @($Bundle.FullName, $Out, $Tp, $Sl)) {
    if (Test-Path -LiteralPath $d) { $stickBytes += (Get-ChildItem -LiteralPath $d -Recurse -File | Measure-Object -Property Length -Sum).Sum }
  }
  Note "The USB stick needs $([Math]::Floor($stickBytes / 1MB) + 1) MB."
  $minutes = [int][Math]::Round(((Get-Date) - $TStart).TotalMinutes)
  $took = if ($minutes -lt 1) { 'It took less than a minute.' } elseif ($minutes -eq 1) { 'It took 1 minute.' } else { "It took $minutes minutes." }
  Say ''
  if ($InFolder) {
    Say "Done. The files are ready in a folder: $(Gb $stickBytes), checked. $took"
    Say ''
    Say 'Next'
    if ($SubKnown -and $StickSub) { Say "  1. Copy all files and folders into the folder $($StickSub.Replace('/', '\')) on an exFAT or FAT32 USB stick:" }
    elseif ($SubKnown) { Say '  1. Copy all files and folders directly onto an exFAT or FAT32 USB stick (at its top):' }
    else { Say '  1. Copy all files and folders onto an exFAT or FAT32 USB stick (to its top, or into a folder of their own):' }
    Say "       $Here"
    $what = if ($System -eq 'desktop') { "READ-ME-FIRST.txt, printfarm-install-mac.command, printfarm-install-windows.cmd, $($Bundle.Name)" } elseif ($Universal) { "READ-ME-FIRST.txt, printfarm-install-linux.sh, printfarm-install-mac.command, printfarm-install-windows.cmd, $($Bundle.Name), docker" } else { "READ-ME-FIRST.txt, printfarm-install-linux.sh, $($Bundle.Name), docker" }
    if (Test-Path -LiteralPath $Sl) { $what += ', slicer' }
    if (Test-Path -LiteralPath $Tp) { $what += ', third-party' }
    Say "     $what"
  } else {
    Say "Done. The USB stick is ready: $(Gb $stickBytes), checked. $took"
    Say ''
    Say 'Next'
    Say "  1. Remove $StickName safely (the USB icon at the bottom right) before you pull it out."
  }
  foreach ($l in (TargetSteps 2)) { Say $l }
  # What the stick is for, on the stick itself: a stick in a drawer, or handed to someone else, says which computer it
  # installs on and what to do, and that another computer needs another stick.
  $notFor = if ($Universal) { $null }
    elseif ($System -ne 'desktop') { 'It is not for a Mac or a Windows PC. For one, make another stick with printfarm-stick (choice 1 or 3).' }
    elseif ($Desktop -eq 'any') { 'It is not for a Linux computer. For one, make another stick with printfarm-stick.' }
    else { 'It is not for a Linux computer, or another kind of Mac or PC. For one, make another stick with printfarm-stick.' }
  $addonsText = if ($addons.Count) { $addons -join ', ' } else { 'none' }
  $readme = @("printfarm $(if ($Released) { $ReleaseTag } else { $Bundle.Name }): an installer USB stick", "Made $(Get-Date -Format 'yyyy-MM-dd HH:mm') by printfarm-stick.", '',
    "This stick installs printfarm on: $ForText.", "Add-ons on it: $addonsText.") + @($notFor | Where-Object { $_ }) + @('', 'What to do') + (TargetSteps 1) +
    @('', "The guide, step by step: $Guide", 'What was downloaded and checked: printfarm-stick.txt')
  try { WriteText (Join-Path $Here 'READ-ME-FIRST.txt') (($readme -join "`r`n") + "`r`n") } catch { Note 'could not write READ-ME-FIRST.txt' }
  Say ''
  Say "The guide, step by step: $Guide"
  if ($script:LogHome -eq $Here) {
    if ($InFolder) { Say 'What was downloaded and checked: printfarm-stick.txt in that folder' }
    else { Say "What was downloaded and checked: printfarm-stick.txt $(OnStick '\')" }
  }
} finally {
  $client.Dispose()
  if (Test-Path -LiteralPath $Work) { Remove-Item -LiteralPath $Work -Recurse -Force }
}
