# Installs printfarm with Docker Compose in Windows, from the images on ghcr.io
# (docs/operations/install-docker.md). One line in PowerShell:
#
#   irm https://raw.githubusercontent.com/graabror/printfarm/main/packaging/docker/install-docker.ps1 | iex
#
# It needs Docker Desktop, running. It makes the folder "printfarm" in your user folder, puts compose.yaml and
# printfarm.env there, fetches the image and starts printfarm on port 8000. On a new install it asks who must log
# in, with the same choices and default as the Linux installer (only from outside the local network), and makes
# the first administrator. Without a keyboard it takes that default and says so. Run again, it fetches the newest
# image and starts it; compose.yaml, printfarm.env and the data are left as they are.
#
# Other choices, set before the line: $env:PRINTFARM_DIR (the folder), $env:PRINTFARM_HOST_PORT (the port on
# this machine), $env:PRINTFARM_TAG (a version instead of the newest), and for a new install without a keyboard
# $env:PRINTFARM_INSTALL_LOGIN (off, remote or all), $env:PRINTFARM_INSTALL_ADMIN and $env:PRINTFARM_ADMIN_PASSWORD.
#
# Added later: automatic slicing. On a line of its own first: $env:PRINTFARM_ADD = "slicing" (docs/operations/docker.md).
# The camera add-on (ffmpeg): $env:PRINTFARM_ADD = "camera"; the full OrcaSlicer in the browser: "orca". Those two go
# in compose.override.yaml (compose.addons.yaml), so compose.yaml stays as the line gives it.
#
# Without internet, from a USB stick made by printfarm-stick for a Mac or a Windows PC: $env:PRINTFARM_INSTALL_FROM
# set to the stick's folder (printfarm-install-windows.cmd on the stick does that). The image is loaded from the stick
# (docker load) instead of fetched, and automatic slicing, the camera add-on and the full OrcaSlicer are added from the
# stick when they are there. It installs the
# same way as the line, so a later run of the line updates it.
#
# Under Docker Desktop every device may look like part of the local network to printfarm, so the default here is
# Login required (operator 2026-12-18). The first administrator is made as on every new farm: by whoever opens
# printfarm first, in the setup.
# Keep it in step with install-docker.sh.
$ErrorActionPreference = 'Stop'

function Step($t) { Write-Host ""; Write-Host "==> $t" }
# Docker's own program, with what it writes to stderr thrown away. With 'Stop' above, Windows PowerShell 5.1 turns a
# native command's redirected stderr into an error that stops the script, so the redirect happens here only, under
# 'Continue' (Kvalitet L). Dk answers docker's output; Dk-Quiet nothing. $LASTEXITCODE is docker's either way.
function Dk {
  $eap = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
  try { & docker @args 2>$null } finally { $ErrorActionPreference = $eap }
}
function Dk-Quiet {
  $eap = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
  try { & docker @args *> $null } finally { $ErrorActionPreference = $eap }
}
# Is the local image the pinned slicer? The pin is the image's config ID. Docker's classic image store gives that as
# the image's ID; the containerd image store (Docker Desktop's default) gives the ID of the index or manifest instead,
# so there the config is read from what "docker save" writes (manifest.json), for this processor. cmd passes the bytes
# on unchanged, and nothing is written to disk. Only one config, the pinned one, passes.
function Test-Pinned($img, $pin, $arch) {
  if (-not $pin) { return $false }
  if ((Dk image inspect --format '{{.Id}}' $img) -eq $pin) { return $true }
  Dk-Quiet image inspect $img
  if ($LASTEXITCODE -ne 0) { return $false }
  $json = cmd /c "docker save --platform linux/$arch `"$img`" 2>nul | tar -xOf - manifest.json 2>nul"
  if (-not $json) { $json = cmd /c "docker save `"$img`" 2>nul | tar -xOf - manifest.json 2>nul" }
  $ids = @([regex]::Matches("$json", '"Config"\s*:\s*"[^"]*([0-9a-f]{64})[^"]*"') | ForEach-Object { 'sha256:' + $_.Groups[1].Value } | Sort-Object -Unique)
  return ($ids.Count -eq 1 -and $ids[0] -eq $pin)
}
function Note($t) { Write-Host "    $t" }
# .env as it was before this run, until the new image is in place (Kvalitet 2 L1, 2026-12-22): on a stop, and on
# Ctrl-C through the finally at the end
function Restore-Env {
  if ($script:EnvKeep -and (Test-Path -LiteralPath $script:EnvKeep)) {
    Move-Item -Force -LiteralPath $script:EnvKeep -Destination ($script:EnvKeep -replace '\.before-install$', '')
  }
  $script:EnvKeep = $null
}

function Fail($lines) {
  Restore-Env
  Write-Host ""
  Write-Host "!!  $($lines[0])" -ForegroundColor Red
  foreach ($l in $lines[1..($lines.Count)]) { if ($l) { Write-Host "    $l" } }
  throw "printfarm was not installed."
}

$script:Login = ''; $script:Admin = ''; $script:AdminOk = $false
$script:EnvKeep = $null; $script:OldTagGone = $null

# The new image is in place: .env stays as this run made it, and a hold it took out is named.
function Env-Done {
  if ($script:EnvKeep) { Remove-Item -Force -LiteralPath $script:EnvKeep -ErrorAction SilentlyContinue }
  $script:EnvKeep = $null
  if ($script:OldTagGone) { Note "Removed PRINTFARM_TAG=$($script:OldTagGone) from .env: printfarm is no longer held at version $($script:OldTagGone)." }
}
$script:HaveKeyboard = [Environment]::UserInteractive -and -not [Console]::IsInputRedirected

# Who must log in, new install only: the same choices and default as the Linux installer
# (packaging/usb/installer.sh, ask_login). The administrator is made at the end by "printfarm create-admin" in the
# container, which asks for the password itself, without echo.
function Ask-AdminName {
  # Enter alone skips it: the end says how to make one later (Kvalitet round 3).
  $admin = if ($env:PRINTFARM_INSTALL_ADMIN) { $env:PRINTFARM_INSTALL_ADMIN } else { '' }
  if ($admin -or -not $script:HaveKeyboard) { return $admin }
  while ($true) {
    $admin = Read-Host '    First administrator''s username (press Enter to create the account later)'
    if (-not $admin) { return '' }
    if ($admin -match '^[A-Za-z0-9._@-]{2,64}$') { return $admin }
    Note 'Use 2 to 64 letters, digits, dot, dash, underscore or @, without spaces.'
  }
}

