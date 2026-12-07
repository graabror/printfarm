# Installs printfarm with Docker Compose in Windows, from the images on ghcr.io
# (docs/operations/install-docker.md). One line in PowerShell:
#
#   irm https://raw.githubusercontent.com/graabror/printfarm/main/packaging/docker/install-docker.ps1 | iex
#
# It needs Docker Desktop, running, and asks nothing. It makes the folder "printfarm" in your user folder,
# puts compose.yaml and printfarm.env there, fetches the image and starts printfarm on port 8000. Run again,
# it fetches the newest image and starts it; compose.yaml, printfarm.env and the data are left as they are.
#
# Other choices, set before the line: $env:PRINTFARM_DIR (the folder), $env:PRINTFARM_HOST_PORT (the port on
# this machine) and $env:PRINTFARM_TAG (a version instead of the newest).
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

  Step "Folder: $dir"
  New-Item -ItemType Directory -Force -Path $dir | Out-Null
  Set-Location $dir
  # Never take over a printfarm that is installed another way or in another folder.
  if ((Test-Path 'compose.yaml') -and -not (Select-String -Path 'compose.yaml' -Pattern 'ghcr.io/graabror/printfarm' -Quiet)) {
    Fail @("There is a printfarm in $dir already, installed from files.", 'It is updated under Settings > Update in the app, not with this line.', 'To install a second one beside it, choose another folder and port with PRINTFARM_DIR and PRINTFARM_HOST_PORT.')
  }
  $project = if ($env:COMPOSE_PROJECT_NAME) { $env:COMPOSE_PROJECT_NAME } else { 'printfarm' }
  $elsewhere = docker ps -a --filter "label=com.docker.compose.project=$project" --format '{{.Label "com.docker.compose.project.working_dir"}}' 2>$null | Select-Object -First 1
  if ($elsewhere -and ((Resolve-Path $elsewhere -ErrorAction SilentlyContinue).Path -ne (Get-Location).Path)) {
    Fail @("Docker already runs a printfarm from another folder: $elsewhere", 'This line would replace it, so nothing was done.', 'To update that one, set $env:PRINTFARM_DIR to that folder first, or use Settings > Update in the app if it was installed from files.')
  }
  New-Item -ItemType Directory -Force -Path 'data' | Out-Null
  foreach ($f in 'compose.yaml', 'printfarm.env') {
    if (Test-Path $f) { Note "$f is here already and is left as it is."; continue }
    $src = if ($f -eq 'compose.yaml') { 'compose.ghcr.yaml' } else { $f }
    try { Invoke-WebRequest -UseBasicParsing -Uri "$source/$src" -OutFile "$f.part" }
    catch { Fail @("Could not fetch $src.", "Is this machine online? Tried: $source/$src") }
    Move-Item -Force "$f.part" $f
    Note "$f fetched."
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

  $addr = $null
  try {
    $addr = (Get-NetIPConfiguration | Where-Object { $_.IPv4DefaultGateway } | Select-Object -First 1).IPv4Address.IPAddress
  } catch { }
  Step 'printfarm is running'
  Note "On this machine:         http://localhost:$port"
  if ($addr) { Note "From other devices:      http://${addr}:$port" }
  Note 'Next: open the address and add printers under Settings > Printers.'
  Note "Everything is in $dir. Your data is in $(Join-Path $dir 'data'): keep it."
}

Install-Printfarm
