# Configuration reference

printfarm works with its defaults. You need this page only when you want to change how it runs: who must log in, which port it answers on, a reverse proxy in front, a slicer on another machine, or an installation without a person at the keyboard.

Everything a person changes day to day (printers, racks, start rules, users, texts, notifications, backups) is in the app under **Settings** and is described in the [user guide](../../app/web/help/user-guide.md). The settings on this page are environment variables. They are read when the program starts, so restart it after a change.

## Where the settings are

| Installation | File | After a change |
|---|---|---|
| USB stick, simple, or `.deb` | `/etc/printfarm/printfarm.env` | `sudo systemctl restart printfarm` |
| Docker | `printfarm.env` next to `compose.yaml` | `docker compose up -d` |
| Development | the shell, before `./scripts/start-sim.sh` | start again |

You own the file: an update never overwrites it. It holds no printer secrets. The printers' access codes are stored encrypted in the database.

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
| Power circuits (Settings › Features) | off | |
| A circuit's fuse / limit | 16 A / 80 % of the fuse | 10, 16 or 20 A at 230 V / 10–100 % |
| Heating draw per model | P1S, P1P, X1C 1100 W; H2S 1800 W; H2D 2200 W; CORE One 240 W; any other model 1100 W | 0–10000 W |

How each rule works, and what counts as heating: [features/queue-and-start.md](../features/queue-and-start.md), "Start rules".

## The app

### Address and storage

| Variable | Default | Meaning |
|---|---|---|
| `PRINTFARM_HOST` | `0.0.0.0` | The address the app listens on. `127.0.0.1` makes it reachable only from the machine itself (the development script uses this) |
| `PRINTFARM_PORT` | `8000` | The port, or several separated by commas. The `.deb` package uses `8000,80`. In Docker, change the port on the host in `compose.yaml` instead |
| `PRINTFARM_DATA_DIR` | `data/` in development, `/var/lib/printfarm` with `.deb`, `/data` in Docker | The database, the file archive, backups and the key file |
| `PRINTFARM_SECRET_KEY_FILE` | `secret.key` in the data folder | The key that encrypts the printers' access codes. Without this file the stored codes cannot be read |
| `TZ` | the machine's time zone, `Etc/UTC` in Docker when unset | The time zone for times in logs and backup names (Docker) |

**Your own pictures of printer models.** The tiles show a picture of the common printer models and a line drawing of the rest. To show your own pictures instead, put PNG files of at most 200 kB in the folder `printer-images` in the data folder, with exactly these names: `bambu-h2.png` (the H2 series), `bambu-enclosed.png` (P1S, P2S, X1 and the other enclosed Bambu models), `prusa-core-one.png` (CORE One and CORE One L), `prusa-mk4.png` (MK4, MK4S and MK3.9), `prusa-xl.png` (XL with one tool head) and `prusa-xl-multi.png` (XL with two or five tool heads). They are picked up without a restart, and a picture of your own replaces the one that comes with printfarm. Use pictures you have the right to use.

### Login and networks

| Variable | Default | Meaning |
|---|---|---|
| `PRINTFARM_REQUIRE_LOGIN` | `off` | `off`: nobody logs in, and every device on the network is an administrator and can change everything. `remote`: only devices outside the local network log in. `all`: everyone logs in. This is the starting value: once an administrator chooses under Settings › Remote access (or in the setup), that choice is kept in the database and wins over this variable. A restore never makes it less strict, and an import never sets it. With `off`, access from outside is turned off at start-up and cannot be turned on. Locked out: `printfarm create-admin` (or `printfarm setup-code`) on the machine, log in, and choose again |
| `PRINTFARM_LOCAL_NETS` | the private address ranges (`10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`, the machine itself and `fc00::/7`) | Which networks count as local when login is `remote`. Comma-separated |
| `PRINTFARM_REMOTE_NETS` | empty | Networks that always count as outside, even when they are inside a local range. Use it for a VPN's address range |
| `PRINTFARM_COOKIE_SECURE` | `0` | Set `1` when the app is reached only over HTTPS. The login cookie is then never sent over plain HTTP |

