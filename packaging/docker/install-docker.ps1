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
# Keep it in step with install-docker.sh.
$ErrorActionPreference = 'Stop'

function Step($t) { Write-Host ""; Write-Host "==> $t" }
function Note($t) { Write-Host "    $t" }
function Fail($lines) {
  Write-Host ""
  Write-Host "!!  $($lines[0])" -ForegroundColor Red
  foreach ($l in $lines[1..($lines.Count)]) { if ($l) { Write-Host "    $l" } }
  throw "printfarm was not installed."
}

$script:Login = ''; $script:Admin = ''; $script:AdminOk = $false
$script:HaveKeyboard = [Environment]::UserInteractive -and -not [Console]::IsInputRedirected

# Who must log in, new install only: the same choices and default as the Linux installer
# (packaging/usb/installer.sh, ask_login). The administrator is made at the end by "printfarm create-admin" in the
# container, which asks for the password itself, without echo.
function Ask-AdminName {
  # Enter alone skips it: the end says how to make one later (Kvalitet round 3).
  $admin = if ($env:PRINTFARM_INSTALL_ADMIN) { $env:PRINTFARM_INSTALL_ADMIN } else { '' }
  if ($admin -or -not $script:HaveKeyboard) { return $admin }
  while ($true) {
    $admin = Read-Host '    User name for the first administrator (Enter alone: none now, make one later)'
    if (-not $admin) { return '' }
    if ($admin -match '^[A-Za-z0-9._@-]{2,64}$') { return $admin }
    Note 'Use 2 to 64 letters, digits, dot, dash, underscore or @, without spaces.'
  }
}

