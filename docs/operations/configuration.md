# Configuration reference

printfarm works with its defaults. You need this page only when you want to change how it runs: who must log in, which port it answers on, a reverse proxy in front, a slicer on another machine, or an installation without a person at the keyboard.

Everything a person changes day to day (printers, racks, start rules, users, texts, notifications, backups) is in the app under **Settings** and is described in the [user guide](../../app/web/help/user-guide.md). The settings on this page are environment variables. They are read when the program starts, so restart it after a change.

## Where the settings are

| Installation | File | After a change |
|---|---|---|
| `.deb` (`printfarm-deb-installer.sh`, or the package by hand) | `/etc/printfarm/printfarm.env` | `sudo systemctl restart printfarm` |
| Docker from `printfarm-install-linux.sh` (a USB stick on Linux, or the line in [install-linux.md](install-linux.md)) | `/opt/printfarm-docker/printfarm.env` | `cd /opt/printfarm-docker && sudo docker compose up -d` |
| Docker from the lines in [install-docker.md](install-docker.md) (`install-docker.sh` and `install-docker.ps1`), or from a USB stick on a Mac or a Windows PC | `printfarm.env` in the folder `printfarm` in your home folder | `docker compose up -d` in that folder |
| Docker set up by hand | `printfarm.env` next to `compose.yaml` | `docker compose up -d` |
| Development | the shell, before `./scripts/start-sim.sh` | start again |

You own the file: an update never overwrites it. It holds no printer secrets: the printers' access codes are stored encrypted in the database. It can hold the key for the slicer service (`PRINTFARM_SLICER_KEY`) and the key for the full OrcaSlicer's gate (`PRINTFARM_ORCA_GATE_KEY`): the Docker installers write them there when they add those add-ons, and on Linux and a Mac make the file readable by its owner only (mode 0600). Keep it that way, and keep the file out of Git and chat.

A restart does not stop prints in progress. The status wall is away while the app starts.

### Start rules and power circuits

These are set in the app, not in this file: **Settings › Start rules** and **Settings › Power circuits**. A change takes effect within a second, without a restart. The defaults work for a small farm:

| Setting | Default | Range |
|---|---|---|
| Start at most N printers, then wait X minutes | on, 3 printers, 2 minutes | 1–500 printers, 0–240 minutes |
| Per rack: its own N and X | off for every rack | as above |
| At most N printers heating at once | off, 5 | 1–500 |
| Transfers at once / attempts before a hold | 4 / 3 | 1–32 / 1–20 |
| Cancel a send that has waited N minutes | 60 (0 = never) | 0–10080 |
| Power circuits (Settings › Features; not finished, see `PRINTFARM_PREVIEW`) | off | |
| A circuit's fuse / limit | 16 A / 80 % of the fuse | 10, 16 or 20 A at 230 V / 10–100 % |
| Heating draw per model | P1S, P1P, X1C 1100 W; H2S 1800 W; H2D 2200 W; CORE One 240 W; any other model 1100 W | 0–10000 W |

How each rule works, and what counts as heating: [features/queue-and-start.md](../features/queue-and-start.md), "Start rules".

## The app

### Address and storage

| Variable | Default | Meaning |
|---|---|---|
| `PRINTFARM_HOST` | `0.0.0.0` | The address the app listens on. `127.0.0.1` makes it reachable only from the machine itself (the development script uses this) |
| `PRINTFARM_PORT` | `8000` | The port, or several separated by commas. The `.deb` package uses `8000,80`. In Docker, change the port on the host instead: `PRINTFARM_HOST_PORT` in `.env` next to the compose file for an installation from ghcr.io (the lines in [install-docker.md](install-docker.md), `install-docker.sh` and `install-docker.ps1`, and a USB stick on a Mac or a Windows PC), or `ports` in `compose.yaml` for one from files (`printfarm-install-linux.sh`, or by hand) |
| `PRINTFARM_DATA_DIR` | `data/` in development, `/var/lib/printfarm` with `.deb`, `/data` in Docker | The database, the file archive, backups and the key file |
| `PRINTFARM_SECRET_KEY_FILE` | `secret.key` in the data folder | The key that encrypts the printers' access codes. Without this file the stored codes cannot be read |
| `TZ` | the machine's time zone, `Etc/UTC` in Docker when unset | The time zone for times in logs and backup names (Docker) |