### Behind a reverse proxy

| Variable | Default | Meaning |
|---|---|---|
| `PRINTFARM_TRUST_FORWARDED` | `0` | Set `1` so that the app reads the visitor's address from the `X-Forwarded-For` header. Without it every visitor seems to come from the proxy, and a request that carries a forwarding header counts as coming from outside the local network |
| `PRINTFARM_TRUSTED_PROXIES` | the machine itself | The addresses of the proxies whose header the app believes. Comma-separated addresses or ranges |
| `PRINTFARM_ALLOWED_HOSTS` | empty | Extra host names the app answers to, comma-separated. See below |

The app always answers to IP addresses, to names without a dot (`printfarm`) and to names that end in `.local`, `.localhost`, `.lan`, `.home.arpa`, `.internal` or `.localdomain`. Any other name, for example `printfarm.example.com`, must be listed in `PRINTFARM_ALLOWED_HOSTS`, or the app refuses the request. This protects against a web page on the internet that points its own name at the farm machine.

A tunnel or proxy that sends no forwarding header (a plain TCP tunnel, `ssh -R`, a funnel) makes every visitor from the internet look like the machine itself, so with `PRINTFARM_REQUIRE_LOGIN` `off` or `remote` they get in without logging in, whatever Remote access is set to. Use a proxy that sends `X-Forwarded-For`, with `PRINTFARM_TRUST_FORWARDED=1` and `PRINTFARM_TRUSTED_PROXIES`, or choose that everyone logs in (`all`).

### Behind a CDN or a second proxy

A CDN (Cloudflare, Fastly, Akamai and the like) or a second proxy in front of the first one is one more hop. The app walks back through `X-Forwarded-For` only past the proxies in `PRINTFARM_TRUSTED_PROXIES`, so when only the proxy on the machine is trusted, the app stops at the CDN and sees the CDN's address for every visitor. The remote sign-ins under Settings › Remote access then list the CDN's addresses, and a lock-out after wrong passwords hits everyone who comes through the same CDN address.

Settings › Remote access warns that this may be so when every successful remote sign-in in the period (at least three) points that way: either a header such as `CF-Connecting-IP`, `True-Client-IP` or `Fastly-Client-IP` named another client than the address the app used, or at least three users signed in from one network (`/16`) that is not a private range, the carriers' shared range `100.64.0.0/10` or a network in `PRINTFARM_REMOTE_NETS`. Refused sign-ins are not counted, since anyone can send such a header with a wrong password. The app fetches nothing to find this out and ships no CDN's address list. The warning is a hint, not proof: check with whoever runs the proxy before changing anything.

To fix it, keep `PRINTFARM_TRUST_FORWARDED=1` and add the CDN's published address ranges to `PRINTFARM_TRUSTED_PROXIES`, after the proxy on the machine, for example `127.0.0.1,::1,` followed by the CDN's ranges, comma-separated (Cloudflare lists its ranges on its own site, under "IP ranges"). Take the list from the CDN itself, and update it when the CDN changes it: a range left out makes those visitors look like the CDN again. Only trust ranges that the CDN itself publishes, never the addresses in the sign-in list: a trusted address can name any visitor it likes, including one on the local network. When the CDN is trusted, the address in its header and the address the app uses are the same, and the warning goes.

Remote access as a whole is described in [features/camera-and-remote.md](../features/camera-and-remote.md).

### Updates

