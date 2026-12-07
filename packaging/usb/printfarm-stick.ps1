# printfarm-stick: makes a USB stick for a printfarm machine that has no network (scenario B in
# docs/design/installer-docker.md, step I3b). Run it on a Windows PC that is online, in the folder that
# holds printfarm-installer.sh and the folder printfarm-docker-<version>:
#
#   powershell -ExecutionPolicy Bypass -File printfarm-stick.ps1
#
# It asks what the printfarm machine is, fetches Docker's own packages for it from download.docker.com,
# checks each against the checksum in Docker's package list, and puts them in the folder docker next to
# the installer. Copy everything in the folder to the USB stick afterwards. The installer checks Docker's
# signature on the list before it installs anything.
#
# It can also fetch the full OrcaSlicer for the browser (the image lscr.io/linuxserver/orcaslicer) straight
# from its registry, without Docker, into the folder third-party (step I3c). That part needs tar, which
# comes with Windows 10 and later.
#
# Written for the PowerShell that comes with Windows (5.1) and for PowerShell 7.
# Without a keyboard: -System (ubuntu-24.04, ubuntu-26.04, debian-12, debian-13, pios or all),
# -Arch (amd64, arm64 or both), -Orca (no or yes, default no) and -Yes.
# Keep it in step with printfarm-stick.sh.
param(
  [string]$System = $env:PRINTFARM_STICK_SYSTEM,
  [string]$Arch = $env:PRINTFARM_STICK_ARCH,
  [string]$Orca = $env:PRINTFARM_STICK_ORCA,
  [switch]$Yes
)
$ErrorActionPreference = 'Stop'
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
function Ask([int]$Highest, [int]$Default) {
  while ($true) {
    $a = Read-Host "    Type the number and press Enter (Enter alone gives $Default)"
    if (-not $a) { return $Default }
    $n = 0
    if ([int]::TryParse($a, [ref]$n) -and $n -ge 1 -and $n -le $Highest) { return $n }
    Note "Type a number from 1 to $Highest."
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

$Here = Split-Path -Parent $MyInvocation.MyCommand.Path
$Out = Join-Path $Here 'docker'
$Tp = Join-Path $Here 'third-party'
$Tty = [Environment]::UserInteractive -and -not [Console]::IsInputRedirected

Step 'printfarm-stick: a USB stick for a printfarm machine without a network'
Note "Folder: $Here"
if (-not (Test-Path -LiteralPath (Join-Path $Here 'printfarm-installer.sh'))) {
  Fail 'printfarm-installer.sh is not in this folder.', 'Download it, put this file in the same folder, and run it again.'
}
$Bundle = Get-ChildItem -LiteralPath $Here -Directory -Filter 'printfarm-docker-*' |
  Where-Object { Test-Path -LiteralPath (Join-Path $_.FullName 'SHA256SUMS') } | Select-Object -Last 1
if (-not $Bundle) {
  Fail 'The folder printfarm-docker-<version> is not in this folder.',
    'Docker is only needed for printfarm in Docker. Download that folder too, put it here, and run this again.',
    'For the simple installation, copy printfarm-installer.sh to the USB stick as it is: it needs nothing more.'
}
Note "Found printfarm-installer.sh and $($Bundle.Name)."

# --- what the printfarm machine is ------------------------------------------------------------------------
if (-not $System) {
  if (-not $Tty) { Fail 'Nobody is at the keyboard, and -System is not given.' }
  Step 'Which system does the printfarm machine have?'
  Note '1) Ubuntu 24.04'
  Note '2) Ubuntu 26.04'
  Note '3) Debian 12'
  Note '4) Debian 13'
  Note '5) Raspberry Pi OS (64-bit)'
  Note '6) I do not know: take everything'
  $System = @('ubuntu-24.04', 'ubuntu-26.04', 'debian-12', 'debian-13', 'pios', 'all')[(Ask 6 6) - 1]
}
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
if (-not $Arch) {
  if (-not $Tty) { Fail 'Nobody is at the keyboard, and -Arch is not given.' }
  Step 'Which processor does the printfarm machine have?'
  Note '1) An ordinary PC (Intel or AMD)'
  Note '2) A Raspberry Pi or another ARM machine'
  Note '3) I do not know: take both'
  $Arch = @('amd64', 'arm64', 'both')[(Ask 3 3) - 1]
}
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

if (-not $Orca -and $Tty) {
  Step 'Bring the full OrcaSlicer for the browser?'
  Note 'It is a separate program from LinuxServer.io, about 1.3 GB for each processor, fetched from lscr.io.'
  Note 'The installer asks about it in the Docker way, and runs it behind printfarm''s login.'
  Note '1) No'
  Note '2) Yes'
  $Orca = @('no', 'yes')[(Ask 2 1) - 1]
}
if (-not $Orca) { $Orca = 'no' }
if (@('no', 'yes') -notcontains $Orca) { Fail "-Orca must be no or yes (got: $Orca)." }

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

  # The full OrcaSlicer: read from the registry what the image for each processor is made of (I3a).
  $OrcaTodo = @()
  $orcaMb = 0
  $RBase = "$Registry/v2/$OrcaRepo"
  if ($Orca -eq 'yes') {
    Step "Reading what the full OrcaSlicer is made of, from $($Registry -replace '^https://', '')"
    # The registry says where to ask for a token in the WWW-Authenticate header of a 401. No account is needed.
    $first = $null
    try { $first = RegSend "$RBase/manifests/$OrcaTag" $true } catch { Fail "Could not reach $($Registry -replace '^https://', '')." }
    if ([int]$first.StatusCode -eq 401) {
      $challenge = ($first.Headers.WwwAuthenticate | ForEach-Object { $_.ToString() }) -join ', '
      if ($challenge -notmatch 'realm="([^"]*)"') { Fail 'The registry asked for a login this tool does not know.' }
      $realm = $Matches[1]
      $service = ''
      if ($challenge -match 'service="([^"]*)"') { $service = $Matches[1] }
      $answer = RegSend "${realm}?service=${service}&scope=repository:${OrcaRepo}:pull" $false
      if (-not $answer.IsSuccessStatusCode) { Fail "Could not get a token from $realm." }
      $script:Token = ($answer.Content.ReadAsStringAsync().GetAwaiter().GetResult() | ConvertFrom-Json).token
      if (-not $script:Token) { Fail "The answer from $realm had no token." }
    }
    $first.Dispose()
    $topPath = Join-Path $Work 'orca.top'
    if (-not (RegSave "$RBase/manifests/$OrcaTag" $topPath $true)) { Fail "Could not read $OrcaImage." }
    $top = [IO.File]::ReadAllText($topPath) | ConvertFrom-Json
    foreach ($a in $Archs) {
      $entry = @($top.manifests | Where-Object { $_.platform.os -eq 'linux' -and $_.platform.architecture -eq $a })[0]
      if (-not $entry) { Fail "$OrcaImage has no image for $a." }
      $mPath = Join-Path $Work "orca.$a.manifest"
      if (-not (RegSave "$RBase/manifests/$($entry.digest)" $mPath $true)) { Fail "Could not read the image for $a." }
      if (('sha256:' + (Sha $mPath)) -ne $entry.digest) { Fail "The description of the image for $a does not match its checksum." }
      $m = [IO.File]::ReadAllText($mPath) | ConvertFrom-Json
      $layers = @($m.layers)
      if (-not $m.config.digest -or $layers.Count -eq 0) { Fail "Could not read the parts of the image for $a." }
      $mb = [Math]::Floor((([long]$m.config.size) + ($layers | Measure-Object -Property size -Sum).Sum) / 1MB)
      $tar = Join-Path $Tp "orcaslicer-$a.tar"
      $txt = Join-Path $Tp "orcaslicer-$a.txt"
      if ((Test-Path -LiteralPath $tar) -and (Test-Path -LiteralPath $txt) -and ([IO.File]::ReadAllLines($txt) -contains "Manifest: $($entry.digest)")) {
        Note "${a}: already here, and still the newest ($mb MB)"
      } else {
        Note "${a}: $($layers.Count) layers, $mb MB"
        $orcaMb += $mb
        $OrcaTodo += New-Object PSObject -Property @{ Arch = $a; Digest = $entry.digest; Path = $mPath; Manifest = $m; Layers = $layers }
      }
    }
  }

  $totalMb = [int](($Plan | Measure-Object -Property Size -Sum).Sum / 1MB)
  $freeMb = [int]((New-Object IO.DriveInfo ([IO.Path]::GetPathRoot($Here))).AvailableFreeSpace / 1MB)
  Step 'What will be fetched'
  Note "$($Plan.Count) files, $totalMb MB in all, to the folder docker in $Here."
  if ($OrcaTodo.Count -gt 0) { Note "The full OrcaSlicer, $orcaMb MB, to the folder third-party. It needs twice that while it is put together." }
  Note "Free space there: $freeMb MB."
  if ($freeMb -le $totalMb + $orcaMb * 2 + 10) { Fail 'There is too little free space in this folder.' }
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

  # --- the full OrcaSlicer -----------------------------------------------------------------------------------
  # Every part is checked against its digest and kept between runs, so a run that is cut off goes on where
  # it stopped. The file is an OCI image layout with a manifest.json beside it, as plain ustar: that is what
  # `docker load` takes both with and without the containerd image store (I3a).
  foreach ($o in $OrcaTodo) {
    $a = $o.Arch
    Step "Fetching the full OrcaSlicer for $a"
    $parts = Join-Path $Tp "orcaslicer-$a.parts"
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
        if (-not (RegSave "$RBase/blobs/$($b.digest)" "$file.part" $false)) { Fail 'Could not fetch a part of OrcaSlicer. Run this again: what is fetched is kept.' }
        if (('sha256:' + (Sha "$file.part")) -ne $b.digest) { Fail 'A part of OrcaSlicer does not match its checksum. Run this again.' }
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
    WriteText (Join-Path $parts 'index.json') ('{"schemaVersion":2,"mediaType":"application/vnd.oci.image.index.v1+json","manifests":[{"mediaType":"' + $mediaType + '","digest":"' + $o.Digest + '","size":' + (Get-Item -LiteralPath $o.Path).Length + ',"annotations":{"io.containerd.image.name":"' + $OrcaImage + '","org.opencontainers.image.ref.name":"' + $OrcaTag + '"},"platform":{"architecture":"' + $a + '","os":"linux"}}]}')
    $list = ($o.Layers | ForEach-Object { '"blobs/sha256/' + $_.digest.Substring(7) + '"' }) -join ','
    WriteText (Join-Path $parts 'manifest.json') ('[{"Config":"blobs/sha256/' + $config.Substring(7) + '","RepoTags":["' + $OrcaImage + '"],"Layers":[' + $list + ']}]')
    Note 'Putting the file together'
    $tar = Join-Path $Tp "orcaslicer-$a.tar"
    & tar --format=ustar -cf "$tar.part" -C $parts oci-layout index.json blobs manifest.json
    if ($LASTEXITCODE -ne 0) { Fail 'Could not write the file for OrcaSlicer.' }
    Move-Item -LiteralPath "$tar.part" -Destination $tar -Force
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
    Remove-Item -LiteralPath $parts -Recurse -Force
    Note "Done: third-party/orcaslicer-$a.tar ($([Math]::Floor((Get-Item -LiteralPath $tar).Length / 1MB)) MB)"
  }

  Step 'Done'
  Note 'Copy everything in this folder to the USB stick:'
  if (Test-Path -LiteralPath $Tp) { Note "    printfarm-installer.sh, $($Bundle.Name), docker and third-party" }
  else { Note "    printfarm-installer.sh, $($Bundle.Name) and docker" }
  Note 'On the printfarm machine, run printfarm-installer.sh as the guide says and choose "With Docker".'
  Note "The installer checks Docker's signature, and that the machine has what Docker needs, before it installs."
} finally {
  $client.Dispose()
  if (Test-Path -LiteralPath $Work) { Remove-Item -LiteralPath $Work -Recurse -Force }
}