**Your own pictures of printer models.** The tiles show a picture of the common printer models and a line drawing of the rest. To show your own pictures instead, put PNG files of at most 200 kB in the folder `printer-images` in the data folder, with exactly these names: `bambu-h2.png` (the H2 series), `bambu-enclosed.png` (P1S, P2S, X1 and the other enclosed Bambu models), `prusa-core-one.png` (CORE One and CORE One L), `prusa-mk4.png` (MK4, MK4S and MK3.9), `prusa-xl.png` (XL with one tool head) and `prusa-xl-multi.png` (XL with two or five tool heads). They are picked up without a restart, and a picture of your own replaces the one that comes with printfarm. Use pictures you have the right to use.

### Login and networks

| Variable | Default | Meaning |
|---|---|---|
| `PRINTFARM_REQUIRE_LOGIN` | `off` | Who logs in. `off`: nobody, and every device on the network is an administrator and can change everything; use it only on a closed printer network. `remote`: those outside the local network log in, the local network does not (the same as `off` while access from outside is off, as on every new installation). `all`: everyone logs in with their own user. This is the starting value: once an administrator answers under Settings › Remote access (or in the setup), that answer is kept in the database and wins over this variable. A restore never makes it less strict and never opens access from outside that was closed; an import never sets who must log in, and can close access from outside but not open it. Access from outside is never on together with `off`: found so at start-up (a restore, an import, an older database), it is turned off, and the page and Attention say so. Locked out: `printfarm create-admin` (or `printfarm setup-code`) on the machine, log in, and choose again |
| `PRINTFARM_LOCAL_NETS` | the private address ranges (`10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`, the machine itself and `fc00::/7`) | Which networks are the local network. Comma-separated. Every other address is outside |
| `PRINTFARM_REMOTE_NETS` | – | No longer used (since the access question of 2026-12-18): a value left in `printfarm.env` is ignored, with one line in the log at start-up. Every private address is the local network, a VPN's too |
| `PRINTFARM_COOKIE_SECURE` | `0` | Set `1` when the app is reached only over HTTPS. The login cookie is then never sent over plain HTTP |

