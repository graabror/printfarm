# Update helper for printfarm in Docker Desktop on a Windows PC (docs/operations/update.md, "A Mac or a Windows PC").
# The same as printfarm-update-desktop on a Mac: keep the two in step.
#
# install-docker.ps1 puts it in printfarm's folder (%USERPROFILE%\printfarm) and runs it with -Install, which puts a
# shortcut in this user's Startup folder and starts it now. It then runs hidden while the user is logged in, as the
# user, who runs Docker Desktop anyway; it needs no administrator. Every 3 seconds it looks for a request the app
# wrote under data\updates\approved (app/updates.py):
# - usb.json: "Check USB stick". The container sees no USB stick in Windows, so this copies the update file for this
#   processor (printfarm-update\printfarm-update-<version>-docker-<arch>.tar) from each USB or internal drive but the system drive into
#   data\updates\usb, and answers in data\updates\usb\done.json. A slicer file on the stick (slicer\ or printfarm-update\,
#   printfarm-slicer-<version>-<arch>.tar) is kept in .update-work\ beside this file, where the app cannot write, for the
#   slicer switch after the update, and the OrcaSlicer AppImage beside it goes to slicer-data\. The app then checks the
#   update file's signature, as for an upload.
# - request.json: "Install", as printfarm-update on Linux: asks the app which package was approved, copies it into
#   .update-work\, has a new container from the image that runs check that copy without a network (signature,
#   checksum, setup, processor, version), loads the new image as ghcr.io/graabror/printfarm:<tag> and :latest (the one
#   before stays as :previous), takes a PRINTFARM_TAG out of .env, and restarts printfarm; nothing holds the version
#   afterwards. If it is not "healthy" within 2 minutes: :latest back on the previous image, the previous .env, and a
#   restore from the copy the app took before the approval. Then the slicer, as on Linux.
# - slicer.json: "Update the slicer" or "Go back" under Settings > Slicing.
# The results go to data\updates\status.json and slicer-status.json, which the app shows, and to update-helper.log.
#
# Everything under data\ can be written by the app, so nothing there is trusted: the answer from the app is read as
# plain values, links are refused, and the package that is installed is the copy that was checked.
param([switch]$Install, [switch]$Uninstall, [switch]$Once)
$ErrorActionPreference = 'Stop'
$Dir = if ($env:PRINTFARM_DIR) { $env:PRINTFARM_DIR } else { Split-Path -Parent $MyInvocation.MyCommand.Path }
$Img = 'ghcr.io/graabror/printfarm'
$SImg = 'ghcr.io/graabror/printfarm-slicer'
$Self = Join-Path $Dir 'printfarm-update-desktop.ps1'
$Startup = Join-Path ([Environment]::GetFolderPath('Startup')) 'printfarm update helper.lnk'
$PidFile = Join-Path $Dir '.update-helper.pid'
$Work = Join-Path $Dir '.update-work'
$Upd = Join-Path $Dir 'data\updates'
$Utf8 = New-Object System.Text.UTF8Encoding $false

function Log($t) {
  try { Add-Content -LiteralPath (Join-Path $Dir 'update-helper.log') -Value "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') $t" -Encoding UTF8 } catch { }
}
function Dk {
  $eap = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
  try { & docker @args 2>$null } finally { $ErrorActionPreference = $eap }
}
function Dk-Quiet {
  $eap = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
  try { & docker @args *> $null } finally { $ErrorActionPreference = $eap }
}
function Dk-All {  # docker's output and errors as one text (at most 200 lines of 2000 characters), and $LASTEXITCODE
  $eap = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
  try {
    return ((& docker @args 2>&1 | Select-Object -First 200 | ForEach-Object { $l = "$_"; if ($l.Length -gt 2000) { $l.Substring(0, 2000) } else { $l } }) -join "`n")
  } finally { $ErrorActionPreference = $eap }
}

if ($Install -or $Uninstall) {
  # Stop the helper that runs, if any, so a new copy of this file takes over
  if (Test-Path -LiteralPath $PidFile) {
    $old = (Get-Content -LiteralPath $PidFile -ErrorAction SilentlyContinue | Select-Object -First 1)
    # Only when that process is still this helper: the number may belong to another program by now
    if ($old -match '^\d+$') {
      try {
        $p = Get-CimInstance Win32_Process -Filter "ProcessId = $([int]$old)" -ErrorAction Stop
        if ($p -and $p.Name -eq 'powershell.exe' -and "$($p.CommandLine)" -like '*printfarm-update-desktop.ps1*') {
          Stop-Process -Id ([int]$old) -Force -ErrorAction SilentlyContinue
        }
      } catch { }
    }
    Remove-Item -LiteralPath $PidFile -Force -ErrorAction SilentlyContinue
  }
  if ($Uninstall) {
    Remove-Item -LiteralPath $Startup -Force -ErrorAction SilentlyContinue
    Write-Host 'printfarm-update-desktop: removed'
    return
  }
  $psArgs = "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$Self`""
  $sh = (New-Object -ComObject WScript.Shell).CreateShortcut($Startup)
  $sh.TargetPath = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
  $sh.Arguments = $psArgs
  $sh.WorkingDirectory = $Dir
  $sh.WindowStyle = 7
  $sh.Description = 'printfarm: installs updates approved under Settings > Update'
  $sh.Save()
  Start-Process -FilePath $sh.TargetPath -ArgumentList $psArgs -WindowStyle Hidden
  Write-Host "printfarm-update-desktop: set up for $Dir"
  return
}