| Variable | Default | Meaning |
|---|---|---|
| `PRINTFARM_UPDATE_DIRS` | empty (`/usb` in Docker, `/media` in the `.deb` example) | Folders where the app looks for an update on a USB stick, separated by colons. Empty turns "Check USB stick" off |
| `PRINTFARM_UPDATE_FEED` | the project's GitHub Releases | The list of releases the app reads when an administrator has chosen an update channel under Settings › Update. Set it to a mirror in the same format to keep the request inside the house. Nothing is asked while the channel is Off |
| `PRINTFARM_UPDATE_MODE` | empty | `pull` is set by `compose.ghcr.yaml`: Settings › Update then shows the `docker compose pull` command instead of taking update files |
| `PRINTFARM_TAG` | `latest` | Which version `compose.ghcr.yaml` fetches from ghcr.io. In `.env` next to the compose file; the one-line Docker installer writes it there when it is set |
| `PRINTFARM_HOST_PORT` | `8000` | The port on the machine with `compose.ghcr.yaml`. In `.env` next to the compose file; the one-line Docker installer writes it there when it is set ([install-docker.md](install-docker.md)) |
| `PRINTFARM_DIR` | the folder of the script | The folder with `compose.yaml`, for the Docker update helper `printfarm-update`. For the one-line Docker installer: the folder it installs to, `printfarm` in the home folder when it is not set |
| `PRINTFARM_INSTALL_SOURCE` | the project's repository on GitHub | Where the one-line Docker installer fetches `compose.ghcr.yaml` and `printfarm.env`. It exists for the tests |

How updates work: [update.md](update.md).

### Quality records

| Variable | Default | Meaning |
|---|---|---|
| `PRINTFARM_RECORDS_DIR` | `records` in the data folder | Where quality records are kept, one folder per record ([features/quality-records.md](../features/quality-records.md)). Point it at a bigger disk or a mounted share if you keep many. The app never deletes these folders |
| `PRINTFARM_REPORT_FONTS` | empty | A folder with `DejaVuSans.ttf`, `DejaVuSans-Bold.ttf` and `DejaVuSansMono.ttf` for the quality report. Without it the app looks in `fonts` next to the program and in the system's font folders (`fonts-dejavu-core`). Without any of them, Ukrainian text in the report shows as "?" and the record page says so |

### Slicing

| Variable | Default | Meaning |
|---|---|---|
| `PRINTFARM_SLICER_URL` | empty | The address of the slicer service, for example `http://slicer:8091`. Empty means no automatic slicing |
| `PRINTFARM_SLICER_KEY` | empty | The key the app and the slicer service share. Set the same value on both sides |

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

On a Mac, OrcaSlicer (2.5.3) keeps its own profiles packed (`.opc`) in the app and in
`~/Library/Application Support/OrcaSlicer/system`, so the slicer service cannot read them there. When you run the
service directly on a Mac, point `PRINTFARM_SLICER_PROFILES` to the JSON profiles from OrcaSlicer's source for the
same version (the `resources/profiles` folder at its release tag). The Docker image has not been checked for this.
The app asks the service for its profile lists again after 5 minutes, and at once while a list is empty.

## Installing without a person at the keyboard

The USB installer asks its questions on the screen. Each question can be answered beforehand with a variable, so that the installation runs by itself:

```bash
sudo PRINTFARM_INSTALL_WAY=docker PRINTFARM_INSTALL_LOGIN=remote PRINTFARM_INSTALL_ADMIN=admin sh printfarm-installer.sh
```

| Variable | Values | Question it answers |
|---|---|---|
| `PRINTFARM_INSTALL_WAY` | `simple`, `docker` | How to install. Default `docker` when the stick carries automatic slicing, else `simple` |
| `PRINTFARM_INSTALL_LOGIN` | `off`, `remote`, `all` | Who must log in. With no keyboard and no value: `remote` |
| `PRINTFARM_INSTALL_ADMIN` | a user name | The name of the first administrator |
| `PRINTFARM_ADMIN_PASSWORD` | a password of at least 10 characters | The administrator's password. It is passed on to `printfarm create-admin`; the installer does not store it. Without it, create the administrator afterwards with `sudo printfarm create-admin`. Read it with `read -rs PRINTFARM_ADMIN_PASSWORD && export PRINTFARM_ADMIN_PASSWORD` rather than typing it in front of the line, where it lands in the shell's history |
| `PRINTFARM_INSTALL_SLICER` | `yes`, `no` | Automatic slicing (Docker). Unset: installed when the USB stick carries it and the machine has room for it; `no` leaves it out |
| `PRINTFARM_INSTALL_ORCA` | `yes`, `no` | The full OrcaSlicer in the browser (Docker). Asked only when it is on the stick; `yes` fetches it otherwise. Default `no` |
| `PRINTFARM_INSTALL_ADDUSER_SHA256` | the SHA-256 of `adduser_<version>_all.deb` | Installs adduser from the stick on a system with no package lists to check it against, without a keyboard. With a keyboard the installer shows the checksum and asks |
| `PRINTFARM_INSTALL_MOVE` | `yes`, `no` | On a machine with printfarm installed the simple way: move it to Docker instead of updating it. Default `no` |