**Who gets in, in the app.** Settings › Remote access (and the setup, step 2) asks two questions, each on its own: **Access from outside the local network** (Off or On; those outside always log in with their own account) and **On the local network** (No login, where every device has full administrator access, or Login required, where access depends on each user's role). A new installation answers Off and No login. Under the questions the page shows what the answers give.

| Access from outside | On the local network | Access from outside saved | Login mode saved |
|---|---|---|---|
| Off | No login | off | `off` |
| Off | Login required | off | `all` |
| On | No login | on | `remote` |
| On | Login required | on | `all` |

Inside or outside is decided by the device's address only. A VPN that gives its devices private addresses is the local network; one that gives them addresses in `100.64.0.0/10` is outside. A VPN that hides its devices behind the router's address cannot be told from the local network either. With Docker Desktop everyone can look local in the same way, and the page says so: choose Login required on the local network there. Dropping the login on the local network asks for the person's password. A VPN range set under **Using a VPN?** in 1.0.21 or earlier is deleted at the first start of this version, with a line in the log.

### Behind a reverse proxy

| Variable | Default | Meaning |
|---|---|---|
| `PRINTFARM_TRUST_FORWARDED` | `0` | Set `1` so that the app reads the visitor's address from the `X-Forwarded-For` header. Without it every visitor seems to come from the proxy, and a request that carries a forwarding header counts as coming from outside the local network |
| `PRINTFARM_TRUSTED_PROXIES` | the machine itself | The addresses of the proxies whose header the app believes. Comma-separated addresses or ranges |
| `PRINTFARM_ALLOWED_HOSTS` | empty | Extra host names the app answers to, comma-separated. See below |

The app always answers to IP addresses, to names without a dot (`printfarm`) and to names that end in `.local`, `.localhost`, `.lan`, `.home.arpa`, `.internal` or `.localdomain`. Any other name, for example `printfarm.example.com`, must be listed in `PRINTFARM_ALLOWED_HOSTS`, or the app refuses the request. This protects against a web page on the internet that points its own name at the farm machine.

A tunnel or proxy that sends no forwarding header (a plain TCP tunnel, `ssh -R`, a funnel) makes every visitor from the internet look like the machine itself, so with No login on the local network they get in without logging in, whatever Remote access is set to. Use a proxy that sends `X-Forwarded-For`, with `PRINTFARM_TRUST_FORWARDED=1` and `PRINTFARM_TRUSTED_PROXIES`, or choose Login required on the local network (`all`).

### Behind a CDN or a second proxy

A CDN (Cloudflare, Fastly, Akamai and the like) or a second proxy in front of the first one is one more hop. The app walks back through `X-Forwarded-For` only past the proxies in `PRINTFARM_TRUSTED_PROXIES`, so when only the proxy on the machine is trusted, the app stops at the CDN and sees the CDN's address for every visitor. The remote sign-ins under Settings › Remote access then list the CDN's addresses, and a lock-out after wrong passwords hits everyone who comes through the same CDN address.

Settings › Remote access warns that this may be so when every successful remote sign-in in the period (at least three) points that way: either a header such as `CF-Connecting-IP`, `True-Client-IP` or `Fastly-Client-IP` named another client than the address the app used, or at least three users signed in from one network (`/16`) that is not a private range or the carriers' shared range `100.64.0.0/10`. Refused sign-ins are not counted, since anyone can send such a header with a wrong password. The app fetches nothing to find this out and ships no CDN's address list. The warning is a hint, not proof: check with whoever runs the proxy before changing anything.

To fix it, keep `PRINTFARM_TRUST_FORWARDED=1` and add the CDN's published address ranges to `PRINTFARM_TRUSTED_PROXIES`, after the proxy on the machine, for example `127.0.0.1,::1,` followed by the CDN's ranges, comma-separated (Cloudflare lists its ranges on its own site, under "IP ranges"). Take the list from the CDN itself, and update it when the CDN changes it: a range left out makes those visitors look like the CDN again. Only trust ranges that the CDN itself publishes, never the addresses in the sign-in list: a trusted address can name any visitor it likes, including one on the local network. When the CDN is trusted, the address in its header and the address the app uses are the same, and the warning goes.

Remote access as a whole is described in [features/camera-and-remote.md](../features/camera-and-remote.md).

### Updates

| Variable | Default | Meaning |
|---|---|---|
| `PRINTFARM_UPDATE_DIRS` | empty (`/usb` in Docker from files) | Folders where the app looks for an update on a USB stick, separated by colons. Empty turns "Check USB stick" off. The `.deb`'s `printfarm.env` has the line `PRINTFARM_UPDATE_DIRS=/media` with a `#` in front: remove the `#` and restart to use USB sticks. An installation from ghcr.io (`compose.ghcr.yaml`) has no USB folder; it is updated with `docker compose pull` |
| `PRINTFARM_UPDATE_FEED` | the project's GitHub Releases | The list of releases the app reads when an administrator has chosen an update channel under Settings › Update. Set it to a mirror in the same format to keep the request inside the house. Nothing is asked while the channel is Off |
| `PRINTFARM_UPDATE_MODE` | empty | `pull` is set by `compose.ghcr.yaml`: Settings › Update then shows the `docker compose pull` command instead of taking update files. On a Mac or a Windows PC whose installer set up the update helper (from 1.0.27), it takes update files as well, from a USB stick or an upload ([update.md](update.md), "A Mac or a Windows PC with Docker Desktop") |
| `PRINTFARM_TAG` | `latest` | Which version `compose.ghcr.yaml` fetches from ghcr.io. In `.env` next to the compose file; the one-line Docker installer writes it there when it is set, and takes it out, saying so, when it runs without it |
| `PRINTFARM_HOST_PORT` | `8000` | The port on the machine with `compose.ghcr.yaml`. In `.env` next to the compose file; the one-line Docker installer writes it there when it is set, and keeps the one there when it runs without it ([install-docker.md](install-docker.md)) |
| `PRINTFARM_DIR` | the folder of the script | The folder with `compose.yaml`, for the Docker update helper `printfarm-update`. For the one-line Docker installer: the folder it installs to, `printfarm` in the home folder when it is not set |
| `PRINTFARM_INSTALL_SOURCE` | the project's repository on GitHub | Where the one-line Docker installer fetches `compose.ghcr.yaml` and `printfarm.env`. It exists for the tests |
| `PRINTFARM_USB_ROOT` | `/Volumes` on a Mac, every USB or internal drive but the system drive on Windows | Where the update helper for Docker Desktop (`printfarm-update-desktop`) looks for USB sticks. It exists for the tests |

How updates work: [update.md](update.md).

### Features in preview

| Variable | Default | Meaning |
|---|---|---|
| `PRINTFARM_PREVIEW` | empty | Features that are not finished, comma-separated: `records`, `firmware`, `power_circuits`. Settings › Features (and the setup wizard) then lists the named ones with a **Preview** mark, so a tester can switch them on. Without it they are listed only on a farm that already has them on. Naming one switches nothing on. Any other name is ignored, with one line in the log at start-up. Restart the app after a change |

### Quality records

| Variable | Default | Meaning |
|---|---|---|
| `PRINTFARM_FFMPEG` | empty | An ffmpeg program of your own for the camera pictures from X1, H2 and P2S printers. Empty means the camera add-on (`/opt/addons/ffmpeg` in Docker), then `ffmpeg` on the path. When it is set, only that file is used, and Settings › Add-ons says so if it does not run |
| `PRINTFARM_CAMERA_STREAMS` | empty | How many printer cameras may be shown live at once on this server ([features/camera-addon.md](../features/camera-addon.md), "Live view"). A whole number from 0 to 64; 0 turns live view off. Empty means the number saved on the camera add-on's row under Settings › Add-ons, else 6, or 2 on a Raspberry Pi. When it is set, that row shows it and cannot change it. Past the limit, and past 2 live views in one session, viewers get the still picture refreshed every 10 s |
| `PRINTFARM_CAMERA_LIVE_SIZE` | `1280x5` | The live view's width in pixels and pictures a second, written `<width>x<pace>` ([features/camera-addon.md](../features/camera-addon.md), "Live view"). Width 320 to 1920, pace 0.5 to 15. A wider or faster view costs more CPU on this server for every camera live (the measured table in camera-addon.md is for 1280x5). A wrong value is logged once and the default used. Shown on the camera add-on's row under Settings › Add-ons |
| `PRINTFARM_CAMERA_SMALL_SIZE` | `640x2` | The same for the smaller view, given to phones and to sign-ins from outside the local network, written as above. A camera that only smaller views have watched since its stream started is read at this size; once someone has watched it full size it is read full size until the stream stops, and the smaller views get no more than this many pictures a second of it |
| `PRINTFARM_RECORDS_DIR` | `records` in the data folder | Where quality records are kept, one folder per record ([features/quality-records.md](../features/quality-records.md)). Point it at a bigger disk or a mounted share if you keep many. The app never deletes these folders, and they are not in the backups |

### Slicing

| Variable | Default | Meaning |
|---|---|---|
| `PRINTFARM_SLICER_URL` | empty | The address of the slicer service, for example `http://slicer:8091`. Empty means no automatic slicing |
| `PRINTFARM_SLICER_KEY` | empty | The key the app and the slicer service share. Set the same value on both sides |

Which slicer version this printfarm belongs with is not a setting: it comes with each version (`/opt/printfarm/slicer.version` in the image), and Settings › Slicing compares it with the slicer in use. In Docker the update helper switches the slicer to it, from a slicer file uploaded with the update or, when an administrator asks there, from ghcr.io ([docker.md](docker.md), "The slicer after an update"). The helper keeps its files beside `compose.yaml` (`compose.yaml.before-slicer`, `slicer.before`) and in `data/updates` (`slicer-status.json`, and `slicer-hold` while new slice jobs wait).

### The full OrcaSlicer in the browser (Docker only)

| Variable | Default | Meaning |
|---|---|---|
| `PRINTFARM_ORCA_GATE_KEY` | empty | The key the app and the gate share, at least 24 random characters. Empty turns the gate off, and "Open OrcaSlicer" then goes to the address saved under Settings › Slicing, if any |
| `PRINTFARM_ORCA_GATE_PORT` | `8443` | The port the browser reaches the gate on. Keep it the same as the port in `compose.yaml` |
| `PRINTFARM_ORCA_EXCHANGE` | empty | The folder the app and OrcaSlicer share (`/exchange` in Docker). Empty turns the exchange folder off |
| `ORCA_GUI_IMAGE` | `lscr.io/linuxserver/orcaslicer:latest` | The OrcaSlicer image. It is set in `.env` next to `compose.yaml`, not in `printfarm.env` |

The gate itself reads five more settings. The defaults fit `compose.yaml`, so change them only when you run the gate in another way.

| Variable | Default | Meaning |
|---|---|---|
| `ORCA_GATE_APP` | `http://printfarm:8000` | Where the gate reaches the app |
| `ORCA_GATE_UPSTREAM` | `orca-gui:3000` | Where the gate reaches OrcaSlicer |
| `ORCA_GATE_LISTEN` | `0.0.0.0:8443` | The address and port the gate listens on |
| `ORCA_GATE_DATA` | `/data` | Where the gate keeps its certificate |
| `ORCA_GATE_NAMES` | empty | Extra names to put in the gate's certificate, comma-separated |

Set-up and the reasons behind it: [docker.md](docker.md) and [features/slicing.md](../features/slicing.md).

### For development and tests

| Variable | Default | Meaning |
|---|---|---|
| `PRINTFARM_SIM_FLEET` | unset (`config/sim-fleet.json` in the development script) | A file with simulated printers. Never set it on a farm machine. Its `archive` list, if any, puts synthetic demo files into an archive that has never had a file |
| `PRINTFARM_SIM_TREE_PORT` | `8040` | The port of `scripts/start-sim-tree.sh`, the simulator that shows another working tree (development only). The script stops with a message, before it touches `data/sim-tree`, when the port is already in use |

Two more are set by the packages and are not for you to change: `PRINTFARM_BUILD` (the version, set in the image) and `PRINTFARM_SUPERVISED` (set by the `.deb` service so that the app knows it is restarted automatically).

## The slicer service

The slicer service is a program of its own, in its own container or on its own machine. In the Docker image all of these are set already; you only set the key.

| Variable | Default | Meaning |
|---|---|---|
| `PRINTFARM_SLICER_KEY` | empty | The key the app must show. Empty lets anyone on the network slice |
| `PRINTFARM_SLICER_PORT` | `8091` | The port the service answers on (Docker image) |
| `PRINTFARM_SLICER_BIN` | `orca-slicer` | The OrcaSlicer program |
| `PRINTFARM_SLICER_PROFILES` | empty | The folders with OrcaSlicer's own profiles |
| `PRINTFARM_SLICER_USER_PROFILES` | a folder in the data folder | Profiles uploaded from the app |
| `PRINTFARM_SLICER_DATADIR` | `.printfarm-slicer` in the home folder | The service's working folder |
| `PRINTFARM_SLICER_XVFB` | `0` | `1` runs OrcaSlicer with an invisible display, for versions that need one |
| `PRINTFARM_SLICER_ORCA_SPEC`, `PRINTFARM_SLICER_ORCA_DIR` | set in the ghcr.io image | Which OrcaSlicer the image fetches at its first start, and where it is unpacked |
| `PRINTFARM_SLICER_VERSION` | read from the program | Overrides the OrcaSlicer version the service reports |

On a Mac, the OrcaSlicer app (2.5.3 when this was checked; the slicer image uses its own pinned version, 2.5.2, named in `packaging/docker/slicer.lock`) keeps its own profiles packed (`.opc`) in the app and in
`~/Library/Application Support/OrcaSlicer/system`, so the slicer service cannot read them there. When you run the
service directly on a Mac, point `PRINTFARM_SLICER_PROFILES` to the JSON profiles from OrcaSlicer's source for the
same version (the `resources/profiles` folder at its release tag). The Docker image has not been checked for this.
The app asks the service for its profile lists again after 5 minutes, and at once while a list is empty.

## Installing without a person at the keyboard

The Linux installer, `printfarm-install-linux.sh`, asks its questions on the screen. With nobody at the keyboard and no answers it only looks at the machine, as `--check` does, and fetches nothing. Its options answer the questions instead (`sh printfarm-install-linux.sh --help` lists them all):

```bash
sudo sh printfarm-install-linux.sh --this-machine --with slicer --without orca --yes
```

| Option | Values | Question it answers |
|---|---|---|
| `--this-machine`, `--stick [FOLDER]` | | The first question: install on this machine, or make an installer USB stick |
| `--with`, `--without` | `slicer`, `orca`, `camera`, or several: `slicer,camera` | The add-ons: automatic slicing, the full OrcaSlicer in the browser, and ffmpeg for the cameras of X1, H2 and P2S printers |
| `--yes` | | Every question gets its default, and what that needs is fetched |
| `--offline` | | Never use the internet; stop instead |
| `--from` | a folder | Where printfarm's files (`printfarm-docker-<version>/`) are. Default: the folder of the installer |
| `--port` | a port number | printfarm's port on the machine. Default `8000`. When it is taken, a person is offered the next free one; a run with no keyboard stops |
| `--login` | `off`, `all` | On the local network: `off` No login, `all` Login required. Not asked; default `off`. Access from outside starts Off and is turned on in the app. `remote` is still taken and works as `off` |
| `--admin` | a user name | Makes this administrator. Not asked: the first administrator is otherwise made in the browser |

The same answers as environment variables, which also older scripts use:

| Variable | Values | Question it answers |
|---|---|---|
| `PRINTFARM_INSTALL_SLICER` | `yes`, `no` | Automatic slicing, as `--with slicer` or `--without slicer`. Unset: added when the USB stick carries it and the machine has room for it |
| `PRINTFARM_INSTALL_ORCA` | `yes`, `no` | The full OrcaSlicer in the browser, as `--with orca` or `--without orca`. Default `no` |
| `PRINTFARM_INSTALL_CAMERA` | `yes`, `no` | The camera add-on (ffmpeg), as `--with camera` or `--without camera`. Unset: added when the USB stick carries it, or with `--yes` |
| `PRINTFARM_INSTALL_YES` | `1` | As `--yes` |
| `PRINTFARM_INSTALL_LOGIN` | `off`, `all` | As `--login`. On `printfarm-deb-installer.sh` and the Docker line, the answer to "Who must log in to printfarm?". With no keyboard and no value: `off`, except under Docker Desktop (a Mac or Windows), where it is `all`. `remote` is still taken and works as `off` |
| `PRINTFARM_ADDONS` | `none`, or `slicing`, `camera`, `orca` joined by commas | The Docker line (`install-docker.sh` and `.ps1`), a new install from the internet: the add-ons, answered ahead, so nothing is asked. Unset: asked at the keyboard (Enter alone: automatic slicing where it fits, and the camera), and without one the same. |
| `PRINTFARM_INSTALL_FROM` | a folder | The Docker line (`install-docker.sh` and `.ps1`): install from a USB stick made for a Mac or a Windows PC, with no internet, as `--from <folder>`. The files to double-click on the stick set it |
| `PRINTFARM_INSTALL_ADMIN` | a user name | As `--admin`. On `printfarm-deb-installer.sh`, the name of the first administrator |
| `PRINTFARM_ADMIN_PASSWORD` | a password of at least 10 characters | The administrator's password. It is passed on to `printfarm create-admin`; the installer does not store it. Without it the installer asks, or the administrator is made afterwards. Read it with `read -rs PRINTFARM_ADMIN_PASSWORD && export PRINTFARM_ADMIN_PASSWORD` rather than typing it in front of the line, where it lands in the shell's history |
| `PRINTFARM_INSTALL_MOVE` | `yes`, `no` | On a machine with printfarm installed from the `.deb`: move it to Docker instead of leaving it as it is. Default `no` |
| `PRINTFARM_INSTALL_WAY` | `docker` | From before 1.0.22: means `--this-machine` |
| `PRINTFARM_INSTALL_ADDUSER_SHA256` | the SHA-256 of `adduser_<version>_all.deb` | `printfarm-deb-installer.sh` only: installs adduser from the stick on a system with no package lists to check it against, without a keyboard. With a keyboard the installer shows the checksum and asks |

`printfarm-deb-installer.sh` (the `.deb`, [deb.md](deb.md)) takes `PRINTFARM_INSTALL_LOGIN`, `PRINTFARM_INSTALL_ADMIN`, `PRINTFARM_ADMIN_PASSWORD` and `PRINTFARM_INSTALL_ADDUSER_SHA256`, and has no add-ons.

`PRINTFARM_ADD=slicing` (PowerShell only; the shell line takes `-s -- --add slicing`) makes the Docker line add automatic slicing to an installation it made ([docker.md](docker.md), "Add it with one line"); `camera` adds the camera add-on (ffmpeg) and `orca` the full OrcaSlicer in the browser, in `compose.override.yaml`. On an installation made with `printfarm-install-linux.sh`, that is `--add slicer`, `--add orca` for the full OrcaSlicer, and `--add camera` for ffmpeg.

The Docker install line (`install-docker.sh`, `install-docker.ps1`) takes `PRINTFARM_INSTALL_LOGIN`, `PRINTFARM_INSTALL_ADMIN` and `PRINTFARM_ADMIN_PASSWORD` the same way, on a new install ([install-docker.md](install-docker.md)).

The stick maker (`printfarm-install-linux.sh --stick`, `printfarm-stick.sh`, `printfarm-stick.ps1`) has the same arrangement. Through `printfarm-install-linux.sh --stick`, `--with`, `--without` and `--yes` set the same variables:

| Variable | Values | Question it answers |
|---|---|---|
| `PRINTFARM_STICK_SYSTEM` | `ubuntu`, `debian`, `ubuntu-24.04`, `ubuntu-26.04`, `debian-12`, `debian-13`, `pios`, `all`, `desktop` | "Which computer will run printfarm?", the system (default `all`). `desktop`: a Mac or a Windows PC with Docker Desktop |
| `PRINTFARM_STICK_DESKTOP` | `mac-arm64`, `mac-amd64`, `windows`, `any` | With `desktop`: which Mac or Windows PC the stick is for. The add-ons are fetched for its processor only; `any` fetches both. Default: the computer of `PRINTFARM_STICK_DOCKER_DESKTOP`, else `any` |
| `PRINTFARM_STICK_DOCKER_DESKTOP` | `no`, `yes`, `mac-arm64`, `mac-amd64`, `windows` | With `desktop`: Docker Desktop's own installer on the stick, for that computer (`yes`: the one of `PRINTFARM_STICK_DESKTOP`). Default `no` |
| `PRINTFARM_STICK_ARCH` | `amd64`, `arm64`, `both` | The same question, the processor (default `both`) |
| `PRINTFARM_STICK_DEST` | a folder | Where to write, instead of asking which USB stick |
| `PRINTFARM_STICK_SUBDIR` | a folder on the stick, `Course/printfarm`; `/` for the top | Where the folder will be on the stick, for the steps it writes, when it is made on this computer and copied onto a stick later. Written straight to a stick, the tool finds it by itself. Without it, the Linux line finds the installer anywhere on the stick ([install-usb.md](install-usb.md), "Other files on the same stick") |
| `PRINTFARM_STICK_SLICER` | `yes`, `no` | "Add-on 1: automatic slicing" (the slicer image and OrcaSlicer). Default `yes` |
| `PRINTFARM_STICK_ORCA` | `yes`, `no` | "Add-on 2: the full OrcaSlicer in the browser". Default `no` |
| `PRINTFARM_STICK_CAMERA` | `yes`, `no` | "Add-on 3: the camera" (ffmpeg). Default `yes` |
| `PRINTFARM_STICK_YES` | `1` | Go ahead without asking for confirmation |

In PowerShell: `-System`, `-Arch`, `-Dest`, `-SubDir`, `-Slicer yes|no`, `-Orca yes|no`, `-Camera yes|no`, `-Desktop mac-arm64|mac-amd64|windows|any`, `-DockerDesktop no|yes|mac-arm64|mac-amd64|windows` and `-Yes`. `PRINTFARM_STICK_WAY` (`-Way`) is gone: the stick is for printfarm in Docker, and the PowerShell tool stops on any other value than `docker`.

The whole USB procedure: [usb.md](usb.md).

## For those who build the packages

| Variable | Meaning |
|---|---|
| `PRINTFARM_CHANNEL` | `release` or `dev`: whether a package is built as a release or as a development build. Without it the Git branch decides (`main` is a release) |
| `PRINTFARM_STICK_SOURCE`, `PRINTFARM_STICK_SYSTEM_SOURCE`, `PRINTFARM_STICK_REGISTRY`, `PRINTFARM_STICK_SLICER_REGISTRY`, `PRINTFARM_STICK_ORCA_RELEASE`, `PRINTFARM_STICK_FFMPEG_RELEASE`, `PRINTFARM_STICK_DD_URL`, `PRINTFARM_STICK_RELEASE`, `PRINTFARM_STICK_VOLUMES`, `PRINTFARM_INSTALL_RELEASE` | Where the stick tool fetches Docker, system packages, the OrcaSlicer image, the slicer image, the OrcaSlicer AppImage, ffmpeg, Docker Desktop's installer and printfarm's own release, the removable volumes it may write to, and the release `printfarm-install-linux.sh` fetches printfarm's files from. They exist for the tests |
| `PRINTFARM_VM`, `PRINTFARM_VM_KEY`, `PRINTFARM_VM_DIR`, `PRINTFARM_URL` | Defaults for the maintenance scripts in `scripts/` (smoke test, trial installation, fetching feedback) |
| `PRINTFARM_FEEDBACK_SOURCE` | Which installation `scripts/fetch_feedback.py` fetches from, a short name such as `farm` or `demo` (default `farm`); reports are kept as `farm-38`, `demo-1`, so installations that number from 1 do not collide |

`PRINTFARM_INSTALL_CHILD`, `PRINTFARM_STICK_INSTALLER` and `PRINTFARM_SLICER_REEXEC` are set by the scripts for themselves. Do not set them.