function Is-Link($p) {
  $i = Get-Item -LiteralPath $p -Force -ErrorAction SilentlyContinue
  return ($null -ne $i -and ($i.Attributes -band [IO.FileAttributes]::ReparsePoint))
}
# A new file, never through one that is already there: CreateNew refuses anything at that name, a link included
function New-File($path, $text) {
  $fs = New-Object IO.FileStream($path, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write)
  try { $b = $Utf8.GetBytes($text); $fs.Write($b, 0, $b.Length) } finally { $fs.Dispose() }
}
# Everything under data\ can be swapped by the app at any time, a folder for a link included. So right before each
# write or delete there, Data-Real checks that no folder from data\ down to it is a link (a reparse point), and the
# file itself is put in place with .NET calls that never follow a link: CreateNew, Delete of the name, Move.
function Data-Real($folder) {
  $p = Join-Path $Dir 'data'
  $rest = $folder.Substring($p.Length).TrimStart('\')
  foreach ($part in @('') + @($rest -split '\\' | Where-Object { $_ })) {
    if ($part) { $p = Join-Path $p $part }
    if ((Is-Link $p) -or -not (Test-Path -LiteralPath $p -PathType Container)) { Log "$p is a link or not a folder. Nothing is written there."; return $false }
  }
  return $true
}
function Drop-File($file) {  # the name only: a file, or a link to a file; never a folder or what a link points at
  if ((Test-Path -LiteralPath $file -PathType Container) -and -not (Is-Link $file)) { return $false }
  try { if (Is-Link $file) { [IO.Directory]::Delete($file) } } catch { }
  try { [IO.File]::Delete($file) } catch { }
  return -not (Test-Path -LiteralPath $file) -and -not (Is-Link $file)
}
function Put-File($src, $dst) {  # moves a file made by the helper into place; refuses anything left at the name
  if (-not (Data-Real (Split-Path -Parent $dst))) { return $false }
  if (-not (Drop-File $dst)) { Log "$dst is a folder. Nothing is written there."; return $false }
  try { [IO.File]::Move($src, $dst); return $true } catch { return $false }
}
function Write-Json($file, $obj) {
  $part = "$file.part"
  if (-not (Data-Real (Split-Path -Parent $file)) -or -not (Drop-File $part)) { return }
  try { New-File $part (($obj | ConvertTo-Json -Compress) + "`n") } catch { Log "could not write $file"; return }
  if (-not (Put-File $part $file)) { Drop-File $part | Out-Null }
}
# A plain file of at most 4 KiB, never through a link. The file can still be swapped between Get-Item and ReadAllText;
# only small values are used from it (an id, an action, the two marks), each checked where it is used
function Read-Json($file) {
  try {
    $i = Get-Item -LiteralPath $file -Force -ErrorAction Stop
    if ($i.PSIsContainer -or ($i.Attributes -band [IO.FileAttributes]::ReparsePoint) -or $i.Length -gt 4096) { return $null }
    return ([IO.File]::ReadAllText($file) | ConvertFrom-Json)
  } catch { return $null }
}
function Remove-Req($name) {  # a request under data\updates\approved
  $a = Join-Path $Upd 'approved'
  if (Data-Real $a) { Drop-File (Join-Path $a $name) | Out-Null }
}
function Clean($t) { $s = ("$t" -replace '["\\]', '' -replace "[`r`n]+", ' '); if ($s.Length -gt 400) { $s.Substring(0, 400) } else { $s } }
function Utc { (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ') }
$script:Version = 'unknown'
function Status($state, $detail) {
  Log "$state $($script:Version) $detail"
  Write-Json (Join-Path $Upd 'status.json') ([ordered]@{ state = $state; version = $script:Version; at = (Utc); detail = (Clean $detail) })
}
$script:SlNote = ''
function SStatus($state, $from, $to, $detail) {
  Log "slicer $state $from -> $to $detail"
  Write-Json (Join-Path $Upd 'slicer-status.json') ([ordered]@{ state = $state; from = $from; to = $to; at = (Utc); detail = (Clean $detail) })
  $script:SlNote = ' ' + (Clean $detail)
}
function Hold($on) {  # while on, the app sends no new slice jobs to the slicer (app/slicer_update.py)
  $h = Join-Path $Upd 'slicer-hold'
  if (-not (Data-Real $Upd) -or -not (Drop-File $h)) { return }
  if ($on) { try { New-File $h '' } catch { } }
}
# Copies a file the app can write into .update-work, which the app cannot reach; a link is refused, before and after.
# Nothing over 2 GiB. What is copied is what is checked and installed, whatever the file was.
function Safe-Copy($src, $dst) {
  Remove-Item -LiteralPath $dst -Force -ErrorAction SilentlyContinue
  if (-not (Test-Path -LiteralPath $src -PathType Leaf) -or (Is-Link $src)) { return $false }
  if ((Get-Item -LiteralPath $src -Force).Length -gt 2147483648) { return $false }
  try { Copy-Item -LiteralPath $src -Destination $dst -Force } catch { return $false }
  if ((Is-Link $src) -or -not (Test-Path -LiteralPath $dst -PathType Leaf) -or (Get-Item -LiteralPath $dst).Length -gt 2147483648) { return $false }
  return $true
}
function Private-Dir($name) {
  New-Item -ItemType Directory -Force -Path $Work | Out-Null
  $d = Join-Path $Work ("$name." + [Guid]::NewGuid().ToString('N').Substring(0, 8))
  New-Item -ItemType Directory -Path $d | Out-Null
  return $d
}
function Ok-Version($v) { return ("$v" -match '^[A-Za-z0-9._-]+$') }
function Ok-Id($v) { return ("$v" -match '^sha256:[A-Za-z0-9._-]+$') }
function Image-Id($i) { return "$(Dk image inspect --format '{{.Id}}' $i)".Trim() }
function Test-Pinned($img, $pin) {  # as in install-docker.ps1
  if (-not $pin) { return $false }
  if ((Image-Id $img) -eq $pin) { return $true }
  Dk-Quiet image inspect $img
  if ($LASTEXITCODE -ne 0) { return $false }
  $json = cmd /c "docker save --platform linux/$($script:Arch) `"$img`" 2>nul | tar -xOf - manifest.json 2>nul"
  if (-not $json) { $json = cmd /c "docker save `"$img`" 2>nul | tar -xOf - manifest.json 2>nul" }
  $ids = @([regex]::Matches("$json", '"Config"\s*:\s*"[^"]*([0-9a-f]{64})[^"]*"') | ForEach-Object { 'sha256:' + $_.Groups[1].Value } | Sort-Object -Unique)
  return ($ids.Count -eq 1 -and $ids[0] -eq $pin)
}
$SlicerLine = '(?m)^(    image: ghcr\.io/graabror/printfarm-slicer:)([A-Za-z0-9._-]+)([ \t][^\r\n]*)?(\r?)$'
function Slicer-InCompose {
  $m = [regex]::Match([IO.File]::ReadAllText((Join-Path $Dir 'compose.yaml')), $SlicerLine)
  if ($m.Success) { return $m.Groups[2].Value } else { return '' }
}
function Running-Image {
  $cid = "$(Dk compose ps -q printfarm)".Trim()
  if (-not $cid) { return '' }
  return "$(Dk inspect -f '{{.Image}}' $cid)".Trim()
}
function Env-Tag {
  $p = Join-Path $Dir '.env'
  if (-not (Test-Path -LiteralPath $p)) { return '' }
  $t = ''
  foreach ($l in Get-Content -LiteralPath $p) { if ($l -match '^PRINTFARM_TAG=([A-Za-z0-9._-]+)\s*$') { $t = $Matches[1] } }
  return $t
}
function Safe-Name($n) { return ($n -match '^[A-Za-z0-9._+~-]+$') }

# --- "Check USB stick" --------------------------------------------------------------------------------------------
# Limits for one check, before any signature is checked: a stick cannot fill the disk (operator 2026-12-23)
$UsbMaxFiles = 4; $UsbMaxOther = 20; $RoomSpare = 2GB
function Room-For($f) {
  try { return ((New-Object IO.DriveInfo ([IO.Path]::GetPathRoot($Dir))).AvailableFreeSpace -gt ($f.Length + $RoomSpare)) } catch { return $false }
}
function Usb-Scan($req) {
  $r = Read-Json $req
  Remove-Req 'usb.json'
  $rid = "$($r.id)"
  if ($rid -notmatch '^[0-9a-f]{1,64}$') { return }
  $into = Join-Path $Upd 'usb'
  if ((Test-Path -LiteralPath $into) -and ((Is-Link $into) -or -not (Test-Path -LiteralPath $into -PathType Container))) { return }
  New-Item -ItemType Directory -Force -Path $into | Out-Null
  # Nothing is deleted there: the app empties the folder when it has read it (UpdateStore.take_usb)
  New-Item -ItemType Directory -Force -Path $Work | Out-Null
  $roots = if ($env:PRINTFARM_USB_ROOT) { @(Get-ChildItem -LiteralPath $env:PRINTFARM_USB_ROOT -Directory | ForEach-Object { $_.FullName }) }
           else { @([IO.DriveInfo]::GetDrives() | Where-Object { $_.IsReady -and @('Removable', 'Fixed') -contains "$($_.DriveType)" -and $_.Name -ne "$($env:SystemDrive)\" } | ForEach-Object { $_.RootDirectory.FullName }) }
  $sticks = 0; $files = 0; $other = @(); $slicer = ''; $detail = ''
  # A folder on the stick that is a link is not read
  function Stick-Files($folder, $filter) {
    if (-not (Test-Path -LiteralPath $folder -PathType Container) -or (Is-Link $folder)) { return @() }
    return @(Get-ChildItem -LiteralPath $folder -Filter $filter -File -ErrorAction SilentlyContinue | Where-Object { -not ($_.Attributes -band [IO.FileAttributes]::ReparsePoint) } | Select-Object -First 100)
  }
  foreach ($root in $roots) {
    $sticks++
    $cands = @(Stick-Files (Join-Path $root 'printfarm-update') 'printfarm-update-*.tar') + @(Stick-Files $root 'printfarm-update-*.tar')
    foreach ($f in $cands) {
      if (-not (Safe-Name $f.Name)) { continue }
      if ($f.Name -notlike "printfarm-update-*-docker-$($script:Arch).tar") { if ($other.Count -lt $UsbMaxOther) { $other += $f.Name }; continue }
      if ($files -ge $UsbMaxFiles) { $detail = "Only the first $UsbMaxFiles update files were taken."; continue }
      if (-not (Room-For $f)) { $detail = "Not enough free room on this computer's disk for $($f.Name)."; continue }
      $part = Join-Path $Work 'usb.part'
      if ((Safe-Copy $f.FullName $part) -and (Put-File $part (Join-Path $into $f.Name))) {
        $files++
      } else {
        Remove-Item -LiteralPath $part -Force -ErrorAction SilentlyContinue
        $detail = "Could not copy $($f.Name) from the USB stick."
      }
    }
    $scands = @(Stick-Files (Join-Path $root 'slicer') "printfarm-slicer-*-$($script:Arch).tar") +
              @(Stick-Files (Join-Path $root 'printfarm-update') "printfarm-slicer-*-$($script:Arch).tar")
    foreach ($f in $scands) {
      if ($slicer -or -not (Safe-Name $f.Name)) { continue }
      if (-not (Room-For $f)) { $detail = "Not enough free room on this computer's disk for $($f.Name)."; continue }
      $sd = Join-Path $Work 'slicer'
      New-Item -ItemType Directory -Force -Path $sd | Out-Null
      if (Safe-Copy $f.FullName (Join-Path $sd "$($f.Name).part")) {
        Get-ChildItem -LiteralPath $sd -File | Where-Object { ($_.Name -like 'printfarm-slicer-*.tar' -or $_.Name -like '*.AppImage') -and $_.Name -ne $f.Name } | Remove-Item -Force -ErrorAction SilentlyContinue
        Move-Item -LiteralPath (Join-Path $sd "$($f.Name).part") -Destination (Join-Path $sd $f.Name) -Force
        $slicer = $f.Name
        # The OrcaSlicer the slicer needs, for a computer without internet: one, kept beside the slicer file where the
        # app cannot reach, and put in slicer-data only when the pinned slicer is switched to (Slicer-Step); that
        # slicer checks it against its lock
        foreach ($a in @(Stick-Files (Join-Path $root 'third-party') 'OrcaSlicer*.AppImage' | Select-Object -First 1)) {
          if (-not (Safe-Name $a.Name) -or -not (Room-For $a)) { continue }
          $ap = Join-Path $sd "$($a.Name).part"
          if (Safe-Copy $a.FullName $ap) { Move-Item -LiteralPath $ap -Destination (Join-Path $sd $a.Name) -Force }
          else { Remove-Item -LiteralPath $ap -Force -ErrorAction SilentlyContinue }
        }
      } else {
        Remove-Item -LiteralPath (Join-Path $sd "$($f.Name).part") -Force -ErrorAction SilentlyContinue
      }
    }
  }
  $answer = [ordered]@{ id = $rid; sticks = $sticks; files = $files; other = (Clean ($other -join ' ')); slicer = (Clean $slicer); detail = (Clean $detail) }
  Write-Json (Join-Path $into 'done.json') $answer
  Log "USB sticks $sticks, update files $files $slicer"
}

# --- the slicer: as slicer_step in printfarm-update-desktop. Mode: auto (after an update: never fetches), update, back
function Slicer-Step($mode, $appImg) {
  $sold = Slicer-InCompose
  if (-not $sold) {
    if ($mode -ne 'auto') { SStatus failed '' '' 'compose.yaml names no slicer from ghcr.io. Nothing has been changed.' }
    return
  }
  if (-not "$(Dk compose ps -q slicer)".Trim()) {
    if ($mode -ne 'auto') { SStatus failed $sold '' 'The slicer is not running here. Nothing has been changed.' }
    return
  }
  $snew = ''; $pin = ''
  if ($mode -eq 'back') {
    $b = Join-Path $Dir 'slicer.before'
    if ((Test-Path -LiteralPath $b) -and -not (Is-Link $b)) { $p = "$(Get-Content -LiteralPath $b | Select-Object -First 1)" -split '\s+'; $snew = $p[0]; if ($p.Count -gt 1) { $pin = $p[1] } }
    if (-not (Ok-Version $snew) -or -not (Ok-Id $pin) -or -not (Test-Pinned "${SImg}:$snew" $pin)) {
      SStatus failed $sold $snew 'The slicer from before the last switch is no longer on this computer. Nothing has been changed.'
      return
    }
  } else {
    $out = Dk-All run --rm --network none --read-only --tmpfs /tmp --entrypoint /usr/local/bin/printfarm $appImg slicer-check --arch $script:Arch
    if ($LASTEXITCODE -ne 0) { $out = '' }
    if ($out -match '(?m)^SLICER_VERSION=([A-Za-z0-9._-]+)\r?$') { $snew = $Matches[1] }
    if ($out -match '(?m)^SLICER_IMAGE_ID=(sha256:[0-9a-f]+)\r?$') { $pin = $Matches[1] }
    if (-not (Ok-Version $snew) -or -not (Ok-Id $pin)) {
      if ($mode -ne 'auto') { SStatus failed $sold '' "This printfarm names no slicer for $($script:Arch). Nothing has been changed." }
      return
    }
    if ($snew -eq $sold -and (Test-Pinned "${SImg}:$sold" $pin)) { SStatus skipped $sold $snew "The slicer is already $snew."; return }
  }
  $name = "printfarm-slicer-$snew-$($script:Arch).tar"
  if (-not (Test-Pinned "${SImg}:$snew" $pin)) {
    $tar = ''; $sdir = ''
    $kept = Join-Path $Work "slicer\$name"
    $staged = Join-Path $Upd "staged\$name"
    if ($mode -ne 'back' -and (Test-Path -LiteralPath $kept -PathType Leaf)) { $tar = $kept }
    elseif ($mode -ne 'back' -and (Test-Path -LiteralPath $staged -PathType Leaf) -and -not (Is-Link $staged)) {
      $sdir = Private-Dir 'slicer'
      if (Safe-Copy $staged (Join-Path $sdir $name)) { $tar = Join-Path $sdir $name }
    }
    if ($tar) {
      Dk-Quiet run --rm --network none --read-only --tmpfs /tmp -v "$(Split-Path -Parent $tar):/staged:ro" --entrypoint /usr/local/bin/printfarm $appImg slicer-check --arch $script:Arch "/staged/$name"
      if ($LASTEXITCODE -ne 0) {
        if ($sdir) { Remove-Item -LiteralPath $sdir -Recurse -Force -ErrorAction SilentlyContinue }
        SStatus failed $sold $snew "The slicer file is not slicer $snew. Nothing has been changed."
        return
      }
      Dk-Quiet load -i $tar
      if ($sdir) { Remove-Item -LiteralPath $sdir -Recurse -Force -ErrorAction SilentlyContinue }
    } elseif ($mode -eq 'update') {
      Dk-Quiet pull --platform "linux/$($script:Arch)" "${SImg}:$snew"
    } else {
      SStatus skipped $sold $snew "The slicer stays on ${sold}: this version belongs with $snew. Put $name on the USB stick in printfarm-update and press Check USB stick, then Update the slicer under Settings > Slicing."
      return
    }
    if (-not (Test-Pinned "${SImg}:$snew" $pin)) {
      if ($snew -ne $sold) { Dk-Quiet rmi "${SImg}:$snew" }
      SStatus failed $sold $snew "Could not get slicer $snew with the pinned image ID $pin (no file, no network, or another image). Nothing has been changed."
      return
    }
  }
  Hold $true
  SStatus running $sold $snew "Waiting until no slicing runs, then switching the slicer to $snew."
  $i = 0
  while ($true) {
    Dk-Quiet compose exec -T printfarm printfarm slicer-busy
    if ($LASTEXITCODE -eq 0) { break }
    $i++
    if ($i -ge 180) { Hold $false; SStatus failed $sold $snew "A slicing still ran after 15 minutes, so the slicer stays on $sold. Nothing has been changed."; return }
    Start-Sleep -Seconds 5
  }
  $oldId = Image-Id "${SImg}:$sold"
  $newId = Image-Id "${SImg}:$snew"
  if (-not $newId -or -not (Test-Pinned "${SImg}:$snew" $pin) -or (Image-Id "${SImg}:$snew") -ne $newId) {
    Hold $false
    SStatus failed $sold $snew "Slicer $snew was no longer the pinned image ($pin) after the wait. Nothing has been changed."
    return
  }
  # The OrcaSlicer from the stick, kept out of the app's reach until now (Usb-Scan)
  $sdata = Join-Path $Dir 'slicer-data'
  if ((Test-Path -LiteralPath $sdata -PathType Container) -and -not (Is-Link $sdata)) {
    foreach ($a in @(Get-ChildItem -LiteralPath (Join-Path $Work 'slicer') -Filter 'OrcaSlicer*.AppImage' -File -ErrorAction SilentlyContinue)) {
      $dst = Join-Path $sdata $a.Name
      if (-not (Test-Path -LiteralPath $dst) -and -not (Is-Link $dst)) { try { [IO.File]::Move($a.FullName, $dst) } catch { } }
    }
  }
  $compose = Join-Path $Dir 'compose.yaml'
  Copy-Item -LiteralPath $compose -Destination "$compose.before-slicer" -Force
  $text = [IO.File]::ReadAllText($compose)
  $text = [regex]::Replace($text, $SlicerLine, { param($m) if ($m.Groups[2].Value -eq $sold) { $m.Groups[1].Value + $snew + $m.Groups[3].Value + $m.Groups[4].Value } else { $m.Value } })
  [IO.File]::WriteAllText($compose, $text, $Utf8)
  Dk-Quiet compose up -d slicer
  $ok = $false
  foreach ($j in 1..180) {
    Start-Sleep -Seconds 5
    $scid = "$(Dk compose ps -q slicer)".Trim()
    if ($scid -and "$(Dk inspect -f '{{.State.Health.Status}}' $scid)".Trim() -eq 'healthy' -and "$(Dk inspect -f '{{.Image}}' $scid)".Trim() -eq $newId) { $ok = $true; break }
  }
  if ($ok) {
    if (Ok-Id $oldId) { [IO.File]::WriteAllText((Join-Path $Dir 'slicer.before'), "$sold $oldId`n", $Utf8) }
    if (Data-Real (Join-Path $Upd 'staged')) { Drop-File (Join-Path $Upd "staged\$name") | Out-Null }
    Remove-Item -LiteralPath (Join-Path $Work "slicer\$name") -Force -ErrorAction SilentlyContinue
    Hold $false
    SStatus ok $sold $snew "Switched the slicer from $sold to $snew. Previous compose.yaml: compose.yaml.before-slicer. $sold stays on this computer."
    return
  }
  Copy-Item -LiteralPath "$compose.before-slicer" -Destination $compose -Force
  Dk-Quiet compose up -d slicer
  Hold $false
  SStatus rolled_back $sold $snew "Slicer $snew did not become healthy in 15 minutes, so $sold runs again. See: docker compose logs slicer"
}

# --- "Install" ----------------------------------------------------------------------------------------------------
# The app's answer only says which staged file was approved and which backup it took. What is loaded and started (the
# payload, the tag, the version) is read from the package by the check below, never from the app.
function Wait-Healthy($id) {  # up to 2 minutes for printfarm to run that image and be "healthy"
  foreach ($i in 1..24) {
    Start-Sleep -Seconds 5
    $cid = "$(Dk compose ps -q printfarm)".Trim()
    if ($cid -and "$(Dk inspect -f '{{.State.Health.Status}}' $cid)".Trim() -eq 'healthy' -and "$(Dk inspect -f '{{.Image}}' $cid)".Trim() -eq $id) { return $true }
  }
  return $false
}
function Install-Update($req) {
  $out = Dk-All compose exec -T printfarm printfarm update-verify --request
  $rc = $LASTEXITCODE
  Remove-Req 'request.json'
  if ($rc -eq 4) { Status skipped "Not installed: this version or a newer one already runs. $out"; return }
  if ($rc -ne 0) { Status failed "The check rejected the package: $out"; return }
  function Value($n) { if ($out -match "(?m)^$n=([A-Za-z0-9._+~/-]*)\r?$") { return $Matches[1] } else { return '' } }
  $file = Value 'FILE'; $backup = Value 'BACKUP'; $appTag = Value 'TAG'; $appPayload = Value 'PAYLOAD'
  # One update file straight in updates/staged (app/updates.py BUNDLE); a backup straight in backups/, as the app makes them
  $bad = ($file -notmatch '^updates/staged/printfarm-update-[A-Za-z0-9._+~-]+\.tar$') -or ($file -like '*..*') -or
         ($backup -and ($backup -notmatch '^backups/[A-Za-z0-9_+~-][A-Za-z0-9._+~-]*\.zip$' -or $backup -like '*..*'))
  $pkg = Join-Path $Dir ('data/' + $file)
  if ($bad -or (Is-Link $pkg) -or -not (Test-Path -LiteralPath $pkg -PathType Leaf)) { Status failed "The app's answer about the package is not valid. Nothing has been changed."; return }
  $oldImg = Running-Image
  if (-not (Ok-Id $oldImg)) { Status failed 'printfarm is not running, so the package cannot be checked. Nothing has been changed.'; return }
  $oldTag = Env-Tag
  Status running 'Checking the package'
  $stage = Private-Dir 'update'
  try {
    if (-not (Safe-Copy $pkg (Join-Path $stage 'package.tar'))) { Status failed 'Could not copy the package. Nothing has been changed.'; return }
    # A new container from the image that runs, by itself, without a network: it checks the copy, which the app cannot
    # change, and prints its release.json; the tag, the payload and the version are taken from that
    $check = Dk-All run --rm --network none --read-only --tmpfs /tmp -v "${stage}:/staged:ro" --entrypoint /usr/local/bin/printfarm $oldImg update-verify /staged/package.tar
    if ($LASTEXITCODE -ne 0) {
      Status failed "The package did not pass the check (signature, checksum, processor or version). Nothing has been changed. $((("$check" -split "`n") | Select-Object -Last 1))"
      return
    }
    $info = $null
    try { $info = (("$check" -split "`n") | Where-Object { $_ -like '{*' } | Select-Object -Last 1) | ConvertFrom-Json } catch { }
    if ($info -and "$($info.version)" -match '^[A-Za-z0-9._+~-]+$') { $script:Version = "$($info.version)" }
    if (-not $info -or "$($info.kind)" -ne 'docker') { Status failed 'The package is not for Docker. Nothing has been changed.'; return }
    $tag = "$($info.tag)"; $payload = "$($info.image)"
    if (-not (Ok-Version $tag) -or $payload -notmatch '^[A-Za-z0-9][A-Za-z0-9._+~-]*\.tar$') { Status failed 'The checked package names no valid image. Nothing has been changed.'; return }
    # The app's answer has to name the same: a taken-over app could otherwise approve one package and name another image
    if ($appTag -cne $tag -or $appPayload -cne $payload) { Status failed "The app's answer ($appTag) does not match the checked package ($tag). Nothing has been changed."; return }
    Status running "Loading the image $tag"
    & tar.exe -xf (Join-Path $stage 'package.tar') -C $stage -- $payload 2>$null
    if ($LASTEXITCODE -ne 0) { Status failed 'Could not unpack the package. Nothing has been changed.'; return }
    $loaded = Dk-All load -i (Join-Path $stage $payload)
    if ($LASTEXITCODE -ne 0) { Status failed 'docker load failed. Nothing has been changed.'; return }
  } finally { Remove-Item -LiteralPath $stage -Recurse -Force -ErrorAction SilentlyContinue }
  # The image the package carries, by its ID: never another one that had the same name on this computer
  if (@("$loaded" -split "`n" | ForEach-Object { $_.Trim() }) -notcontains "Loaded image: printfarm:$tag") { Status failed "The package's image is not printfarm:$tag. Nothing has been changed."; return }
  $newId = Image-Id "printfarm:$tag"
  if (-not (Ok-Id $newId)) { Status failed "Could not name the image ${Img}:$tag. Nothing has been changed."; return }
  Dk-Quiet tag $newId "${Img}:$tag"
  if ($LASTEXITCODE -ne 0) { Status failed "Could not name the image ${Img}:$tag. Nothing has been changed."; return }
  Dk-Quiet rmi "printfarm:$tag"  # only the name: the image keeps its name on ghcr.io
  # The image that runs keeps a name of its own (:previous), for a rollback by hand; then :latest is the new one
  Dk-Quiet tag $oldImg "${Img}:previous"
  Dk-Quiet tag $newId "${Img}:latest"
  if ($LASTEXITCODE -ne 0) { Status failed "Could not name the image ${Img}:latest. Nothing has been changed."; return }

  # No version held in .env (as an install from a stick): a PRINTFARM_TAG there is taken out, and comes back with the
  # previous .env on a rollback
  $envFile = Join-Path $Dir '.env'
  $hadEnv = Test-Path -LiteralPath $envFile
  $pinNote = ''
  if ($hadEnv) { Copy-Item -LiteralPath $envFile -Destination "$envFile.before-update" -Force } else { Remove-Item -LiteralPath "$envFile.before-update" -Force -ErrorAction SilentlyContinue }
  if ($hadEnv -and (Select-String -LiteralPath $envFile -Pattern '^PRINTFARM_TAG=' -Quiet)) {
    $lines = @(Get-Content -LiteralPath $envFile | Where-Object { $_ -notmatch '^PRINTFARM_TAG=' })
    [IO.File]::WriteAllText($envFile, (($lines -join "`n") + "`n"), $Utf8)
    $pinNote = " PRINTFARM_TAG=$oldTag was taken out of .env, so docker compose pull brings the newest version."
  }
  Status running "Starting $tag"
  Dk-Quiet compose up -d --pull never printfarm
  if (Wait-Healthy $newId) {
    # Older versions are of no use and are large: the one that runs, the one before it and "latest" stay
    $gone = 0
    foreach ($ref in @(Dk images --format '{{.Repository}}:{{.Tag}}' $Img)) {
      if ($ref -notmatch "^$([regex]::Escape($Img)):[A-Za-z0-9._-]+$") { continue }
      if (@("${Img}:$tag", "${Img}:$oldTag", "${Img}:latest", "${Img}:previous") -contains $ref) { continue }
      Dk-Quiet rmi $ref
      if ($LASTEXITCODE -eq 0) { $gone++ }
    }
    Status running "Switched to $tag. Now the slicer."
    Slicer-Step 'auto' "${Img}:$tag"
    Status ok "Switched to $tag (ghcr.io/graabror/printfarm:latest); the previous version stays as :previous. Older images removed: $gone.$pinNote$($script:SlNote)"
    return
  }
  # Roll back to the image ID that ran before (kept here, not asked of the app): :latest and a PRINTFARM_TAG the
  # previous .env names both point at it again, then the data from before the update, then a start without pulling
  Dk-Quiet tag $oldImg "${Img}:latest"
  if ($oldTag) { Dk-Quiet tag $oldImg "${Img}:$oldTag" }
  if ($hadEnv) { Copy-Item -LiteralPath "$envFile.before-update" -Destination $envFile -Force } else { Remove-Item -LiteralPath $envFile -Force -ErrorAction SilentlyContinue }
  Dk-Quiet compose stop printfarm
  $restored = $false
  $bk = Join-Path $Dir ('data/' + $backup)
  if ($backup -and (Test-Path -LiteralPath $bk -PathType Leaf) -and -not (Is-Link $bk)) {
    Dk-Quiet compose run --rm --no-deps -T --pull never --entrypoint /usr/local/bin/printfarm printfarm restore "/data/$backup" --yes
    $restored = ($LASTEXITCODE -eq 0)
  }
  Dk-Quiet compose up -d --pull never printfarm
  if ($restored -and (Wait-Healthy $oldImg)) {
    Status rolled_back "$tag did not become `"healthy`" in 2 minutes. Back on the previous version with data from $backup. See: docker compose logs printfarm"
  } else {
    Status failed "$tag did not become `"healthy`" in 2 minutes, and going back did not finish (restore from the backup done: $(if ($restored) { 'yes' } else { 'no' })). See: docker compose logs printfarm. The backup is in data/$backup."
  }
}

function Pass {
  foreach ($p in 'data', 'data\updates', 'data\updates\approved', 'data\updates\staged', 'data\updates\usb') {
    if (Is-Link (Join-Path $Dir $p)) { Log "$p is a link. Nothing is done."; return }
  }
  if (-not (Test-Path -LiteralPath $Upd -PathType Container)) { return }
  # What this helper can do, written only when it is not there already: a rewrite removes the file for a moment, and
  # the app would then refuse an upload for that moment (Read-Json reads a plain file of at most 4 KiB only)
  $mark = Read-Json (Join-Path $Upd 'helper.json')
  if (-not $mark -or "$($mark.slicer)" -ne '1' -or "$($mark.desktop)" -ne '1') {
    Write-Json (Join-Path $Upd 'helper.json') ([ordered]@{ slicer = 1; desktop = 1 })
  }
  $usb = Join-Path $Upd 'approved\usb.json'
  $req = Join-Path $Upd 'approved\request.json'
  $sreq = Join-Path $Upd 'approved\slicer.json'
  if (-not ((Test-Path $usb) -or (Test-Path $req) -or (Test-Path $sreq))) { return }
  foreach ($r in $usb, $req, $sreq) { if (Is-Link $r) { Log "$r is a link. Nothing is done."; return } }
  Set-Location -LiteralPath $Dir
  $script:Arch = switch ("$(Dk info --format '{{.Architecture}}')".Trim()) { 'x86_64' { 'amd64' } 'amd64' { 'amd64' } 'aarch64' { 'arm64' } 'arm64' { 'arm64' } default { 'unknown' } }
  $script:Version = 'unknown'; $script:SlNote = ''
  if (Test-Path -LiteralPath $usb) { Usb-Scan $usb }
  if (Test-Path -LiteralPath $req) { Install-Update $req; return }
  if (Test-Path -LiteralPath $sreq) {
    $action = if ("$((Read-Json $sreq).action)" -eq 'back') { 'back' } else { 'update' }
    $old = ((Get-Item -LiteralPath $sreq).LastWriteTime -lt (Get-Date).AddMinutes(-60))
    Remove-Req 'slicer.json'
    if ($old) { SStatus skipped '' '' 'The request to switch the slicer was more than an hour old, so it was not carried out. Ask again under Settings > Slicing.'; return }
    $app = Running-Image
    if (-not $app) { SStatus failed '' '' 'printfarm is not running. Nothing has been changed.'; return }
    Slicer-Step $action $app
  }
}

# One at a time
$mutex = New-Object Threading.Mutex($false, 'Local\printfarm-update-desktop')
# A helper stopped by -Install leaves the mutex abandoned: PowerShell 5.1 then throws, and the mutex is ours
try { $got = $mutex.WaitOne(0) } catch [Threading.AbandonedMutexException] { $got = $true }
if (-not $got) { return }
try {
  [IO.File]::WriteAllText($PidFile, "$PID`n", $Utf8)
  while ($true) {
    try { Pass } catch { Log "error: $_" }
    if ($Once) { break }
    Start-Sleep -Seconds 3
  }
} finally { $mutex.ReleaseMutex() }