function Ask-Login {
  Step 'Who must log in to printfarm?'
  $login = if ($env:PRINTFARM_INSTALL_LOGIN) { $env:PRINTFARM_INSTALL_LOGIN } else { '' }
  if ($login -and $login -notin @('off', 'remote', 'all')) { Fail @("PRINTFARM_INSTALL_LOGIN must be off, remote or all (got: $login).") }
  Note 'On Docker Desktop every device may look like part of the local network. If printfarm can be'
  Note 'reached from outside your network, choose 3.'
  if (-not $login -and $script:HaveKeyboard) {
    Note '1) Nobody. Every device on the network is an administrator. Only for a closed printer network.'
    Note '2) Only from outside. The local network needs no password, everything else must log in.'
    Note '3) Everyone must log in.'
    while (-not $login) {
      $choice = Read-Host '    Type the number and press Enter (Enter alone gives 2)'
      switch ($choice) { '1' { $login = 'off' } '' { $login = 'remote' } '2' { $login = 'remote' } '3' { $login = 'all' } default { Note 'Type 1, 2 or 3.' } }
    }
  } elseif (-not $login) {
    $login = 'remote'
    Note 'Cannot ask (no keyboard). Using: only from outside.'
  }
  $admin = ''
  if ($login -ne 'off') { $admin = Ask-AdminName }
  switch ($login) {
    'off' { Note 'Chosen: nobody logs in. Every device on the network is an administrator and can change everything.' }
    'remote' { Note 'Chosen: login only from outside the local network.' }
    'all' { Note 'Chosen: everyone logs in.' }
  }
  if ($admin) { Note "The administrator `"$admin`" is made at the end." }
  $script:Login = $login; $script:Admin = $admin
}

function Login-Result($dir) {
  $cmd = "cd `"$dir`"; docker compose exec printfarm printfarm create-admin"
  switch ($script:Login) {
    'off' { Note 'Login: nobody logs in. Every device on the network can use printfarm.' }
    'remote' { Note 'Login: only from outside the local network.' }
    'all' { Note 'Login: everyone logs in.' }
    default { return }
  }
  if ($script:AdminOk) { Note "Administrator: $($script:Admin) (with the password you chose)." }
  elseif ($script:HasAdmin -eq 'yes') { }
  elseif ($script:Login -eq 'all') { Note "NOTE: no administrator was made, so nobody can log in yet. Make one: $cmd" }
  elseif ($script:Login -eq 'remote') { Note "No administrator was made. To log in from outside, make one: $cmd" }
  else { Note "No administrator was made. Settings for the whole farm need one: $cmd" }
  # Or in the browser, with the one-time setup code (app/setup_code.py).
  if (-not $script:AdminOk -and $script:HasAdmin -ne 'yes') {
    Note "Or in a browser: Log in, then `"Make the first administrator`" with the code from: $($cmd -replace 'create-admin$', 'setup-code')"
  }
  Note "To change who must log in: PRINTFARM_REQUIRE_LOGIN in $(Join-Path $dir 'printfarm.env'), then: docker compose up -d"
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
  $arch = switch ((docker info --format '{{.Architecture}}' 2>$null)) { 'x86_64' { 'amd64' } 'amd64' { 'amd64' } 'aarch64' { 'arm64' } 'arm64' { 'arm64' } default { '' } }
  if (-not $arch) { Fail @('Docker runs on a processor printfarm''s slicer is not made for.', 'Nothing was changed.') }
  $pin = $sv.images.$arch
  if (-not $pin) { Fail @("slicer.version pins no slicer image for $arch.", 'Nothing was changed.') }
  if ($want -ne $sv.version) { Fail @("The tag v$want pins slicer $($sv.version), not $want, so the slicer cannot be matched.", 'Adding slicing needs a newer printfarm first: move compose.yaml aside and paste the install line again, which updates printfarm.', 'Nothing was changed.') }
  $img = "ghcr.io/graabror/printfarm-slicer:$($sv.version)"
  $profiles = ''
  if (Test-Path '.env') { $line = Get-Content '.env' | Where-Object { $_ -match '^COMPOSE_PROFILES=' } | Select-Object -Last 1; if ($line) { $profiles = ($line -split '=', 2)[1] } }
  $onProfile = (",$profiles," -like '*,slicer,*')
  $have = (docker image inspect --format '{{.Id}}' $img 2>$null)
  $hasUrl = Select-String -Path 'printfarm.env' -Pattern '^PRINTFARM_SLICER_URL=' -Quiet
  if ($have -eq $pin -and $onProfile -and $hasUrl) { Note "Automatic slicing is added already (slicer $($sv.version)). Nothing was changed."; return }
  Note 'Adding the slicer restarts printfarm for about a minute. Prints in progress carry on at the printers.'
  if ($have -ne $pin) {
    Note "Fetching the slicer image $img (about 230 MB)"
    docker compose --profile slicer pull slicer
    if ($LASTEXITCODE -ne 0) { Fail @("Could not fetch the slicer image $img from ghcr.io.", 'Either this machine is not online, or this slicer is not published yet (just after a new version is made, it can take a while): try again later.', 'Nothing was changed.') }
    if ((docker image inspect --format '{{.Id}}' $img 2>$null) -ne $pin) {
      docker image rm $img *> $null
      Fail @("The slicer image fetched is not the one pinned ($pin), so it was removed again.", 'Nothing else was changed.')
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
  Note 'Starting the slicer, and restarting printfarm so that it uses it'
  docker compose up -d
  if ($LASTEXITCODE -ne 0) { Fail @('Docker Compose could not start the slicer.', "See: cd `"$dir`"; docker compose logs slicer") }
  Step 'Automatic slicing is added'
  Note "Slicer $($sv.version) in $dir, with its data in $(Join-Path $dir 'slicer-data')."
  Note 'Added: the slicer''s address and key in printfarm.env, and the slicer profile in .env.'
  Note 'Nothing else was changed: your printers, jobs, files, users and settings are as they were.'
  Note 'The first start of the slicer fetches OrcaSlicer from GitHub (about 200 MB), which takes a few minutes.'
  Note 'Settings > Slicing shows when it is ready.'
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
  docker info *> $null
  if ($LASTEXITCODE -ne 0) {
    Fail @('Docker is installed, but it does not answer.', 'Start Docker Desktop and wait until it says it is running. Then paste the same line again.')
  }
  $version = (docker compose version --short 2>$null) -replace '^v', ''
  if (-not $version) { Fail @('Docker Compose is missing.', 'Update Docker Desktop and paste the same line again.') }
  $parts = $version.Split('.')
  if ([int]$parts[0] -lt 2 -or ([int]$parts[0] -eq 2 -and [int]$parts[1] -lt 24)) {
    Fail @("Docker Compose $version is too old. printfarm needs 2.24 or newer.", 'Update Docker Desktop and paste the same line again.')
  }
  Note "Docker Compose $version"
  if ($env:PRINTFARM_ADD) {
    $add = $env:PRINTFARM_ADD
    Remove-Item Env:PRINTFARM_ADD  # read once: a later run of the install line in this window installs, as usual
    if ($add -ne 'slicing') { Fail @("PRINTFARM_ADD knows one add-on: slicing (got: $add).") }
    Add-Slicing $source $dir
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
  $elsewhere = docker ps -a --filter "label=com.docker.compose.project=$project" --format '{{.Label "com.docker.compose.project.working_dir"}}' 2>$null | Select-Object -First 1
  if ($elsewhere -and ((Resolve-Path $elsewhere -ErrorAction SilentlyContinue).Path -ne (Get-Location).Path)) {
    Fail @("Docker already runs a printfarm from another folder: $elsewhere", 'This line would replace it, so nothing was done.', 'To update that one, set $env:PRINTFARM_DIR to that folder first, or use Settings > Update in the app if it was installed from files.')
  }
  New-Item -ItemType Directory -Force -Path 'data' | Out-Null
  # A new install is one without printfarm.env: only then is the login asked, before anything is fetched.
  if (-not (Test-Path 'printfarm.env')) { Ask-Login }
  $fetchedCompose = $false
  foreach ($f in 'compose.yaml', 'printfarm.env', 'slicer.version') {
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
  if ($port -ne '8000' -or $env:PRINTFARM_TAG) {
    $lines = @()
    if ($port -ne '8000') { $lines += "PRINTFARM_HOST_PORT=$port" }
    if ($env:PRINTFARM_TAG) { $lines += "PRINTFARM_TAG=$($env:PRINTFARM_TAG)" }
    if (Test-Path '.env') { $lines += Get-Content '.env' | Where-Object { $_ -notmatch '^(PRINTFARM_HOST_PORT|PRINTFARM_TAG)=' } }
    Set-Content -Path '.env' -Value $lines -Encoding ascii
  }

  Step 'Fetching printfarm'
  docker compose pull printfarm
  if ($LASTEXITCODE -ne 0) { Fail @('Could not fetch the image from ghcr.io.', 'Is this machine online?') }

  Step 'Starting printfarm'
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
    docker compose exec -T printfarm printfarm has-admin *> $null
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
  Step 'printfarm is running'
  Note "On this machine:         http://localhost:$port"
  if ($addr) { Note "From other devices:      http://${addr}:$port" }
  Login-Result $dir
  Note 'Next: open the address and add printers under Settings > Printers.'
  Note "Everything is in $dir. Your data is in $(Join-Path $dir 'data'): keep it."
}

Install-Printfarm