`PRINTFARM_ADD=slicing` (PowerShell only; the shell line takes `-s -- --add slicing`) makes the Docker line add automatic slicing to an installation it made ([docker.md](docker.md), "Add it with one line").

The Docker install line (`install-docker.sh`, `install-docker.ps1`) takes `PRINTFARM_INSTALL_LOGIN`, `PRINTFARM_INSTALL_ADMIN` and `PRINTFARM_ADMIN_PASSWORD` the same way, on a new install ([install-docker.md](install-docker.md)).

The tool that fills the USB stick with what Docker needs (`printfarm-stick.sh`, `printfarm-stick.ps1`) has the same arrangement:

| Variable | Values | Question it answers |
|---|---|---|
| `PRINTFARM_STICK_SYSTEM` | `ubuntu-24.04`, `ubuntu-26.04`, `debian-12`, `debian-13`, `pios`, `all` | A smaller stick for one system (default `all`; not asked) |
| `PRINTFARM_STICK_ARCH` | `amd64`, `arm64`, `both` | A smaller stick for one processor (default `both`; not asked) |
| `PRINTFARM_STICK_WAY` | `simple`, `docker` | One file, or Docker with automatic slicing (the answer to "Automatic slicing?"; default `docker`) |
| `PRINTFARM_STICK_DEST` | a folder | Where to write, instead of asking which USB stick |
| `PRINTFARM_STICK_SLICER` | `yes`, `no` | Whether to bring automatic slicing (the slicer image and OrcaSlicer). Default `yes` |
| `PRINTFARM_STICK_ORCA` | `yes`, `no` | Whether to bring the full OrcaSlicer image for the browser. Not asked; default `no` |
| `PRINTFARM_STICK_YES` | `1` | Go ahead without asking for confirmation |

The whole USB procedure: [usb.md](usb.md).

## For those who build the packages

| Variable | Meaning |
|---|---|
| `PRINTFARM_CHANNEL` | `release` or `dev`: whether a package is built as a release or as a development build. Without it the Git branch decides (`main` is a release) |
| `PRINTFARM_STICK_SOURCE`, `PRINTFARM_STICK_SYSTEM_SOURCE`, `PRINTFARM_STICK_REGISTRY`, `PRINTFARM_STICK_SLICER_REGISTRY`, `PRINTFARM_STICK_ORCA_RELEASE`, `PRINTFARM_STICK_RELEASE`, `PRINTFARM_STICK_VOLUMES` | Where the stick tool fetches Docker, system packages, the OrcaSlicer image, the slicer image, the OrcaSlicer AppImage and printfarm's own release, and the removable volumes it may write to. They exist for the tests |
| `PRINTFARM_VM`, `PRINTFARM_VM_KEY`, `PRINTFARM_VM_DIR`, `PRINTFARM_URL` | Defaults for the maintenance scripts in `scripts/` (smoke test, trial installation, fetching feedback) |
| `PRINTFARM_FEEDBACK_SOURCE` | Which installation `scripts/fetch_feedback.py` fetches from, a short name such as `farm` or `demo` (default `farm`); reports are kept as `farm-38`, `demo-1`, so installations that number from 1 do not collide |

`PRINTFARM_INSTALL_CHILD` and `PRINTFARM_SLICER_REEXEC` are set by the scripts for themselves. Do not set them.
