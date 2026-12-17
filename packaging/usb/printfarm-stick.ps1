# printfarm-stick: makes a USB stick for a printfarm machine that has no network (scenario B in
# docs/design/installer-docker.md, step I3b). Run it on a Windows PC that is online, in the folder that
# holds printfarm-install-linux.sh and the folder printfarm-docker-<version>:
#
#   powershell -ExecutionPolicy Bypass -File printfarm-stick.ps1
#
# It asks about the add-ons one at a time (automatic slicing, the full OrcaSlicer, the camera), and fetches, for every system and processor printfarm runs on
# unless told otherwise (E2, operator 2026-12-10), Docker's own packages from download.docker.com, checks each
# against the checksum in Docker's package list, and puts them in the folder docker next to the installer.
# The installer checks Docker's signature on the list before it installs anything.
#
# With automatic slicing (the default) it also fetches printfarm's slicer image from ghcr.io into slicer, and
# the OrcaSlicer AppImage it uses, locked in slicer.txt, into third-party. The full OrcaSlicer for the browser
# (lscr.io/linuxserver/orcaslicer) only with -Orca yes. The images need tar, which comes with Windows 10 and
# later. The camera add-on (ffmpeg, locked in ffmpeg.txt, the default) goes into third-party/ffmpeg/<processor>
# with its licence and where its source code is. "-Help" says what it does.
#
# Written for the PowerShell that comes with Windows (5.1) and for PowerShell 7.
# Settings: -System (ubuntu-24.04, ubuntu-26.04, debian-12, debian-13, pios or all, default all),
# -Arch (amd64, arm64 or both, default both), -Orca (no or yes, default no), -Slicer (yes or no, default yes),
# -Camera (yes or no, default yes) and -Yes.
# Keep it in step with printfarm-stick.sh.
param(
  [string]$System = $env:PRINTFARM_STICK_SYSTEM,
  [string]$Arch = $env:PRINTFARM_STICK_ARCH,
  [string]$Orca = $env:PRINTFARM_STICK_ORCA,
  [string]$Slicer = $env:PRINTFARM_STICK_SLICER,
  [string]$Camera = $env:PRINTFARM_STICK_CAMERA,
  [string]$Way = $env:PRINTFARM_STICK_WAY,
  [string]$Dest = $env:PRINTFARM_STICK_DEST,
  [switch]$Yes,
  [switch]$Help
)
$ErrorActionPreference = 'Stop'
if ($Help) {
  @(
    'printfarm-stick: makes a USB stick for a printfarm machine that has no internet, for printfarm in Docker.',
    '',
    '  powershell -ExecutionPolicy Bypass -File printfarm-stick.ps1',
    '',
    'Run it on a Windows PC that is online, in a folder that holds printfarm-install-linux.sh and the folder',
    'printfarm-docker-<version> (unpacked from printfarm-docker-<version>.tar.gz). It asks about',
    'the add-ons one at a time: automatic slicing (default yes), the full OrcaSlicer (default no) and the camera',
    '(default yes), and then fetches for every system and processor printfarm runs on',
    '(Ubuntu 24.04 and 26.04, Debian 12 and 13, Raspberry Pi OS; PC and ARM), checked against their checksums:',
    '  docker\        Docker''s own packages (and iptables and nftables for Debian)',
    '  slicer\        printfarm''s slicer for automatic slicing, from ghcr.io',
    '  third-party\   the OrcaSlicer it uses, and ffmpeg for the cameras of X1, H2 and P2S printers, from GitHub',
    'That is about 1.9 GB. Making the stick is the only step that uses the internet. It says how large the stick',
    'must be; copy everything in the folder to it.',
    'The add-ons without questions: -Slicer yes or no, -Orca yes or no, -Camera yes or no.',
    '',
    'A smaller stick for one machine (about 750 MB): say which system and processor it has, for example',
    '  powershell -ExecutionPolicy Bypass -File printfarm-stick.ps1 -System ubuntu-24.04 -Arch amd64',
    '-System: ubuntu-24.04, ubuntu-26.04, debian-12, debian-13, pios or all (default all).',
    '-Arch: amd64 (an ordinary PC), arm64 (a Raspberry Pi) or both (default both).',
    '',
    'The full OrcaSlicer for the browser (about 1.3 GB for each processor): -Orca yes.',
    'Docker without the slicer: -Slicer no.',
    'Without a keyboard: also -Yes.'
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

function Step([string]$Text) { Write-Host ''; Write-Host "==> $Text" }
function Note([string]$Text) { Write-Host "    $Text" }
function Fail([string[]]$Lines) {
  Write-Host ''; Write-Host "!!  $($Lines[0])"
  foreach ($l in $Lines | Select-Object -Skip 1) { Write-Host "    $l" }
  exit 1
}
function Sha([string]$Path) { return (Get-FileHash -Algorithm SHA256 -LiteralPath $Path).Hash.ToLower() }
function Ask([int]$Highest, [int]$Default, [int]$Lowest = 1) {
  # A $Default of -1: no default, a number must be typed
  while ($true) {
    $a = if ($Default -ge 0) { Read-Host "    Type the number and press Enter (Enter alone gives $Default)" } else { Read-Host '    Type the number and press Enter' }
    if (-not $a -and $Default -ge 0) { return $Default }
    $n = 0
    if ([int]::TryParse($a, [ref]$n) -and $n -ge $Lowest -and $n -le $Highest) { return $n }
    Note "Type a number from 1 to $Highest."
  }
}

function AskYesNo([string]$Default) {
  # Returns 'yes' or 'no'. $Default is y or n: what Enter alone gives.
  while ($true) {
    $a = Read-Host "    Type y or n and press Enter (Enter alone gives $Default)"
    if (-not $a) { $a = $Default }
    if (@('y', 'yes') -contains $a) { return 'yes' }
    if (@('n', 'no') -contains $a) { return 'no' }
    Note 'Type y or n.'
  }
}

$client = New-Object System.Net.Http.HttpClient
$client.Timeout = [Threading.Timeout]::InfiniteTimeSpan
function Fetch([string]$Url, [string]$Path) {
  # Returns $true when the file is fetched. Never throws: the caller says what went wrong.
  try {
    $res = $client.GetAsync($Url, [System.Net.Http.HttpCompletionOption]::ResponseHeadersRead).GetAwaiter().GetResult()
    if (-not $res.IsSuccessStatusCode) { $res.Dispose(); return $false }
    $in = $res.Content.ReadAsStreamAsync().GetAwaiter().GetResult()
    $file = [IO.File]::Create($Path)
    try { $in.CopyTo($file) } finally { $file.Dispose(); $in.Dispose(); $res.Dispose() }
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
    $in = $res.Content.ReadAsStreamAsync().GetAwaiter().GetResult()
    $file = [IO.File]::Create($Path)
    try { $in.CopyTo($file) } finally { $file.Dispose(); $in.Dispose(); $res.Dispose() }
    return $true
  } catch { return $false }
}
function WriteText([string]$Path, [string]$Text) { [IO.File]::WriteAllText($Path, $Text, (New-Object System.Text.UTF8Encoding $false)) }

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

$ToolDir = Split-Path -Parent $MyInvocation.MyCommand.Path
# The release this copy belongs to, and its key, filled in by packaging/usb/build.py. The tool fetches that
# release's files, never "latest", so the stick holds the version the tool came with.
$ReleaseTag = '@RELEASE_TAG@'
$ReleaseKey = @'
@RELEASE_KEY@
'@
$Release = if ($env:PRINTFARM_STICK_RELEASE) { $env:PRINTFARM_STICK_RELEASE } else { "https://github.com/graabror/printfarm/releases/download/$ReleaseTag" }
$Tty = [Environment]::UserInteractive -and -not [Console]::IsInputRedirected
function FreeMb([string]$Path) { return [int]((New-Object IO.DriveInfo ([IO.Path]::GetPathRoot((Resolve-Path -LiteralPath $Path).Path))).AvailableFreeSpace / 1MB) }

Step 'Make an installer USB stick'
Note 'This fetches from the internet, on this computer and only now: printfarm''s files from its release page on'
Note 'GitHub, Docker''s packages, and the add-ons you choose. The printfarm machine (the computer that will run'
Note 'printfarm) needs no internet afterwards.'

# --- where to write: a USB stick, or a folder (never a disk that is not removable) ------------------------------
$SystemDrive = ($env:SystemDrive + '\').ToUpper()
if ($null -ne $env:PRINTFARM_STICK_VOLUMES) {
  $Found = @($env:PRINTFARM_STICK_VOLUMES -split "`n" | Where-Object { $_ } | ForEach-Object { New-Object PSObject -Property @{ Path = $_; Label = (Split-Path -Leaf $_); Gb = 0; Fs = $null } })
} else {
  # Removable volumes with a drive letter, never the system's own drive (round 4, L2)
  $Found = @(Get-Volume -ErrorAction SilentlyContinue | Where-Object { $_.DriveType -eq 'Removable' -and $_.DriveLetter } |
    ForEach-Object { New-Object PSObject -Property @{ Path = "$($_.DriveLetter):\"; Label = $_.FileSystemLabel; Gb = [Math]::Round($_.Size / 1GB, 1); Fs = $_.FileSystem } } |
    Where-Object { $_.Path.ToUpper() -ne $SystemDrive })
}
function Writable([string]$Path) {
  try { $t = Join-Path $Path ('.printfarm-write-test-' + [Guid]::NewGuid().ToString('N')); [IO.File]::WriteAllText($t, 'x'); Remove-Item -LiteralPath $t -Force; return $true }
  catch { return $false }
}
$Vols = @()
foreach ($v in $Found) {
  if (Writable $v.Path) { $Vols += $v }
  else { Note "Found $($v.Label) at $($v.Path), but it is read-only or locked and cannot be used." }  # round 4, N4
}
if (-not $Dest) {
  if ($Vols.Count -eq 0) {
    $Dest = $ToolDir
    Note "No USB stick found. The files go to this folder: $Dest"
    Note 'Copy everything in it to a USB stick afterwards.'
  } elseif ($Tty) {
    Step 'Which USB stick?'
    for ($i = 0; $i -lt $Vols.Count; $i++) { Note "$($i + 1)) $($Vols[$i].Label), $($Vols[$i].Gb) GB, $(FreeMb $Vols[$i].Path) MB free: $($Vols[$i].Path)" }
    Note "0) None: write to this folder ($ToolDir) and copy it myself"
    # No default when there is more than one
    if ($Vols.Count -eq 1) { $n = Ask 1 1 0 } else { $n = Ask $Vols.Count -1 0 }
    $Dest = if ($n -eq 0) { $ToolDir } else { $Vols[$n - 1].Path }
  } elseif ($Vols.Count -eq 1) {
    $Dest = $Vols[0].Path
  } else {
    Fail 'More than one USB stick is in, and nobody is at the keyboard. Set -Dest to the one to use.'
  }
}
if (-not (Test-Path -LiteralPath $Dest -PathType Container)) { Fail "Cannot write to $Dest." }
$Here = (Resolve-Path -LiteralPath $Dest).Path
$Out = Join-Path $Here 'docker'
$Tp = Join-Path $Here 'third-party'
$Sl = Join-Path $Here 'slicer'
Note "Writing to: $Here ($(FreeMb $Here) MB free). Nothing there is deleted, and nothing is formatted."
# The stick's file system (1.0.14): FAT32 and exFAT are what the guides ask for. Another format is said, not refused,
# and nothing is ever formatted here.
$Chosen = $Vols | Where-Object { $_.Path -eq $Dest } | Select-Object -First 1
if ($Chosen -and $Chosen.Fs -and @('FAT32', 'exFAT', 'FAT') -notcontains "$($Chosen.Fs)") {
  Note "This stick is formatted $($Chosen.Fs). The printfarm machine may not open it."
  Note 'If it cannot, use a stick formatted FAT32 or exFAT, as most new sticks are.'
}

# --- printfarm in Docker is the only way on the stick (operator 2026-12-11) ------------------------------------
# The .deb has its own installer, printfarm-deb-installer.sh, which needs no stick tool.
if ($Way -and $Way -ne 'docker') { Fail "-Way $Way is gone: the stick is for printfarm in Docker. For the .deb, use printfarm-deb-installer.sh alone." }
$Way = 'docker'
# One question for all three add-ons, when none of them is answered already (operator 2026-12-16).
if (-not $Slicer -and -not $Orca -and -not $Camera -and $Tty) {
  Step 'Add-ons'
  Note 'printfarm works without add-ons, and each can be added later. Recommended:'
  Note '  Automatic slicing: yes. printfarm makes the print file itself from a 3D model.'
  Note '  The full OrcaSlicer in the browser: no. For those who want to fix a model by hand.'
  Note '  The camera: yes. Pictures from X1, H2 and P2S printers (P1 and A1 do not need it).'
  Note '1) Use the recommended choices'
  Note '2) Let me choose'
  if ((Ask 2 1) -eq 1) { $Slicer = 'yes'; $Orca = 'no'; $Camera = 'yes' }
}
if (-not $Slicer -and $Tty) {
  Step 'Add-on 1 of 3: automatic slicing'
  Note 'printfarm makes the print file itself from a 3D model (STL, or 3MF without print settings).'
  Note 'About 400 MB on the stick for each processor. It can be added later, from another stick or from the internet.'
  Note 'Bring automatic slicing? (Recommended: yes)'
  $Slicer = AskYesNo 'y'
}
if (-not $Orca -and $Tty) {
  Step 'Add-on 2 of 3: the full OrcaSlicer in the browser'
  Note 'OrcaSlicer itself, in the web browser, behind printfarm''s login. It is not part of printfarm.'
  Note 'About 1.3 GB on the stick for each processor.'
  Note 'Bring the full OrcaSlicer?'
  $Orca = AskYesNo 'n'
}
if (-not $Camera -and $Tty) {
  Step 'Add-on 3 of 3: the camera'
  Note 'Needed for the camera pictures from X1, H2 and P2S printers, not for P1 and A1. It is a program that is'
  Note 'not part of printfarm. About 60 MB on the stick for each processor.'
  Note 'It can be added later, from another stick or from the internet.'
  Note 'Bring the camera? (Recommended: yes)'
  $Camera = AskYesNo 'y'
}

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
  if (-not $Name -or $Name -match '[/\\]|^\.|\.\.') { Fail "The release's SHA256SUMS names a file oddly: $Name" }
  $want = Listed $Name
  if (-not $want) { Fail "The release's SHA256SUMS does not list $Name." }
  $f = Join-Path $Here $Name
  if ((Test-Path -LiteralPath $f) -and (Sha $f) -eq $want) { Note "already here and checked: $Name"; return }
  Note "fetching $Name"
  if (-not (Fetch "$Release/$Name" "$f.part")) { Fail "Could not fetch $Name from $Release.", 'Is this computer online? Run this again: what is fetched is kept.' }
  if ((Sha "$f.part") -ne $want) { Remove-Item -LiteralPath "$f.part" -Force; Fail "$Name does not match the release's SHA256SUMS. Run this again." }
  Move-Item -LiteralPath "$f.part" -Destination $f -Force
}
if ($ReleaseTag -and $ReleaseTag -notmatch '@') {  # not a development build or a copy from the repository
  Step "Fetching printfarm $ReleaseTag from its release page"
  $tmpSums = Join-Path ([IO.Path]::GetTempPath()) ('printfarm-sums.' + [Guid]::NewGuid().ToString('N'))
  if (-not (Fetch "$Release/SHA256SUMS" $tmpSums)) { Fail "Could not fetch SHA256SUMS from $Release.", 'Is this computer online?' }
  # A release without a signature answers 404; any other failure is said as such, not as "no signature" (N1).
  $hasSig = $false
  try {
    $res = $client.GetAsync("$Release/SHA256SUMS.sig").GetAwaiter().GetResult()
    if ($res.IsSuccessStatusCode) { [IO.File]::WriteAllBytes("$tmpSums.sig", $res.Content.ReadAsByteArrayAsync().GetAwaiter().GetResult()); $hasSig = $true }
    elseif ([int]$res.StatusCode -ne 404) { Fail "Could not fetch SHA256SUMS.sig from $Release ($([int]$res.StatusCode)).", 'Is this computer online? Run this again.' }
    $res.Dispose()
  } catch { Fail "Could not fetch SHA256SUMS.sig from $Release.", 'Is this computer online? Run this again.' }
  # The release key's signature over the list, where this computer can check it (OpenSSL 3).
  $ossl = Get-Command openssl -ErrorAction SilentlyContinue
  $osslMajor = 0
  if ($ossl) { $v = (& openssl version 2>$null); if ($v -match '^OpenSSL (\d+)\.') { $osslMajor = [int]$Matches[1] } }
  if (-not $hasSig) {
    Note 'The release has no SHA256SUMS.sig: the files are checked against SHA256SUMS only.'
  } elseif ($osslMajor -ge 3) {
    WriteText "$tmpSums.pem" ($ReleaseKey.Trim() + "`n")
    & openssl pkeyutl -verify -pubin -inkey "$tmpSums.pem" -rawin -in $tmpSums -sigfile "$tmpSums.sig" *> $null
    if ($LASTEXITCODE -ne 0) { Fail 'The signature on the release''s SHA256SUMS does not match printfarm''s release key. Nothing was written.' }
    Note 'SHA256SUMS: the release key''s signature matches.'
  } else {
    Note 'This computer has no OpenSSL 3, so the signature on SHA256SUMS is not checked here. Every file is still'
    Note 'checked against SHA256SUMS (from GitHub over HTTPS), and the installer checks it again on the printfarm machine.'
  }
  Copy-Item -LiteralPath $tmpSums -Destination $Sums -Force
  # A signature from an earlier release must not stay beside the new list: the installer would stop on it (L6).
  if ($hasSig) { Copy-Item -LiteralPath "$tmpSums.sig" -Destination (Join-Path $Here 'SHA256SUMS.sig') -Force }
  elseif (Test-Path -LiteralPath (Join-Path $Here 'SHA256SUMS.sig')) {
    Remove-Item -LiteralPath (Join-Path $Here 'SHA256SUMS.sig') -Force
    Note 'Removed SHA256SUMS.sig from an earlier release: it does not belong to the new SHA256SUMS.'
  }
  Remove-Item -Path "$tmpSums*" -Force -ErrorAction SilentlyContinue
  ReleaseFile 'printfarm-install-linux.sh'
  if ($Way -eq 'docker') {
    $tgz = ''
    foreach ($l in [IO.File]::ReadAllLines($Sums)) { if ($l -match '\s\*?(printfarm-docker-[A-Za-z0-9.+_-]*\.tar\.gz)$') { $tgz = $Matches[1]; break } }
    if (-not $tgz) { Fail 'The release''s SHA256SUMS lists no printfarm-docker-<version>.tar.gz.' }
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
      ReleaseFile $tgz
      Note "unpacking $tgz"
      & tar -xzf (Join-Path $Here $tgz) -C $Here
      if ($LASTEXITCODE -ne 0) { Fail "Could not unpack $tgz." }
    }
    # The archive is not used on the machine: it goes once the folder is unpacked (round 4, N2).
    Remove-Item -LiteralPath (Join-Path $Here $tgz) -Force -ErrorAction SilentlyContinue
    $ThisBundle = $unpacked
  }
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
  Fail "The folder printfarm-docker-<version> is not in $Here.",
    'Use printfarm-stick from a release, which fetches it, or unpack printfarm-docker-<version>.tar.gz there.'
}
Note "Found printfarm-install-linux.sh and $($Bundle.Name)."

# --- what the printfarm machine is ------------------------------------------------------------------------
# E2 (operator 2026-12-10): nobody is asked which system or processor the printfarm machine has; few know.
# The stick takes everything. -System and -Arch make a smaller stick for one machine.
if (-not $System) { $System = 'all' }
# Raspberry Pi OS uses Docker's packages for Debian, and can be built on Debian 12 or 13.
switch ($System) {
  'ubuntu-24.04' { $Sets = @('ubuntu-noble') }
  'ubuntu-26.04' { $Sets = @('ubuntu-resolute') }
  'debian-12' { $Sets = @('debian-bookworm') }
  'debian-13' { $Sets = @('debian-trixie') }
  'pios' { $Sets = @('debian-bookworm', 'debian-trixie') }
  'all' { $Sets = @('ubuntu-noble', 'ubuntu-resolute', 'debian-bookworm', 'debian-trixie') }
  default { Fail "-System must be ubuntu-24.04, ubuntu-26.04, debian-12, debian-13, pios or all (got: $System)." }
}
if ($System -eq 'pios') { $Arch = 'arm64' }
if (-not $Arch) { $Arch = 'both' }
switch ($Arch) {
  'amd64' { $Archs = @('amd64') }
  'arm64' { $Archs = @('arm64') }
  'both' { $Archs = @('amd64', 'arm64') }
  default { Fail "-Arch must be amd64, arm64 or both (got: $Arch)." }
}
foreach ($a in $Archs) {
  if (-not (Get-ChildItem -LiteralPath $Bundle.FullName -Filter "printfarm-*-$a.tar")) {
    Note "Note: $($Bundle.Name) has no printfarm image for $a, so the stick will not work with Docker"
    Note "on such a machine. Download the folder with the image for $a to fix that."
  }
}

if ($System -eq 'all' -and $Arch -eq 'both') {
  Step 'Fetching for: Ubuntu 24.04 and 26.04, Debian 12 and 13, Raspberry Pi OS; PC and ARM.'
  Note 'A smaller stick for one machine: see -Help.'
}

# The full OrcaSlicer for the browser is an expert's choice (E2): only with -Orca yes.
if (-not $Orca) { $Orca = 'no' }
if (@('no', 'yes') -notcontains $Orca) { Fail "-Orca must be no or yes (got: $Orca)." }

$SlicerTxt = Join-Path $Bundle.FullName 'slicer.txt'
if (Test-Path -LiteralPath $SlicerTxt) {
  # slicer.txt says which slicer to fetch: it must be the one the folder's SHA256SUMS lists (Kvalitet round 3).
  $line = [IO.File]::ReadAllLines((Join-Path $Bundle.FullName 'SHA256SUMS')) | Where-Object { $_ -match '\s\*?slicer\.txt$' } | Select-Object -First 1
  if ($line -and (Sha $SlicerTxt) -ne ($line -split '\s+')[0]) { Fail "slicer.txt in $($Bundle.Name) does not match the folder's SHA256SUMS. Unpack the Docker folder again." }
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
  if ($line -and (Sha $FfTxt) -ne ($line -split '\s+')[0]) { Fail "ffmpeg.txt in $($Bundle.Name) does not match the folder's SHA256SUMS. Unpack the Docker folder again." }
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
    if (-not (Fetch "$Source/$dist/dists/$code/InRelease" $rel)) {
      Fail 'Could not reach download.docker.com. Is this machine connected to the internet?'
    }
    foreach ($a in $Archs) {
      $list = Join-Path $Work "$s.$a.Packages"
      if (-not (Fetch "$Source/$dist/dists/$code/stable/binary-$a/Packages" $list)) {
        Fail "Could not fetch Docker's package list for $dist $code ($a)."
      }
      $want = ListedSum $rel "stable/binary-$a/Packages"
      if (-not $want -or (Sha $list) -ne $want) {
        Fail "Docker's package list for $dist $code ($a) does not match its checksum. Try again."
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
    if (-not (Test-Path -LiteralPath $rel) -and -not (Fetch "$SysSource/dists/$code/InRelease" $rel)) {
      Fail "Could not reach $SysSource for Debian's package list."
    }
    foreach ($a in $Archs) {
      $gz = Join-Path $Work "sys.$s.$a.Packages.gz"
      if (-not (Fetch "$SysSource/dists/$code/main/binary-$a/Packages.gz" $gz)) { Fail "Could not fetch Debian's package list for $code ($a)." }
      $want = ListedSum $rel "main/binary-$a/Packages.gz"
      if (-not $want -or (Sha $gz) -ne $want) { Fail "Debian's package list for $code ($a) does not match its checksum. Try again." }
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
    try { $first = RegSend "$rbase/manifests/$Tag" $true } catch { Fail "Could not reach $($Reg -replace '^https://', '')." }
    if ([int]$first.StatusCode -eq 401) {
      $challenge = ($first.Headers.WwwAuthenticate | ForEach-Object { $_.ToString() }) -join ', '
      if ($challenge -notmatch 'realm="([^"]*)"') { Fail 'The registry asked for a login this tool does not know.' }
      $realm = $Matches[1]
      $service = ''
      if ($challenge -match 'service="([^"]*)"') { $service = $Matches[1] }
      $answer = RegSend "${realm}?service=${service}&scope=repository:${Repo}:pull" $false
      if (-not $answer.IsSuccessStatusCode) { Fail "Could not get a token from $realm." }
      $script:Token = ($answer.Content.ReadAsStringAsync().GetAwaiter().GetResult() | ConvertFrom-Json).token
      if (-not $script:Token) { Fail "The answer from $realm had no token." }
    }
    $first.Dispose()
    $topPath = Join-Path $Work "$Key.top"
    if (-not (RegSave "$rbase/manifests/$Tag" $topPath $true)) { Fail "Could not read $Name." }
    $top = [IO.File]::ReadAllText($topPath) | ConvertFrom-Json
    $todo = @()
    foreach ($a in $Archs) {
      $entry = @($top.manifests | Where-Object { $_.platform.os -eq 'linux' -and $_.platform.architecture -eq $a })[0]
      if (-not $entry) { Fail "$Name has no image for $a." }
      $mPath = Join-Path $Work "$Key.$a.manifest"
      if (-not (RegSave "$rbase/manifests/$($entry.digest)" $mPath $true)) { Fail "Could not read the image for $a." }
      if (('sha256:' + (Sha $mPath)) -ne $entry.digest) { Fail "The description of the image for $a does not match its checksum." }
      $m = [IO.File]::ReadAllText($mPath) | ConvertFrom-Json
      $layers = @($m.layers)
      if (-not $m.config.digest -or $layers.Count -eq 0) { Fail "Could not read the parts of the image for $a." }
      $mb = [Math]::Floor((([long]$m.config.size) + ($layers | Measure-Object -Property size -Sum).Sum) / 1MB)
      $tar = "$Base-$a.tar"
      $txt = "$Base-$a.txt"
      if ((Test-Path -LiteralPath $tar) -and (Test-Path -LiteralPath $txt) -and ([IO.File]::ReadAllLines($txt) -contains "Manifest: $($entry.digest)")) {
        Note "${a}: already here, and still the newest ($mb MB)"
      } else {
        Note "${a}: $($layers.Count) layers, $mb MB"
        $todo += New-Object PSObject -Property @{ Arch = $a; Digest = $entry.digest; Path = $mPath; Manifest = $m; Layers = $layers;
                                                  Mb = $mb; RBase = $rbase; Token = $script:Token; Name = $Name; Tag = $Tag; Base = $Base }
      }
    }
    return ,$todo
  }

  $OrcaTodo = @()
  $orcaMb = 0
  if ($Orca -eq 'yes') {
    Step "Reading what the full OrcaSlicer is made of, from $($Registry -replace '^https://', '')"
    $OrcaTodo = ImgPlan 'orca' $Registry $OrcaRepo $OrcaTag $OrcaImage (Join-Path $Tp 'orcaslicer')
    $orcaMb = ($OrcaTodo | Measure-Object -Property Mb -Sum).Sum
    if (-not $orcaMb) { $orcaMb = 0 }
  }
  $SlicerTodo = @()
  $AppTodo = @()
  $slicerMb = 0
  if ($Slicer -eq 'yes') {
    Step "Reading what the slicer is made of, from $($SRegistry -replace '^https://', '')"
    $sref = $SlicerImage -replace '^ghcr\.io/', ''
    $SlicerTodo = ImgPlan 'slicer' $SRegistry ($sref -replace ':[^:]*$', '') $SlicerVersion $SlicerImage (Join-Path $Sl "printfarm-slicer-$SlicerVersion")
    $slicerMb = ($SlicerTodo | Measure-Object -Property Mb -Sum).Sum
    if (-not $slicerMb) { $slicerMb = 0 }
    foreach ($a in $Archs) {
      # Only the image this version of printfarm names by its ID (slicer.txt, in the folder's SHA256SUMS).
      $found = ([IO.File]::ReadAllText((Join-Path $Work "slicer.$a.manifest")) | ConvertFrom-Json).config.digest
      if ($SlicerPins[$a]) {
        if ($found -ne $SlicerPins[$a]) { Fail "The slicer image for $a on ghcr.io is not the one this printfarm names.", "Expected the image $($SlicerPins[$a]), found $found. Nothing was fetched." }
      } else { Note "slicer.txt locks no image for $a (a development build): the image is taken as ghcr.io gives it." }
      $ai = $AppImages[$a]
      if (-not $ai) { Fail "slicer.txt in $($Bundle.Name) has no OrcaSlicer for $a." }
      $f = Join-Path $Tp $ai.Name
      if ((Test-Path -LiteralPath $f) -and (Get-Item -LiteralPath $f).Length -eq $ai.Size -and (Sha $f) -eq $ai.Sum) {
        Note "OrcaSlicer $OrcaVersion for ${a}: already here"
      } else {
        Note "OrcaSlicer $OrcaVersion for ${a}: $([Math]::Floor($ai.Size / 1MB)) MB"
        $AppTodo += $a
        $slicerMb += [Math]::Floor($ai.Size / 1MB)
      }
    }
  }

  # The camera add-on
  $CamTodo = @()
  $camMb = 0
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
        $camMb += [Math]::Ceiling($c.Size / 1MB)
      }
    }
  }

  $totalMb = [int](($Plan | Measure-Object -Property Size -Sum).Sum / 1MB)
  $freeMb = [int]((New-Object IO.DriveInfo ([IO.Path]::GetPathRoot($Here))).AvailableFreeSpace / 1MB)
  Step 'What will be fetched'
  Note "$($Plan.Count) files, $totalMb MB in all, to the folder docker in $Here."
  if ($OrcaTodo.Count -gt 0) { Note "The full OrcaSlicer, $orcaMb MB, to the folder third-party. It needs twice that while it is put together." }
  if ($slicerMb -gt 0) { Note "Automatic slicing, $slicerMb MB, to the folders slicer and third-party." }
  if ($camMb -gt 0) { Note "The camera add-on, $camMb MB, to the folder third-party." }
  Note "Free space there: $freeMb MB."
  if ($freeMb -le $totalMb + $orcaMb * 2 + $slicerMb * 2 + $camMb + 10) { Fail 'There is too little free space in this folder.', 'A smaller stick for one machine needs about 750 MB: see -Help.' }
  Note 'printfarm''s own files are fetched and checked already. Now the rest is fetched; the printfarm machine needs no internet.' 
  if (-not $Yes -and -not $env:PRINTFARM_STICK_YES) {
    if (-not $Tty) { Fail 'Nobody is at the keyboard, and -Yes is not given.' }
    [void](Read-Host '    Press Enter to fetch, or Ctrl+C to stop')
  }

  # --- fetch and check ------------------------------------------------------------------------------------
  Step "Fetching Docker's packages"
  [void][IO.Directory]::CreateDirectory($Out)
  # Docker's key is the same file for Ubuntu and Debian. It is taken from the first system chosen.
  if (-not (Fetch "$Source/$(($Sets[0] -split '-', 2)[0])/gpg" (Join-Path $Out 'docker.asc'))) { Fail "Could not fetch Docker's key." }
  $i = 0
  foreach ($f in $Plan) {
    $i++
    $dir = Join-Path (Join-Path $Out $f.Set) $f.Arch
    $from = "$Source/$(($f.Set -split '-', 2)[0])"
    if ($f.Kind -eq 'system') { $dir = Join-Path $dir 'system'; $from = $SysSource }
    [void][IO.Directory]::CreateDirectory($dir)
    $file = Join-Path $dir $f.Name
    if ((Test-Path -LiteralPath $file) -and (Sha $file) -eq $f.Sum) { Note "$i/$($Plan.Count)  already here: $($f.Name)"; continue }
    if ($f.Size -ge 1MB) { Note "$i/$($Plan.Count)  $($f.Name) ($([Math]::Floor($f.Size / 1MB)) MB)" }
    else { Note "$i/$($Plan.Count)  $($f.Name) ($([Math]::Floor($f.Size / 1KB)) KB)" }
    if (-not (Fetch "$from/$($f.Path)" "$file.part")) { Fail "Could not fetch $($f.Name). Run this again: what is fetched is kept." }
    if ((Sha "$file.part") -ne $f.Sum) { Fail "$($f.Name) does not match its checksum. Run this again." }
    Move-Item -LiteralPath "$file.part" -Destination $file -Force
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
  [IO.File]::WriteAllText((Join-Path $Out 'SOURCE.txt'), (($lines -join "`n") + "`n"), (New-Object System.Text.UTF8Encoding $false))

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
      if ($b.digest -notmatch '^sha256:[0-9a-f]{64}$') { Fail "Unexpected digest $($b.digest)." }
      $file = Join-Path $blobs $b.digest.Substring(7)
      if ((Test-Path -LiteralPath $file) -and ('sha256:' + (Sha $file)) -eq $b.digest) {
        Note "$i/$($o.Layers.Count)  already here"
      } else {
        Note "$i/$($o.Layers.Count)  $([Math]::Floor([long]$b.size / 1MB)) MB"
        if (-not (RegSave "$($o.RBase)/blobs/$($b.digest)" "$file.part" $false)) { Fail "Could not fetch a part of $($o.Name). Run this again: what is fetched is kept." }
        if (('sha256:' + (Sha "$file.part")) -ne $b.digest) { Fail "A part of $($o.Name) does not match its checksum. Run this again." }
        Move-Item -LiteralPath "$file.part" -Destination $file -Force
      }
      $i++
    }
    $built = ([IO.File]::ReadAllText((Join-Path $blobs $config.Substring(7))) | ConvertFrom-Json).architecture
    if ($built -ne $a) { Fail "The image is not built for $a." }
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
    if ($LASTEXITCODE -ne 0) { Fail "Could not write the file for $($o.Name)." }
    Move-Item -LiteralPath "$tar.part" -Destination $tar -Force
    Remove-Item -LiteralPath $parts -Recurse -Force
    return $tar
  }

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
    if (-not (Fetch "$OrcaRelease$($ai.Name)" "$f.part")) { Fail "Could not fetch $($ai.Name). Run this again." }
    if ((Get-Item -LiteralPath "$f.part").Length -ne $ai.Size -or (Sha "$f.part") -ne $ai.Sum) {
      Remove-Item -LiteralPath "$f.part" -Force
      Fail "$($ai.Name) does not match the checksum in slicer.txt. Run this again."
    }
    Move-Item -LiteralPath "$f.part" -Destination $f -Force
    WriteText (Join-Path $Tp "OrcaSlicer-$a.txt") ((@(
      "OrcaSlicer $OrcaVersion, the official AppImage, fetched by printfarm-stick from $OrcaRelease",
      "SHA256: $($ai.Sum)  $($ai.Name)",
      'OrcaSlicer is AGPL-3.0. The installer puts it in the slicer''s data folder, which unpacks it unchanged.',
      'It is OrcaSlicer''s own file, fetched by you from its source. printfarm does not distribute it.') -join "`n") + "`n")
  }

  # --- the camera add-on ------------------------------------------------------------------------------------------
  foreach ($a in $CamTodo) {
    $c = $FfFiles[$a]
    Step "Fetching ffmpeg $($Ff.VERSION) for $a ($([Math]::Floor($c.Size / 1MB)) MB)"
    $dir = Join-Path (Join-Path $Tp 'ffmpeg') $a
    [void][IO.Directory]::CreateDirectory($dir)
    # An older build from an earlier run of this tool: only its own files, by their name.
    Get-ChildItem -LiteralPath $dir -File | Where-Object { $_.Name -like 'ffmpeg-*.tar.xz' -or $_.Name -like 'ffmpeg-*.tar.xz.part' } |
      ForEach-Object { Remove-Item -LiteralPath $_.FullName -Force }
    $f = Join-Path $dir $c.Name
    if (-not (Fetch "$($Ff.RELEASE)$($c.Name)" "$f.part")) { Fail "Could not fetch $($c.Name). Run this again, or without it: -Camera no." }
    if ((Sha "$f.part") -ne $c.Sum) { Remove-Item -LiteralPath "$f.part" -Force; Fail "$($c.Name) does not match the checksum in ffmpeg.txt. Run this again." }
    Move-Item -LiteralPath "$f.part" -Destination $f -Force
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

  Step 'Checking what was written'
  # Every file read back from where it was written, against its checksum: a stick that loses data is found here.
  $want = Listed 'printfarm-install-linux.sh'
  if ($want -and (Sha (Join-Path $Here 'printfarm-install-linux.sh')) -ne $want) { Fail 'printfarm-install-linux.sh does not match SHA256SUMS when read back. Use another USB stick.' }
  foreach ($l in [IO.File]::ReadAllLines((Join-Path $Bundle.FullName 'SHA256SUMS'))) {
    $parts = $l -split '\s+', 2
    if ($parts.Count -ne 2) { continue }
    if ((Sha (Join-Path $Bundle.FullName ($parts[1] -replace '^\*', ''))) -ne $parts[0]) { Fail "$($Bundle.Name) does not match its SHA256SUMS when read back. Use another USB stick." }
  }
  foreach ($t in @(Get-ChildItem -Path (Join-Path $Sl 'printfarm-slicer-*.tar'), (Join-Path $Tp 'orcaslicer-*.tar') -ErrorAction SilentlyContinue)) {
    $txt = [IO.Path]::ChangeExtension($t.FullName, '.txt')
    $line = [IO.File]::ReadAllLines($txt) | Where-Object { $_ -like 'SHA256: *' } | Select-Object -First 1
    if ((Sha $t.FullName) -ne ($line -split ' ')[1]) { Fail "$($t.Name) does not match its checksum when read back." }
  }
  if ($Camera -eq 'yes') {
    foreach ($a in $Archs) {
      $c = $FfFiles[$a]
      if ((Sha (Join-Path (Join-Path (Join-Path $Tp 'ffmpeg') $a) $c.Name)) -ne $c.Sum) { Fail "$($c.Name) does not match its checksum when read back. Use another USB stick." }
    }
  }
  Note 'Read back and checked.'
  Step 'Done'
  $stickBytes = (Get-Item -LiteralPath (Join-Path $Here 'printfarm-install-linux.sh')).Length
  foreach ($d in @($Bundle.FullName, $Out, $Tp, $Sl)) {
    if (Test-Path -LiteralPath $d) { $stickBytes += (Get-ChildItem -LiteralPath $d -Recurse -File | Measure-Object -Property Length -Sum).Sum }
  }
  Note "The USB stick needs $([Math]::Floor($stickBytes / 1MB) + 1) MB."
  if ($Here -eq $ToolDir) {
    Note 'Copy everything in this folder to the top of a USB stick:'
    $what = "printfarm-install-linux.sh, $($Bundle.Name), docker"
    if (Test-Path -LiteralPath $Sl) { $what += ', slicer' }
    if (Test-Path -LiteralPath $Tp) { $what += ', third-party' }
    Note "    $what"
  } else {
    Note "Everything is on $Here. Eject the USB stick before you remove it (Safely Remove Hardware)."
  }
  Note 'On the printfarm machine, open Terminal and paste:'
  Note '    sudo sh /media/*/*/printfarm-install-linux.sh'
  Note 'It shows what it found on the machine and asks before it installs anything.'
  Note "The installer checks Docker's signature, and that the machine has what Docker needs, before it installs."
} finally {
  $client.Dispose()
  if (Test-Path -LiteralPath $Work) { Remove-Item -LiteralPath $Work -Recurse -Force }
}