function Ask-Login {
  Step 'Who must log in to printfarm?'
  $login = if ($env:PRINTFARM_INSTALL_LOGIN) { $env:PRINTFARM_INSTALL_LOGIN } else { '' }
  if ($login -and $login -notin @('off', 'remote', 'all')) { Fail @("PRINTFARM_INSTALL_LOGIN must be off, remote or all (got: $login).") }
  # Two questions, as under Settings > Remote access: from outside (Off here, always), and on the local network.
  # Docker Desktop: Login required by default, since every device may look local there (operator 2026-12-18).
  if (-not $login -and $script:HaveKeyboard) {
    Note 'Access from outside the local network: Off. Only devices on the local network can connect.'
    Note 'To allow access from outside, open Settings > Remote access. Each remote user must log in.'
    Note 'On the local network:'
    Note '1) No login. Every device treated as local has full administrator access.'
    Note '2) Login required. Each user''s role controls access. Recommended with Docker Desktop, where even a device'
    Note '   outside the local network may appear local.'
    while (-not $login) {
      $choice = Read-Host '    Type a number and press Enter, or press Enter for 2'
      switch ($choice) { '' { $login = 'all' } '1' { $login = 'off' } '2' { $login = 'all' } default { Note 'Type 1 or 2.' } }
    }
  } elseif (-not $login) {
    $login = 'all'
    Note 'Cannot ask (no keyboard). Using: Login required on the local network.'
  }
  $admin = ''
  if ($login -ne 'off') { $admin = Ask-AdminName }
  switch ($login) {
    'off' { Note 'Chosen: No login. Every device treated as local has full administrator access.' }
    'remote' { Note 'Chosen: No login. Every device treated as local has full administrator access.' }
    'all' { Note 'Chosen: Login required. Each user''s role controls access.' }
  }
  if ($admin) { Note "The administrator `"$admin`" is made at the end." }
  $script:Login = $login; $script:Admin = $admin
}

function Login-Result($dir) {
  $cmd = "cd `"$dir`"; docker compose exec printfarm printfarm create-admin"
  switch ($script:Login) {
    'off' { Note 'On the local network: No login, full access. Outside: Blocked.' }
    'remote' { Note 'On the local network: No login, full access. Outside: Blocked.' }
    'all' { Note 'On the local network: Login required. Outside: Blocked.' }
    default { return }
  }
  if ($script:AdminOk) { Note "Administrator: $($script:Admin) (with the password you chose)." }
  elseif ($script:HasAdmin -eq 'yes') { }
  elseif ($script:Login -eq 'all') {
    # The first account is made in the browser (operator 2026-12-11, and for Docker Desktop 2026-12-18)
    Note 'Open the address above in a browser and create the first administrator now.'
    Note 'Anyone who can open the address can do this until an account exists.'
    Note "In PowerShell instead: $cmd"
  }
  else { Note "No administrator was made. Settings for the whole farm need one: $cmd" }
  # Or in the browser, with the one-time setup code (app/setup_code.py), where printfarm asks for it.
  if (-not $script:AdminOk -and $script:HasAdmin -ne 'yes' -and $script:Login -ne 'all') {
    Note "Or in a browser: Log in, then `"Make the first administrator`" with the code from: $($cmd -replace 'create-admin$', 'setup-code')"
  }
  Note 'To turn on access from outside, or change this: Settings > Remote access in printfarm.'
}

# PRINTFARM_ADD=slicing: automatic slicing added to printfarm installed with this line. The folder's data,
# printfarm.env and compose.yaml are kept; only the slicer's address and key, the slicer profile and slicer-data
# are added. The slicer image must be the one slicer.version pins by its ID, or it is removed again. OrcaSlicer is
# fetched by the slicer at its first start and checked against the lock inside the pinned image. A second run
# changes nothing.
function Add-Slicing($source, $dir) {
  Step "Adding automatic slicing to printfarm in $dir"
  if (-not (Test-Path (Join-Path $dir 'compose.yaml'))) {
    Fail @("printfarm is not installed in $dir.", 'Install it first with the same line without PRINTFARM_ADD, or set PRINTFARM_DIR to its folder.', 'Nothing was changed.')
  }
  Set-Location $dir
  if (-not (Select-String -Path 'compose.yaml' -Pattern '^\s*image:\s*"?ghcr\.io/graabror/printfarm:' -Quiet)) {
    Fail @("printfarm in $dir was installed from files, not with this line.", 'Add slicing with the installer of that installation.', 'Nothing was changed.')
  }
  $want = ''
  foreach ($l in Get-Content 'compose.yaml') { if ($l -match '^\s*image:\s*ghcr\.io/graabror/printfarm-slicer:([^\s#]+)') { $want = $Matches[1]; break } }
  if (-not $want) { Fail @("$dir\compose.yaml has no slicer: it is from an older version.", 'Move it aside, paste the install line again, then this line.', 'Nothing was changed.') }
  # The pin of the slicer compose.yaml names, from that version's tag, never from main (Kvalitet L1).
  $tagSource = $source -replace '/main/', "/v$want/"
  $sv = $null
  # The pin fetched with compose.yaml at install (since 1.0.13), kept beside it, is read first.
  # A damaged local file is passed over: the pin is then fetched from the tag.
  if (Test-Path 'slicer.version') { try { $local = Get-Content -Raw 'slicer.version' | ConvertFrom-Json; if ($local.version -eq $want) { $sv = $local } } catch { $sv = $null } }
  if (-not $sv) { try { $sv = (Invoke-WebRequest -UseBasicParsing -Uri "$tagSource/slicer.version").Content | ConvertFrom-Json }
  catch {
    $code = 0
    if ($_.Exception.Response) { $code = [int]$_.Exception.Response.StatusCode }
    if ($code -eq 404 -and [version]$want -ge [version]'1.0.13') {
      Fail @("The release tag v$want has no slicer.version, so slicer $want cannot be checked here.", "It may not be published yet: try again later. Tried: $tagSource/slicer.version", 'Nothing was changed.')
    }
    if ($code -eq 404) {
      Fail @("Slicer $want, which this installation's compose.yaml names, has no pinned image (it is from before 1.0.13).", 'Adding slicing needs a newer printfarm first. That means an update: move compose.yaml aside and paste the install line again; it fetches the newest printfarm and its compose.yaml. If .env holds a version (PRINTFARM_TAG), change that yourself first.', 'Then run this again. Nothing was changed.')
    }
    Fail @("Could not fetch slicer.version for slicer $want.", "Is this machine online? Tried: $tagSource/slicer.version", 'Nothing was changed.')
  } }
  $arch = switch ((Dk info --format '{{.Architecture}}')) { 'x86_64' { 'amd64' } 'amd64' { 'amd64' } 'aarch64' { 'arm64' } 'arm64' { 'arm64' } default { '' } }
  if (-not $arch) { Fail @('Docker runs on a processor printfarm''s slicer is not made for.', 'Nothing was changed.') }
  $pin = $sv.images.$arch
  if (-not $pin) { Fail @("slicer.version pins no slicer image for $arch.", 'Nothing was changed.') }
  if ($want -ne $sv.version) { Fail @("The tag v$want pins slicer $($sv.version), not $want, so the slicer cannot be matched.", 'Adding slicing needs a newer printfarm first: move compose.yaml aside and paste the install line again, which updates printfarm.', 'Nothing was changed.') }
  $img = "ghcr.io/graabror/printfarm-slicer:$($sv.version)"
  $profiles = ''
  if (Test-Path '.env') { $line = Get-Content '.env' | Where-Object { $_ -match '^COMPOSE_PROFILES=' } | Select-Object -Last 1; if ($line) { $profiles = ($line -split '=', 2)[1] } }
  $onProfile = (",$profiles," -like '*,slicer,*')
  $have = (Test-Pinned $img $pin $arch)
  $hasUrl = Select-String -Path 'printfarm.env' -Pattern '^PRINTFARM_SLICER_URL=' -Quiet
  if ($have -and $onProfile -and $hasUrl) { Note "Automatic slicing is added already (slicer $($sv.version)). Nothing was changed."; return }
  if (-not $script:InInstall) { Note 'Adding the slicer restarts printfarm for about a minute. Prints in progress carry on at the printers.' }
  if (-not $have) {
    Note "Fetching the slicer image $img (about 230 MB)"
    docker compose --profile slicer pull slicer | Out-Host
    if ($LASTEXITCODE -ne 0) { Fail @("Could not fetch the slicer image $img from ghcr.io.", 'Either this machine is not online, or this slicer is not published yet (just after a new version is made, it can take a while): try again later.', 'Nothing was changed.') }
    if (-not (Test-Pinned $img $pin $arch)) {
      Dk-Quiet image rm $img
      Fail @("The downloaded slicer image did not match the expected image ($pin). The installer removed the download.", 'Nothing else was changed.')
    }
  }
  New-Item -ItemType Directory -Force -Path 'slicer-data' | Out-Null
  # The address and the key each on their own: a key set by hand is kept, an address commented out is added (L2).
  # Written as UTF-8 without a BOM, which Docker Compose reads.
  $utf8 = New-Object System.Text.UTF8Encoding $false
  $lines = @(Get-Content 'printfarm.env' | Where-Object { $_ -notmatch '^PRINTFARM_SLICER_URL=' }) + 'PRINTFARM_SLICER_URL=http://slicer:8091'
  if (-not (Select-String -Path 'printfarm.env' -Pattern '^PRINTFARM_SLICER_KEY=..' -Quiet)) {
    # The shared key between the app and the slicer is made here and never shown.
    $bytes = New-Object byte[] 32
    [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    $lines = @($lines | Where-Object { $_ -notmatch '^PRINTFARM_SLICER_KEY=' }) + ('PRINTFARM_SLICER_KEY=' + (-join ($bytes | ForEach-Object { $_.ToString('x2') })))
  }
  [IO.File]::WriteAllText((Join-Path $dir 'printfarm.env'), (($lines -join "`n") + "`n"), $utf8)
  if (-not $onProfile) {
    $new = if ($profiles) { "$profiles,slicer" } else { 'slicer' }
    $lines = @()
    if (Test-Path '.env') { $lines = @(Get-Content '.env' | Where-Object { $_ -notmatch '^COMPOSE_PROFILES=' }) }
    [IO.File]::WriteAllText((Join-Path $dir '.env'), ((@($lines) + "COMPOSE_PROFILES=$new") -join "`n") + "`n", $utf8)
  }
  Note 'Starting the slicer, and restarting printfarm to use it'
  docker compose up -d
  if ($LASTEXITCODE -ne 0) { Fail @('Docker Compose could not start the slicer.', "See: cd `"$dir`"; docker compose logs slicer") }
  Step 'Automatic slicing is added'
  Note "Slicer $($sv.version) in $dir, with its data in $(Join-Path $dir 'slicer-data')."
  if (-not $script:InInstall) {
    Note 'Added: the slicer''s address and key in printfarm.env, and the slicer profile in .env.'
    Note 'Nothing else was changed: your printers, jobs, files, users and settings are as they were.'
  }
  Note 'The first start of the slicer fetches OrcaSlicer from GitHub (about 200 MB), which takes a few minutes.'
  Note 'Settings > Slicing shows when the slicer is ready.'
}

# --- from a USB stick (PRINTFARM_INSTALL_FROM): the files and images printfarm-stick put there, checked ------------
function Listed($sums, $name) {
  foreach ($l in [IO.File]::ReadAllLines($sums)) {
    $p = $l -split '\s+', 2
    if ($p.Count -eq 2 -and ($p[1] -eq $name -or $p[1] -eq "*$name")) { return $p[0] }
  }
  return ''
}
function Checked($file, $sums) {
  $want = Listed $sums (Split-Path -Leaf $file)
  if (-not $want -or -not (Test-Path -LiteralPath $file) -or (Get-FileHash -Algorithm SHA256 -LiteralPath $file).Hash.ToLower() -ne $want) {
    Fail @("$(Split-Path -Leaf $file) on the USB stick is missing or damaged.", 'Make the stick again with printfarm-stick, or use another USB stick. Nothing was installed.')
  }
}
# The update helper (printfarm-update-desktop.ps1, docs/operations/update.md): with it, Settings > Update takes a signed
# update file from a USB stick or an upload, as on Linux. A shortcut in this user's Startup folder; no administrator.
# From the stick, checked against its list, or fetched beside compose.yaml. A problem with it never stops the installation.
function Setup-Helper($source, $stick) {
  Step 'Setting up the update helper'
  $dst = Join-Path (Get-Location) 'printfarm-update-desktop.ps1'
  try {
    if ($stick) {
      $f = Join-Path $stick.Bundle 'printfarm-update-desktop.ps1'
      $want = Listed $stick.Sums 'printfarm-update-desktop.ps1'
      if (-not $want -or -not (Test-Path -LiteralPath $f) -or (Get-FileHash -Algorithm SHA256 -LiteralPath $f).Hash.ToLower() -ne $want) {
        Note 'The USB stick has no update helper (it is from before 1.0.27). Settings > Update shows docker compose pull instead.'
        return
      }
      Copy-Item -LiteralPath $f -Destination "$dst.part" -Force
    } else {
      Invoke-WebRequest -UseBasicParsing -Uri "$source/files/printfarm-update-desktop.ps1" -OutFile "$dst.part"
    }
    Move-Item -Force "$dst.part" $dst
    & powershell -NoProfile -ExecutionPolicy Bypass -File $dst -Install | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'install' }
    Note 'Settings > Update can now install an update file from a USB stick or an upload.'
  } catch {
    Remove-Item -LiteralPath "$dst.part" -Force -ErrorAction SilentlyContinue
    Note "Could not set up the update helper. Do it later: powershell -ExecutionPolicy Bypass -File `"$dst`" -Install"
  }
}
function Stick-Files($from, $port) {
  Step "Installing from the USB stick: $from"
  if (-not (Test-Path -LiteralPath $from -PathType Container)) { Fail @("There is no folder $from.", 'Nothing was installed.') }
  $bundle = Get-ChildItem -LiteralPath $from -Directory -Filter 'printfarm-docker-*' | Where-Object { Test-Path (Join-Path $_.FullName 'SHA256SUMS') } |
    Sort-Object { $v = [regex]::Match($_.Name, '\d+(\.\d+)+').Value; if ($v) { [version]$v } else { [version]'0.0' } } | Select-Object -Last 1
  if (-not $bundle) { Fail @("There are no printfarm files on the USB stick ($from).", 'Make the stick with printfarm-stick, for a Mac or a Windows PC. Nothing was installed.') }
  $b = $bundle.FullName
  $sums = Join-Path $b 'SHA256SUMS'
  $arch = switch ((Dk info --format '{{.Architecture}}')) { 'x86_64' { 'amd64' } 'amd64' { 'amd64' } 'aarch64' { 'arm64' } 'arm64' { 'arm64' } default { '' } }
  if (-not $arch) { Fail @('Docker runs on a processor printfarm is not made for.', 'Nothing was installed.') }
  $tag = ''
  foreach ($l in Get-Content (Join-Path $b 'compose.yaml')) { if ($l -match '^\s*image: printfarm:(\S+)\s*$') { $tag = $Matches[1]; break } }
  $itar = Join-Path $b "printfarm-$tag-$arch.tar"
  if (-not $tag -or -not (Test-Path -LiteralPath $itar)) { Fail @("The USB stick has no printfarm for this computer's processor ($arch).", 'Make the stick again with printfarm-stick, for a Mac or a Windows PC. Nothing was installed.') }
  foreach ($f in 'compose.ghcr.yaml', 'printfarm.env', 'slicer.txt') { Checked (Join-Path $b $f) $sums }
  Note "printfarm $tag, for $arch"
  $utf8 = New-Object System.Text.UTF8Encoding $false
  $fetched = $false
  if (Test-Path 'compose.yaml') { Note 'compose.yaml is here already and is left as it is.' }
  else { Copy-Item -LiteralPath (Join-Path $b 'compose.ghcr.yaml') -Destination 'compose.yaml'; $fetched = $true; Note 'compose.yaml from the USB stick.' }
  if (Test-Path 'printfarm.env') { Note 'printfarm.env is here already and is left as it is.' }
  else {
    Copy-Item -LiteralPath (Join-Path $b 'printfarm.env') -Destination 'printfarm.env'
    if ($script:Login) {
      $envLines = @(Get-Content 'printfarm.env' | Where-Object { $_ -notmatch '^PRINTFARM_REQUIRE_LOGIN=' }) + "PRINTFARM_REQUIRE_LOGIN=$($script:Login)"
      [IO.File]::WriteAllText((Join-Path (Get-Location) 'printfarm.env'), (($envLines -join "`n") + "`n"), $utf8)
    }
    Note 'printfarm.env from the USB stick.'
  }
  # slicer.version, as the line fetches it, made from slicer.txt: adding slicing later reads it
  $st = @{}
  foreach ($l in Get-Content (Join-Path $b 'slicer.txt')) { if ($l -match '^([A-Z_a-z0-9]+)=(.*)$') { $st[$Matches[1]] = $Matches[2] } }
  $sv = ($st['SLICER_IMAGE'] -split ':')[-1]
  if ($fetched -and $sv) {
    $json = "{`n `"version`": `"$sv`",`n `"images`": {`n  `"amd64`": `"$($st['SLICER_IMAGE_ID_amd64'])`",`n  `"arm64`": `"$($st['SLICER_IMAGE_ID_arm64'])`"`n }`n}`n"
    [IO.File]::WriteAllText((Join-Path (Get-Location) 'slicer.version'), $json, $utf8)
  }
  # No PRINTFARM_TAG: the image from the stick is also named "latest" (Stick-Images), so compose.yaml finds it, and a
  # later update over the internet brings the newest printfarm (operator 2026-12-22). An old hold is gone (main).
  $lines = @()
  if ($port -ne '8000') { $lines += "PRINTFARM_HOST_PORT=$port" }
  if (Test-Path '.env') { $lines += Get-Content '.env' | Where-Object { $_ -notmatch '^(PRINTFARM_HOST_PORT|PRINTFARM_TAG)=' } }
  [IO.File]::WriteAllText((Join-Path (Get-Location) '.env'), (($lines -join "`n") + "`n"), $utf8)
  return @{ Bundle = $b; Sums = $sums; Arch = $arch; Tag = $tag; Tar = $itar; Slicer = $st; SV = $sv; From = $from }
}
function Stick-Images($s) {
  Step 'Loading printfarm from the USB stick'
  Checked $s.Tar $s.Sums
  docker load -i $s.Tar | Out-Host  # Out-Host: into the log too (PowerShell 5.1's transcript misses native output)
  if ($LASTEXITCODE -ne 0) { Fail @('Could not load printfarm into Docker from the USB stick.', 'Nothing was started.') }
  docker tag "printfarm:$($s.Tag)" "ghcr.io/graabror/printfarm:$($s.Tag)"
  if ($LASTEXITCODE -ne 0) { Fail @("Could not name the image printfarm $($s.Tag) in Docker.") }
  docker tag "printfarm:$($s.Tag)" "ghcr.io/graabror/printfarm:latest"
  if ($LASTEXITCODE -ne 0) { Fail @("Could not name the image printfarm $($s.Tag) in Docker.") }
  Note "printfarm $($s.Tag) is loaded."
  # What the stick carries for this processor, checked against Docker's room before any of it is loaded
  $sliceTar = Join-Path (Join-Path $s.From 'slicer') "printfarm-slicer-$($s.SV)-$($s.Arch).tar"
  $script:WantSlicing = Test-Path -LiteralPath $sliceTar
  $script:WantOrca = Test-Path -LiteralPath (Join-Path (Join-Path $s.From 'third-party') "orcaslicer-$($s.Arch).tar")
  $script:WantCam = $true
  Room-Check
  if (-not $script:WantSlicing -and (Test-Path -LiteralPath $sliceTar)) { return $false }
  # Automatic slicing, when the stick carries it: the image pinned by its ID in slicer.txt, and OrcaSlicer
  $a = $s.Arch
  $star = Join-Path (Join-Path $s.From 'slicer') "printfarm-slicer-$($s.SV)-$a.tar"
  $spin = $s.Slicer["SLICER_IMAGE_ID_$a"]
  $app = "$($s.Slicer["APPIMAGE_$a"])" -split ' '
  $appName = $app[0]; $appSum = if ($app.Count -ge 3) { $app[2] } else { '' }
  if ($appName -match '[/\\]|^\.|\.\.') { $appName = '' }
  $appFile = if ($appName) { Join-Path (Join-Path $s.From 'third-party') $appName } else { '' }
  if (-not (Test-Path -LiteralPath $star) -or -not $spin -or -not $appName -or -not (Test-Path -LiteralPath $appFile)) {
    Note "The stick has no slicer for $a. To add automatic slicing later, rerun the installer with PRINTFARM_ADD = `"slicing`"."
    return $false
  }
  $ssum = ''
  $stxt = [IO.Path]::ChangeExtension($star, '.txt')
  if (Test-Path -LiteralPath $stxt) { foreach ($l in Get-Content -LiteralPath $stxt) { if ($l -match '^SHA256: ([0-9a-f]+) ') { $ssum = $Matches[1] } } }
  if (-not $ssum -or (Get-FileHash -Algorithm SHA256 -LiteralPath $star).Hash.ToLower() -ne $ssum -or (Get-FileHash -Algorithm SHA256 -LiteralPath $appFile).Hash.ToLower() -ne $appSum) {
    Note 'Automatic slicing on the USB stick is damaged, so it was not added. printfarm is installed without it.'
    return $false
  }
  docker load -i $star | Out-Host
  if ($LASTEXITCODE -ne 0) { Note 'Could not load the slicer. printfarm is installed without it.'; return $false }
  $img = $s.Slicer['SLICER_IMAGE']
  if (-not (Test-Pinned $img $spin $a)) {
    Dk-Quiet image rm $img
    Note 'The slicer on the USB stick does not match this printfarm version. Automatic slicing was skipped.'
    return $false
  }
  New-Item -ItemType Directory -Force -Path 'slicer-data' | Out-Null
  Copy-Item -LiteralPath $appFile -Destination (Join-Path 'slicer-data' $appName) -Force
  $utf8 = New-Object System.Text.UTF8Encoding $false
  $bytes = New-Object byte[] 32
  [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
  $lines = @(Get-Content 'printfarm.env' | Where-Object { $_ -notmatch '^PRINTFARM_SLICER_(URL|KEY)=' }) + 'PRINTFARM_SLICER_URL=http://slicer:8091' +
    ('PRINTFARM_SLICER_KEY=' + (-join ($bytes | ForEach-Object { $_.ToString('x2') })))
  [IO.File]::WriteAllText((Join-Path (Get-Location) 'printfarm.env'), (($lines -join "`n") + "`n"), $utf8)
  $profiles = ''
  if (Test-Path '.env') { $line = Get-Content '.env' | Where-Object { $_ -match '^COMPOSE_PROFILES=' } | Select-Object -Last 1; if ($line) { $profiles = ($line -split '=', 2)[1] } }
  if (",$profiles," -notlike '*,slicer,*') {
    $new = if ($profiles) { "$profiles,slicer" } else { 'slicer' }
    $lines = @(Get-Content '.env' | Where-Object { $_ -notmatch '^COMPOSE_PROFILES=' }) + "COMPOSE_PROFILES=$new"
    [IO.File]::WriteAllText((Join-Path (Get-Location) '.env'), (($lines -join "`n") + "`n"), $utf8)
  }
  Note "Automatic slicing is added from the USB stick (slicer $($s.SV))."
  return $true
}

# --- the camera add-on and the full OrcaSlicer in the browser (operator 2026-12-18) -----------------------------------
# Their place is compose.override.yaml, made from compose.addons.yaml. Each comes from a USB stick or from its source
# (PRINTFARM_ADD). A problem with either never stops an installation from a stick. Each helper answers $null when it
# worked, or why not.
$OverrideMark = '# The add-ons for printfarm installed with the one-line Docker installer'
$OrcaMemGb = 4
# The room each add-on takes where Docker keeps its images, with the same numbers as install-docker.sh and
# printfarm-install-linux.sh. Slicing: the slicer image is about 1.9 GB in Docker once loaded (slicer 1.0.13, measured
# under Docker's containerd store: 469 MB packed, 1.91 GB on the disk), OrcaSlicer's AppImage about 190 MB, and room for
# a model and its print file. The full OrcaSlicer: LinuxServer.io's image, about 1.3 GB packed, is about 5 GB on the
# disk. The camera: ffmpeg.
$SlicingRoomKb = 2500000; $OrcaRoomKb = 5000000; $CamRoomKb = 100000
function KbGb($kb) { return "$([Math]::Round($kb / 1048576, 1)) GB" }
# The free room where Docker keeps its images, seen from inside a container from printfarm's image: Docker Desktop's
# own disk, not the folder's drive. $null when it cannot be read.
function Docker-FreeKb {
  $o = @(Dk run --rm --pull never --network none --entrypoint df (Img-Tag) -Pk /)
  if ($o.Count -ge 2) { $f = (("$($o[1])".Trim()) -split '\s+')[3]; if ($f -match '^[0-9]+$') { return [long]$f } }
  return $null
}
# When printfarm's image is in place, before any add-on is loaded: an add-on that does not fit is left out and said,
# the full OrcaSlicer first, then slicing, then the camera. Nothing here stops the installation.
# In place already, so it takes no new room. The camera is ffmpeg in addons\, on the folder's drive, not in Docker.
function Have-Addon($what) {
  switch ($what) {
    'orca' { $img = if ($env:ORCA_GUI_IMAGE) { $env:ORCA_GUI_IMAGE } else { 'lscr.io/linuxserver/orcaslicer:latest' }
             Dk-Quiet image inspect $img; return ($LASTEXITCODE -eq 0) }
    'slicing' {
      $line = @(Get-Content -LiteralPath 'compose.yaml' -ErrorAction SilentlyContinue | Where-Object { $_ -match '^\s*image:\s*(ghcr\.io/graabror/printfarm-slicer:[^\s#]+)' } | Select-Object -First 1)
      if (-not $line -or $line[0] -notmatch '(ghcr\.io/graabror/printfarm-slicer:[^\s#]+)') { return $false }
      Dk-Quiet image inspect $Matches[1]; return ($LASTEXITCODE -eq 0) }
    'camera' { return (Test-Path -LiteralPath (Join-Path 'addons' 'ffmpeg')) }
  }
  return $false
}
# The slicer also keeps OrcaSlicer's AppImage and its unpacked files in slicer-data, on the folder's drive (a few
# hundred MB), which is not Docker Desktop's disk.
$SlicingHostKb = 600000
function Room-Check {
  if ($script:WantSlicing -and -not (Test-Path -LiteralPath (Join-Path 'slicer-data' 'orca'))) {
    try { $hfree = [long]((Get-Item -LiteralPath (Get-Location).Path).PSDrive.Free / 1024) } catch { $hfree = $null }
    if ($hfree -and $hfree -lt $SlicingHostKb) {
      $script:WantSlicing = $false
      Note "Automatic slicing is left out: the drive of $((Get-Location).Path) has $(KbGb $hfree) free, and OrcaSlicer's files need about $(KbGb $SlicingHostKb) there."
      Note '  With more room, add it later with PRINTFARM_ADD = "slicing".'
    }
  }
  $free = Docker-FreeKb
  if ($null -eq $free) { Note 'Could not see how much room Docker has, so the add-ons are tried as they are.'; return }
  foreach ($r in 'orca', 'slicing', 'camera') {
    $need = [long]0
    # Only what is not in place yet takes new room
    if ($script:WantOrca -and -not (Have-Addon 'orca')) { $need += $OrcaRoomKb }
    if ($script:WantSlicing -and -not (Have-Addon 'slicing')) { $need += $SlicingRoomKb }
    if ($script:WantCam -and -not (Have-Addon 'camera')) { $need += $CamRoomKb }
    if ($need -le $free) { return }
    $what = ''
    if ($r -eq 'orca' -and $script:WantOrca) { $script:WantOrca = $false; $what = 'The full OrcaSlicer'; $add = 'orca' }
    elseif ($r -eq 'slicing' -and $script:WantSlicing) { $script:WantSlicing = $false; $what = 'Automatic slicing'; $add = 'slicing' }
    elseif ($r -eq 'camera' -and $script:WantCam) { $script:WantCam = $false; $what = 'The camera add-on'; $add = 'camera' }
    if ($what) {
      Note "$what is left out: Docker has $(KbGb $free) free, and the add-ons chosen need about $(KbGb $need)."
      Note "  Give Docker Desktop more room under Settings > Resources, then add it with PRINTFARM_ADD = `"$add`"."
    }
  }
}
function SumOk($stick, $file) {
  $want = Listed $stick.Sums (Split-Path -Leaf $file)
  return ($want -and (Test-Path -LiteralPath $file) -and (Get-FileHash -Algorithm SHA256 -LiteralPath $file).Hash.ToLower() -eq $want)
}
function Put-Override($source, $stick) {
  if ((Test-Path 'compose.override.yaml') -and -not (Select-String -Path 'compose.override.yaml' -SimpleMatch $OverrideMark -Quiet)) {
    return "compose.override.yaml here is your own, so it was left as it is. Add the lines of compose.addons.yaml to it: $source/compose.addons.yaml"
  }
  if ($stick) {
    $f = Join-Path $stick.Bundle 'compose.addons.yaml'
    if (-not (SumOk $stick $f)) { return 'compose.addons.yaml on the USB stick is missing or damaged' }
    Copy-Item -LiteralPath $f -Destination 'compose.override.yaml' -Force
  } else {
    try { Invoke-WebRequest -UseBasicParsing -Uri "$source/compose.addons.yaml" -OutFile 'compose.override.yaml.part' }
    catch { return 'compose.addons.yaml could not be fetched (is this machine online?)' }
    Move-Item -Force 'compose.override.yaml.part' 'compose.override.yaml'
  }
  New-Item -ItemType Directory -Force -Path 'addons', 'orca-exchange' | Out-Null
  return $null
}
function Img-Tag {
  $t = ''
  if (Test-Path '.env') { $l = Get-Content '.env' | Where-Object { $_ -match '^PRINTFARM_TAG=' } | Select-Object -Last 1; if ($l) { $t = ($l -split '=', 2)[1] } }
  if (-not $t) { $t = 'latest' }
  return "ghcr.io/graabror/printfarm:$t"
}
# ffmpeg's lock: ffmpeg.txt from the stick, or ffmpeg.lock fetched beside the line. A table, or $null.
function FF-Lock($source, $stick) {
  $ff = @{}
  if ($stick) {
    $f = Join-Path $stick.Bundle 'ffmpeg.txt'
    if (-not (SumOk $stick $f)) { return $null }
    foreach ($l in Get-Content -LiteralPath $f) { if ($l -match '^FFMPEG_([A-Za-z0-9_]+)=(.*)$') { $ff[$Matches[1]] = $Matches[2] } }
    return $ff
  }
  try { $j = (Invoke-WebRequest -UseBasicParsing -Uri "$source/ffmpeg.lock").Content | ConvertFrom-Json } catch { return $null }
  $ff['VERSION'] = $j.version; $ff['RELEASE'] = $j.release; $ff['SOURCE'] = $j.source
  $ff['BUILD_SOURCE'] = $j.build_source; $ff['LICENCE'] = $j.licence
  foreach ($a in 'amd64', 'arm64') { $x = $j.archive.$a; $ff[$a] = "$($x.name) $($x.size) $($x.sha256) $($x.ffmpeg_sha256)" }
  return $ff
}
# Add-Camera: ffmpeg in addons\, which printfarm sees as /opt/addons/ffmpeg. Checked against the lock: the archive,
# then the program in it, unpacked with the Python in printfarm's own image (Windows may lack xz), and run once in the
# container before it is put in use.
function Add-Camera($source, $stick, $arch, $archive) {
  $ff = FF-Lock $source $stick
  if (-not $ff) { return "ffmpeg's lock could not be read (on the USB stick: ffmpeg.txt damaged; else: is this machine online?)" }
  $p = "$($ff[$arch])" -split ' '
  if ($p.Count -ne 4 -or $p[0] -match '[/\\]|^\.|\.\.') { return "ffmpeg's lock names nothing for this computer's processor ($arch)" }
  $name, $size, $sum, $bin = $p
  $tmp = Join-Path (Get-Location) '.ffmpeg'
  New-Item -ItemType Directory -Force -Path $tmp | Out-Null
  try {
    if (-not $archive) {
      Note "Fetching ffmpeg $($ff['VERSION']) ($([Math]::Floor([long]$size / 1MB)) MB) from its release page on GitHub"
      $archive = Join-Path $tmp $name
      try { Invoke-WebRequest -UseBasicParsing -Uri "$($ff['RELEASE'])$name" -OutFile $archive } catch { return 'ffmpeg could not be fetched from GitHub (is this machine online?)' }
    }
    if (-not (Test-Path -LiteralPath $archive) -or (Get-FileHash -Algorithm SHA256 -LiteralPath $archive).Hash.ToLower() -ne $sum) { return "$name does not match its checksum, so it is not used" }
    $in = Split-Path -Parent (Resolve-Path -LiteralPath $archive).Path
    # Python with single quotes only, passed as base64: Windows PowerShell 5.1 does not escape double quotes in an
    # argument to a native program, so the script reaches python3 as one plain word (Kvalitet M2).
    $py = (@(
      'import shutil, sys, tarfile',
      'want = {''bin/ffmpeg'': ''/out/ffmpeg.part'', ''LICENSE.txt'': ''/out/LICENSE.part''}',
      'with tarfile.open(sys.argv[1], mode=''r|xz'') as t:',
      '    for m in t:',
      '        k = m.name.split(''/'', 1)[-1]',
      '        if m.isfile() and k in want:',
      '            with open(want.pop(k), ''wb'') as o: shutil.copyfileobj(t.extractfile(m), o)',
      'sys.exit(1 if want else 0)') -join "`n")
    $b64 = [Convert]::ToBase64String([Text.Encoding]::ASCII.GetBytes($py))
    Dk-Quiet run --rm --network none --read-only --cap-drop ALL -v "${in}:/in:ro" -v "${tmp}:/out" --entrypoint /opt/printfarm/python/bin/python3 (Img-Tag) -I -c "exec(__import__('base64').b64decode('$b64'))" "/in/$(Split-Path -Leaf $archive)"
    $part = Join-Path $tmp 'ffmpeg.part'
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $part)) { return "$name could not be unpacked" }
    if ((Get-FileHash -Algorithm SHA256 -LiteralPath $part).Hash.ToLower() -ne $bin) { return "the program in $name does not match its checksum" }
    Dk-Quiet run --rm --network none --read-only --cap-drop ALL -v "${tmp}:/opt/addons:ro" --entrypoint /opt/addons/ffmpeg.part (Img-Tag) -hide_banner -version
    if ($LASTEXITCODE -ne 0) { return "ffmpeg does not run in printfarm's container" }
    New-Item -ItemType Directory -Force -Path 'addons' | Out-Null
    Move-Item -Force -LiteralPath $part -Destination (Join-Path 'addons' 'ffmpeg')
    Move-Item -Force -LiteralPath (Join-Path $tmp 'LICENSE.part') -Destination (Join-Path 'addons' 'ffmpeg-LICENSE.txt')
    $utf8 = New-Object System.Text.UTF8Encoding $false
    [IO.File]::WriteAllText((Join-Path (Get-Location) 'addons\ffmpeg-SOURCE-CODE.txt'), ((@(
      "ffmpeg $($ff['VERSION']) ($name), not part of printfarm", "Licence: $($ff['LICENCE']), in ffmpeg-LICENSE.txt",
      "Source code: $($ff['SOURCE'])", "How it was built: $($ff['BUILD_SOURCE'])") -join "`n") + "`n"), $utf8)
    $script:CamVer = $ff['VERSION']
    return $null
  } finally { Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue }
}
# Add-Orca: the full OrcaSlicer for this computer's processor, its gate's key in printfarm.env and the orca-gui
# profile. It needs about 4 GB of memory in Docker.
function Add-Orca($archive) {
  # Also for PRINTFARM_ADD = orca: the room where Docker keeps its images, before anything is fetched or loaded
  $free = if (Have-Addon 'orca') { $null } else { Docker-FreeKb }
  if ($null -ne $free -and $free -lt $OrcaRoomKb) { return "Docker has $(KbGb $free) free, and it needs about $(KbGb $OrcaRoomKb) (Docker Desktop: Settings > Resources)" }
  $mem = Dk info --format '{{.MemTotal}}'
  if ("$mem" -match '^[0-9]+$' -and [long]$mem -lt ($OrcaMemGb * 1000000000 - 300000000)) {
    Note "Note: the full OrcaSlicer needs about $OrcaMemGb GB of memory in Docker, and Docker has $([Math]::Floor([long]$mem / 1000000000)) GB."
    Note 'Give Docker Desktop more under Settings > Resources > Memory, or it may be slow or stop.'
  }
  if ($archive) {
    $want = ''
    $txt = [IO.Path]::ChangeExtension($archive, '.txt')
    if (Test-Path -LiteralPath $txt) { foreach ($l in Get-Content -LiteralPath $txt) { if ($l -match '^SHA256: ([0-9a-f]{64}) ') { $want = $Matches[1] } } }
    if (-not $want -or (Get-FileHash -Algorithm SHA256 -LiteralPath $archive).Hash.ToLower() -ne $want) { return "$(Split-Path -Leaf $archive) on the USB stick does not match its checksum" }
    Note 'Loading the full OrcaSlicer from the USB stick (several minutes)'
    docker load -i $archive | Out-Host
    if ($LASTEXITCODE -ne 0) { return "Docker could not load $(Split-Path -Leaf $archive)" }
  } else {
    Note 'Fetching the full OrcaSlicer from lscr.io (about 1.3 GB)'
    docker compose --profile orca-gui pull orca-gui | Out-Host  # never into the answer of this function
    if ($LASTEXITCODE -ne 0) { return 'the full OrcaSlicer could not be fetched (is this machine online?)' }
  }
  New-Item -ItemType Directory -Force -Path 'orca-gui-data', 'orca-gate-data', 'orca-exchange' | Out-Null
  $lines = @(Get-Content 'printfarm.env' | Where-Object { $_ -notmatch '^PRINTFARM_ORCA_GATE_PORT=' -and $_ -notmatch '^PRINTFARM_ORCA_EXCHANGE=' })
  if (-not ($lines | Where-Object { $_ -match '^PRINTFARM_ORCA_GATE_KEY=..' })) {
    # The key between the app and the gate is made here and never shown.
    $bytes = New-Object byte[] 32
    [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    $lines = @($lines | Where-Object { $_ -notmatch '^#*PRINTFARM_ORCA_GATE_KEY=' }) + ('PRINTFARM_ORCA_GATE_KEY=' + (-join ($bytes | ForEach-Object { $_.ToString('x2') })))
  }
  $lines += 'PRINTFARM_ORCA_GATE_PORT=8443', 'PRINTFARM_ORCA_EXCHANGE=/exchange'
  [IO.File]::WriteAllText((Join-Path (Get-Location) 'printfarm.env'), (($lines -join "`n") + "`n"), (New-Object System.Text.UTF8Encoding $false))
  Add-Profile 'orca-gui'
  return $null
}
function Add-Profile($name) {
  $profiles = ''
  if (Test-Path '.env') { $l = Get-Content '.env' | Where-Object { $_ -match '^COMPOSE_PROFILES=' } | Select-Object -Last 1; if ($l) { $profiles = ($l -split '=', 2)[1] } }
  if (",$profiles," -like "*,$name,*") { return }
  $new = if ($profiles) { "$profiles,$name" } else { $name }
  $lines = @(if (Test-Path '.env') { Get-Content '.env' | Where-Object { $_ -notmatch '^COMPOSE_PROFILES=' } }) + "COMPOSE_PROFILES=$new"
  [IO.File]::WriteAllText((Join-Path (Get-Location) '.env'), (($lines -join "`n") + "`n"), (New-Object System.Text.UTF8Encoding $false))
}
function Docker-Arch {
  switch ((Dk info --format '{{.Architecture}}')) { 'x86_64' { 'amd64' } 'amd64' { 'amd64' } 'aarch64' { 'arm64' } 'arm64' { 'arm64' } default { '' } }
}
# PRINTFARM_ADD = camera or orca: to printfarm installed with this line. Checks first; a stop says nothing was changed.
function Add-Later($source, $dir, $add) {
  $what = if ($add -eq 'camera') { 'the camera add-on' } else { 'the full OrcaSlicer in the browser' }
  Step "Adding $what to printfarm in $dir"
  if (-not (Test-Path (Join-Path $dir 'compose.yaml'))) { Fail @("printfarm is not installed in $dir.", 'Install it first with the same line without PRINTFARM_ADD, or set PRINTFARM_DIR to its folder.', 'Nothing was changed.') }
  Set-Location $dir
  if (-not (Select-String -Path 'compose.yaml' -Pattern '^\s*image:\s*"?ghcr\.io/graabror/printfarm:' -Quiet)) { Fail @("printfarm in $dir was installed from files, not with this line.", 'Nothing was changed.') }
  $arch = Docker-Arch
  if (-not $arch) { Fail @('Docker runs on a processor printfarm is not made for.', 'Nothing was changed.') }
  $why = Put-Override $source $null
  if ($why) { Fail @($why, 'Nothing was changed.') }
  $why = if ($add -eq 'camera') { Add-Camera $source $null $arch '' } else { Add-Orca '' }
  if ($why) { Fail @($why, 'printfarm is as it was, with compose.override.yaml beside it for the add-ons.') }
  Note 'Restarting printfarm to use the add-on'
  docker compose up -d
  if ($LASTEXITCODE -ne 0) { Fail @("Docker Compose could not start it. See: cd `"$dir`"; docker compose logs") }
  Step "Added: $what"
  if ($add -eq 'camera') { Note "ffmpeg $($script:CamVer) in $dir\addons. Pictures from X1, H2 and P2S cameras now work." }
  else { Note 'OrcaSlicer opens from printfarm, behind its login, at https://<this computer''s address>:8443. The browser warns about its certificate the first time: expected for that address and port 8443.' }
  Note 'Nothing else was changed: your printers, jobs, files, users and settings are as they were.'
}
# From a USB stick: the camera add-on and the full OrcaSlicer, when the stick carries them for this processor
function Stick-Extras($source, $s) {
  $a = $s.Arch
  $ffName = ''
  $fft = Join-Path $s.Bundle 'ffmpeg.txt'
  if (Test-Path -LiteralPath $fft) { foreach ($l in Get-Content -LiteralPath $fft) { if ($l -match "^FFMPEG_$a=(\S+) ") { $ffName = $Matches[1] } } }
  $cam = if ($ffName) { Join-Path (Join-Path (Join-Path (Join-Path $s.From 'third-party') 'ffmpeg') $a) $ffName } else { '' }
  if ($cam -and -not (Test-Path -LiteralPath $cam)) { $cam = '' }
  $otar = Join-Path (Join-Path $s.From 'third-party') "orcaslicer-$a.tar"
  if (-not (Test-Path -LiteralPath $otar)) { $otar = '' }
  if (-not $script:WantOrca) { $otar = '' }
  if (-not $script:WantCam) { $cam = '' }
  if (-not $cam -and -not $otar) { return $false }
  $why = Put-Override $source $s
  if ($why) { Note $why; Note 'The camera add-on and the full OrcaSlicer were not added.'; return $false }
  if ($cam) {
    Step 'Adding the camera add-on from the USB stick'
    $why = Add-Camera $source $s $a $cam
    if ($why) { Note "The camera add-on was not added: $why. printfarm is installed without it." } else { Note "ffmpeg $($script:CamVer) is in the folder addons." }
  }
  $orca = $false
  if ($otar) {
    Step 'Adding the full OrcaSlicer in the browser from the USB stick'
    $why = Add-Orca $otar
    if ($why) { Note "The full OrcaSlicer was not added: $why. printfarm is installed without it." } else { $orca = $true }
  }
  return $orca
}

# A new install with the line asks for the camera add-on and the full OrcaSlicer, with the Linux installer's texts and
# defaults: the camera yes, the full OrcaSlicer no; Enter alone gives the recommended. Without a keyboard the
# recommended choices apply. PRINTFARM_ADDONS (none, camera, orca, camera,orca) answers ahead (operator 2026-12-18).
function YN($def, $q) {
  while ($true) {
    $a = Read-Host "    $q Type y or n and press Enter, or press Enter for $(if ($def -eq 'y') { 'yes' } else { 'no' })"
    switch ($a) { '' { return ($def -eq 'y') } { $_ -in 'y', 'yes' } { return $true } { $_ -in 'n', 'no' } { return $false } default { Note 'Type y or n.' } }
  }
}
function Ask-Addons($dir) {
  # Automatic slicing is the default only where it fits, as on Linux: 2 GB of memory in Docker and 2.5 GB free
  $slWhy = ''
  $mem = Dk info --format '{{.MemTotal}}'
  # Room is not judged by the folder's drive: Docker Desktop keeps its images on a disk of its own, which Room-Check
  # reads when printfarm's image is in place
  if ("$mem" -match '^[0-9]+$' -and [long]$mem -lt 1800000000) { $slWhy = "it needs at least 2 GB of memory in Docker, and Docker has $([Math]::Round([long]$mem / 1000000000, 1)) GB." }
  $slDef = -not $slWhy
  $script:WantSlicing = $slDef; $script:WantCam = $true; $script:WantOrca = $false
  if ($null -ne $env:PRINTFARM_ADDONS) {
    $script:WantSlicing = $false; $script:WantCam = $false
    foreach ($a in ($env:PRINTFARM_ADDONS -split ',')) {
      switch ($a.Trim()) { 'slicing' { $script:WantSlicing = $true } 'camera' { $script:WantCam = $true } 'orca' { $script:WantOrca = $true } 'none' { } '' { }
        default { Fail @("PRINTFARM_ADDONS knows: none, slicing, camera, orca (got: $a).", 'Nothing was installed.') } }
    }
    return
  }
  if (-not $script:HaveKeyboard) {
    if ($slDef) { Note 'Add-ons: automatic slicing and the camera, as recommended (nobody is at the keyboard, so nothing is asked).' }
    else { Note "Add-ons: the camera, as recommended (nobody is at the keyboard, so nothing is asked). Not automatic slicing: $slWhy" }
    return
  }
  Step 'Add-ons'
  Note 'printfarm works without add-ons, and each can be added later with this line and PRINTFARM_ADD. Recommended:'
  Note "  Automatic slicing: $(if ($slDef) { 'yes' } else { 'no' }). printfarm makes the print file itself from a 3D model."
  if ($slWhy) { Note "    Why not: $slWhy" }
  Note '  The camera: yes. Pictures from X1, H2 and P2S printers (P1 and A1 do not need it).'
  Note '  The full OrcaSlicer in the browser: no. For those who want to fix a model by hand.'
  Note "    It needs about $OrcaMemGb GB of memory in Docker."
  Note '1) Use the recommended choices'
  Note '2) Let me choose'
  while ($true) {
    $choice = Read-Host '    Type a number and press Enter, or press Enter for 1'
    if ($choice -eq '' -or $choice -eq '1') { return }
    if ($choice -eq '2') { break }
    Note 'Type 1 or 2.'
  }
  $script:WantSlicing = YN $(if ($slDef) { 'y' } else { 'n' }) 'Add automatic slicing (about 230 MB, and OrcaSlicer about 200 MB at its first start)?'
  $script:WantCam = YN 'y' 'Add the camera (ffmpeg, about 60 MB)?'
  $script:WantOrca = YN 'n' "Add the full OrcaSlicer in the browser (about 1.3 GB, and about $OrcaMemGb GB of memory)?"
}
# After the image is fetched: what Ask-Addons chose. A problem with an add-on never stops the installation.
function Net-Extras($source, $dir) {
  Room-Check
  if ($script:WantSlicing) {
    # Add-Slicing is the PRINTFARM_ADD = slicing of a printfarm already installed: a stop of its own (it says what went
    # wrong) never ends this installation
    $script:InInstall = $true
    try { Add-Slicing $source $dir } catch { Note 'Automatic slicing was not added. printfarm is installed without it. Later: PRINTFARM_ADD = slicing' }
    finally { $script:InInstall = $false; Set-Location $dir }
  }
  if (-not $script:WantCam -and -not $script:WantOrca) { return $false }
  $arch = Docker-Arch
  if (-not $arch) { Note 'Docker runs on a processor the add-ons are not made for, so none was added.'; return $false }
  $why = Put-Override $source $null
  if ($why) { Note $why; Note 'The add-ons were not added.'; return $false }
  if ($script:WantCam) {
    Step 'Adding the camera add-on'
    $why = Add-Camera $source $null $arch ''
    if ($why) { Note "The camera add-on was not added: $why. printfarm is installed without it. Later: PRINTFARM_ADD = camera" }
    else { Note "ffmpeg $($script:CamVer) is in the folder addons." }
  }
  if ($script:WantOrca) {
    Step 'Adding the full OrcaSlicer in the browser'
    $why = Add-Orca ''
    if ($why) { Note "The full OrcaSlicer was not added: $why. printfarm is installed without it. Later: PRINTFARM_ADD = orca" }
    else { return $true }
  }
  return $false
}

function Install-Printfarm {
  $source = if ($env:PRINTFARM_INSTALL_SOURCE) { $env:PRINTFARM_INSTALL_SOURCE } else { 'https://raw.githubusercontent.com/graabror/printfarm/main/packaging/docker' }
  $dir = if ($env:PRINTFARM_DIR) { $env:PRINTFARM_DIR } else { Join-Path $HOME 'printfarm' }
  $port = if ($env:PRINTFARM_HOST_PORT) { $env:PRINTFARM_HOST_PORT } else { '8000' }
  if ($port -notmatch '^[0-9]+$') { Fail @('PRINTFARM_HOST_PORT must be a number, for example 8000.') }

  Step 'Checking Docker'
  if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    Fail @('Docker is not installed on this machine.', 'Install Docker Desktop first: https://docs.docker.com/get-started/get-docker/', 'Then paste the same line again.')
  }
  Dk-Quiet info
  if ($LASTEXITCODE -ne 0) {
    Fail @('Docker is installed, but it does not answer.', 'Start Docker Desktop and wait until it says it is running. Then paste the same line again.')
  }
  $version = (Dk compose version --short) -replace '^v', ''
  if (-not $version) { Fail @('Docker Compose is missing.', 'Update Docker Desktop and paste the same line again.') }
  $parts = $version.Split('.')
  if ([int]$parts[0] -lt 2 -or ([int]$parts[0] -eq 2 -and [int]$parts[1] -lt 24)) {
    Fail @("Docker Compose $version is too old. printfarm needs 2.24 or newer.", 'Update Docker Desktop and paste the same line again.')
  }
  Note "Docker Compose $version"
  if ($env:PRINTFARM_ADD) {
    $add = $env:PRINTFARM_ADD
    Remove-Item Env:PRINTFARM_ADD  # read once: a later run of the install line in this window installs, as usual
    if (@('slicing', 'camera', 'orca') -notcontains $add) { Fail @("PRINTFARM_ADD knows these add-ons: slicing, camera, orca (got: $add).") }
    if ($add -eq 'slicing') { Add-Slicing $source $dir } else { Add-Later $source $dir $add }
    return
  }

  Step "Folder: $dir"
  New-Item -ItemType Directory -Force -Path $dir | Out-Null
  Set-Location $dir
  # Never take over a printfarm that is installed another way or in another folder.
  if ((Test-Path 'compose.yaml') -and -not (Select-String -Path 'compose.yaml' -Pattern '^\s*image:\s*"?ghcr\.io/graabror/printfarm:' -Quiet)) {
    Fail @("There is a printfarm in $dir already, installed from files.", 'It is updated under Settings > Update in the app, not with this line.', 'To install a second one beside it, choose another folder and port with PRINTFARM_DIR and PRINTFARM_HOST_PORT.')
  }
  $project = if ($env:COMPOSE_PROJECT_NAME) { $env:COMPOSE_PROJECT_NAME } else { 'printfarm' }
  $elsewhere = Dk ps -a --filter "label=com.docker.compose.project=$project" --format '{{.Labels}}' |
    ForEach-Object { if ($_ -match '(?:^|,)com\.docker\.compose\.project\.working_dir=([^,]*)') { $Matches[1] } } | Select-Object -First 1
  if ($elsewhere -and ((Resolve-Path $elsewhere -ErrorAction SilentlyContinue).Path -ne (Get-Location).Path)) {
    Fail @("Docker already runs a printfarm from another folder: $elsewhere", 'This line would replace it, so nothing was done.', 'To update that one, set $env:PRINTFARM_DIR to that folder first, or use Settings > Update in the app if it was installed from files.')
  }
  New-Item -ItemType Directory -Force -Path 'data' | Out-Null
  $from = $env:PRINTFARM_INSTALL_FROM
  # A port set in .env stays when none is given here, and the health check uses it (Kvalitet 2 L1); the last
  # PRINTFARM_HOST_PORT line counts, as for Docker Compose, and one that is not a number stops the run here.
  if (Test-Path '.env') {
    if (-not $env:PRINTFARM_HOST_PORT) {
      $l = Get-Content '.env' | Where-Object { $_ -match '^PRINTFARM_HOST_PORT=' } | Select-Object -Last 1
      $v = if ($l) { ($l -split '=', 2)[1] } else { '' }
      if ($v -ne '' -and $v -notmatch '^[0-9]+$') { Fail @("PRINTFARM_HOST_PORT in .env is not a number: $v.", 'Correct it and run this again.', 'Nothing was changed.') }
      if ($v -ne '') { $port = $v }
    }
    # .env is kept as it was until the new image is in place: Fail puts it back (Kvalitet 2 L1).
    Copy-Item -Force -LiteralPath '.env' -Destination '.env.before-install'
    $script:EnvKeep = Join-Path (Get-Location) '.env.before-install'
    # A version hold (PRINTFARM_TAG) this run was not given is taken out (operator 2026-12-22), so the newest is
    # fetched; Env-Done names it once the image is in place.
    $l = Get-Content '.env' | Where-Object { $_ -match '^PRINTFARM_TAG=.' } | Select-Object -Last 1
    if ($l -and ($from -or -not $env:PRINTFARM_TAG)) {
      $script:OldTagGone = ($l -split '=', 2)[1]
      $rest = @(Get-Content '.env' | Where-Object { $_ -notmatch '^PRINTFARM_TAG=' })
      [IO.File]::WriteAllText((Join-Path (Get-Location) '.env'), (($rest -join "`n") + "`n"), (New-Object System.Text.UTF8Encoding $false))
    }
  }
  # A new install is one without printfarm.env: only then is the login asked, before anything is fetched.
  $script:WantSlicing = $false; $script:WantCam = $false; $script:WantOrca = $false; $script:InInstall = $false
  if (-not (Test-Path 'printfarm.env')) { Ask-Login; if (-not $from) { Ask-Addons $dir } }
  $stick = $null
  if ($from) { $stick = Stick-Files $from $port }
  $fetchedCompose = $false
  foreach ($f in 'compose.yaml', 'printfarm.env', 'slicer.version') {
    if ($stick) { break }
    # slicer.version: the pin of the slicer this compose.yaml names, for adding slicing later. It goes with
    # compose.yaml: fetched, and replaced if there, only when compose.yaml is fetched new, so it is never stale.
    if ($f -eq 'slicer.version' -and -not $fetchedCompose) { continue }
    if ($f -ne 'slicer.version' -and (Test-Path $f)) { Note "$f is here already and is left as it is."; continue }
    $src = if ($f -eq 'compose.yaml') { 'compose.ghcr.yaml' } else { $f }
    try { Invoke-WebRequest -UseBasicParsing -Uri "$source/$src" -OutFile "$f.part" }
    catch { Fail @("Could not fetch $src.", "Is this machine online? Tried: $source/$src") }
    Move-Item -Force "$f.part" $f
    if ($f -eq 'compose.yaml') { $fetchedCompose = $true }
    Note "$f fetched."
    if ($f -eq 'printfarm.env' -and $script:Login) {
      $env_lines = @(Get-Content 'printfarm.env' | Where-Object { $_ -notmatch '^PRINTFARM_REQUIRE_LOGIN=' }) + "PRINTFARM_REQUIRE_LOGIN=$($script:Login)"
      Set-Content -Path 'printfarm.env' -Value $env_lines -Encoding ascii
    }
  }
  # Before 1.0.16 compose.yaml published the port on IPv6 as well, where Docker hands connections on from its own
  # gateway, a local address (security review 2026-12-10, M3). The line as it was shipped becomes IPv4 only; a line
  # someone changed is left alone.
  $oldPortLine = '^(\s*-\s*")(\$\{PRINTFARM_HOST_PORT:-8000\}|8000):8000"\s*$'
  $composeLines = @(Get-Content 'compose.yaml')
  if ($composeLines | Where-Object { $_ -match $oldPortLine }) {
    $composeLines = $composeLines | ForEach-Object { if ($_ -match $oldPortLine) { "$($Matches[1])0.0.0.0:$($Matches[2]):8000`"" } else { $_ } }
    [IO.File]::WriteAllLines((Join-Path (Get-Location) 'compose.yaml'), [string[]]$composeLines, (New-Object Text.UTF8Encoding $false))
    Note "compose.yaml: the port is now published on IPv4 only (0.0.0.0), as since 1.0.16."
  }
  if (-not $stick -and ($port -ne '8000' -or $env:PRINTFARM_TAG)) {
    $lines = @()
    if ($port -ne '8000') { $lines += "PRINTFARM_HOST_PORT=$port" }
    if ($env:PRINTFARM_TAG) { $lines += "PRINTFARM_TAG=$($env:PRINTFARM_TAG)" }
    if (Test-Path '.env') { $lines += Get-Content '.env' | Where-Object { $_ -notmatch '^(PRINTFARM_HOST_PORT|PRINTFARM_TAG)=' } }
    Set-Content -Path '.env' -Value $lines -Encoding ascii
  }

  $slicerAdded = $false
  $orcaAdded = $false
  if ($stick) {
    $slicerAdded = Stick-Images $stick
    Env-Done
    $orcaAdded = Stick-Extras $source $stick
  } else {
    Step 'Fetching printfarm'
    docker compose pull printfarm | Out-Host
    if ($LASTEXITCODE -ne 0) { Fail @('Could not fetch the image from ghcr.io.', 'Is this machine online?') }
    Env-Done
    $orcaAdded = Net-Extras $source $dir
  }

  Step 'Starting printfarm'
  if ($slicerAdded) {
    docker compose up -d slicer
    if ($LASTEXITCODE -ne 0) { Note "The slicer did not start. See: cd `"$dir`"; docker compose logs slicer" }
  }
  if ($orcaAdded) {
    docker compose up -d orca-gui orca-gate
    if ($LASTEXITCODE -ne 0) { Note "The full OrcaSlicer did not start. See: cd `"$dir`"; docker compose logs orca-gui" }
  }
  docker compose up -d printfarm
  if ($LASTEXITCODE -ne 0) {
    Fail @('printfarm did not start.', 'If the message above says the port is in use, choose another first, for example:', '$env:PRINTFARM_HOST_PORT = "8080"', 'and paste the line again.')
  }
  $ok = $false
  foreach ($i in 1..60) {
    try { Invoke-WebRequest -UseBasicParsing -Uri "http://127.0.0.1:$port/healthz" -TimeoutSec 3 | Out-Null; $ok = $true; break }
    catch { Start-Sleep -Seconds 2 }
  }
  if (-not $ok) {
    Fail @('printfarm was started, but did not answer within two minutes.', "See what it says: cd `"$dir`"; docker compose logs --tail 50 printfarm")
  }

  # A first run that stopped after printfarm.env was written (the port in use, say) leaves no administrator; the
  # next run is then not a new install by printfarm.env alone. The app says whether there is one (Kvalitet L1).
  $script:HasAdmin = 'unknown'
  if (-not $script:Login) {
    $line = Get-Content 'printfarm.env' -ErrorAction SilentlyContinue | Where-Object { $_ -match '^PRINTFARM_REQUIRE_LOGIN=(off|remote|all)$' } | Select-Object -Last 1
    if ($line) { $script:Login = ($line -split '=', 2)[1] }
  }
  if ($script:Login -and $script:Login -ne 'off') {
    Dk-Quiet compose exec -T printfarm printfarm has-admin
    if ($LASTEXITCODE -eq 0) { $script:HasAdmin = 'yes' }
    elseif ($LASTEXITCODE -eq 1) {
      $script:HasAdmin = 'no'
      if (-not $script:Admin) { Step 'printfarm has no administrator yet'; $script:Admin = Ask-AdminName }
    }
  }
  if ($script:Admin -and $script:HasAdmin -ne 'yes') {
    if ($env:PRINTFARM_ADMIN_PASSWORD) {
      Step "Making the administrator `"$($script:Admin)`""
      docker compose exec -T -e PRINTFARM_ADMIN_PASSWORD printfarm printfarm create-admin --username $script:Admin
      $script:AdminOk = ($LASTEXITCODE -eq 0)
    } elseif ($script:HaveKeyboard) {
      Step "Making the administrator `"$($script:Admin)`""
      Note 'Choose a password of at least 10 characters. Nothing is shown while you type.'
      foreach ($try in 1..3) {
        docker compose exec printfarm printfarm create-admin --username $script:Admin
        if ($LASTEXITCODE -eq 0) { $script:AdminOk = $true; break }
        if ($try -lt 3) { Note 'Try again.' }
      }
    }
  }

  $addr = $null
  try {
    $addr = (Get-NetIPConfiguration | Where-Object { $_.IPv4DefaultGateway } | Select-Object -First 1).IPv4Address.IPAddress
  } catch { }
  Setup-Helper $source $stick
  Step 'printfarm is running'
  Note "On this machine:         http://localhost:$port"
  if ($addr) { Note "From other devices:      http://${addr}:$port" }
  Login-Result $dir
  Note 'Open the address above. Go to Settings > Printers to add printers.'
  Note "Everything is in $dir. Your data is in $(Join-Path $dir 'data'): keep it."
}

# What the installation said goes on the screen and, at the end, into install-log.txt in printfarm's folder, so that
# it can be read afterwards (install test 2026-12-20: "where do I find the log for what was installed?"). Passwords
# are never shown, so never in it; PowerShell's own header (user and computer names) and the computer's address on
# the network are left out.
$logDir = if ($env:PRINTFARM_DIR) { $env:PRINTFARM_DIR } else { Join-Path $HOME 'printfarm' }
$logTmp = Join-Path ([IO.Path]::GetTempPath()) ('printfarm-install-' + [Guid]::NewGuid().ToString('N') + '.txt')
$logOn = $false
try { Start-Transcript -Path $logTmp -Force | Out-Null; $logOn = $true } catch { }
$failed = $null
try { Install-Printfarm } catch { $failed = $_ } finally {
  Restore-Env  # a stop with Ctrl-C before the image is in place leaves .env as it was
  if ($logOn) {
    try { Stop-Transcript | Out-Null } catch { }
    try {
      if ((Test-Path -LiteralPath $logDir) -and (Test-Path -LiteralPath $logTmp)) {
        $all = @(Get-Content -LiteralPath $logTmp)
        $marks = @(for ($i = 0; $i -lt $all.Count; $i++) { if ($all[$i] -match '^\*{10,}$') { $i } })
      # Only between PowerShell's header and footer (they hold the user's and the computer's names); without them, no log
      if ($marks.Count -ge 3) {
        $first = $marks[1] + 1
        $last = $marks[2] - 1
        # The home folder as ~, also as Docker Desktop writes it (C:/Users/<name>, /run/desktop/mnt/host/c/Users/<name>),
        # and the administrator's name replaced, so the log still shows whether one was made
        $homeRx = [regex]::Escape($HOME)
        $leafRx = '(?i)([\\/]Users[\\/])' + [regex]::Escape((Split-Path -Leaf $HOME)) + '(?=[\\/]|\s|$|[":''])'
        $adminName = "$($script:Admin)"
        $body = if ($last -ge $first) { @($all[$first..$last] |
          Where-Object { $_ -notmatch 'From other devices:|^(Username|RunAs User|Machine|Host Application):' } |
          ForEach-Object {
            $l = ($_ -replace $homeRx, '~') -replace $leafRx, '$1~'
            if ($adminName) { $l = $l.Replace("`"$adminName`"", '[name left out]').Replace("Administrator: $adminName ", 'Administrator: [name left out] ') }
            $l
          }) } else { @() }
        $head = "=== printfarm install-docker.ps1, $(Get-Date -Format 'yyyy-MM-dd HH:mm'), on Windows, ended with $(if ($failed) { 1 } else { 0 })"
        Add-Content -LiteralPath (Join-Path $logDir 'install-log.txt') -Value (@($head) + $body + '') -Encoding UTF8
        Note "The log of this installation: $(Join-Path $logDir 'install-log.txt')"
      }
      }
    } catch { }
    Remove-Item -LiteralPath $logTmp -Force -ErrorAction SilentlyContinue
  }
}
if ($failed) { throw $failed }
