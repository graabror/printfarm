# Security

printfarm controls machines that heat up and move, and it holds the access codes of the printers. We take reports seriously.

## Reporting a problem

**Do not open a public issue.** Use GitHub's private reporting: the **Security** tab of this repository, then **Report a vulnerability**. Only the maintainers see it.

Please include:

- the printfarm version (Settings › About and setup) and how it is installed (`.deb`, Docker or from source);
- what an attacker needs (to be on the local network, to be logged in, which role);
- the steps, and what happens.

Take out real addresses, serial numbers, access codes and keys. We answer as soon as we can, tell you what we found, and name you in the release notes if you want.

## Supported versions

The latest release gets security fixes. There are no fixes for older versions: update.

## What printfarm assumes

It helps to know what is inside the design and what is not:

- printfarm is made for a **local network you trust more than the internet**. It is not hardened to stand directly on the internet; put a VPN or a reverse proxy with its own login in front (the configuration guide has a section).
- Login can be set to nobody, only from outside the local network, or everyone. With login off, every device on the network is an administrator and can change everything.
- The printers' own local interfaces (Bambu Lab Developer Mode, PrusaLink) have weaknesses printfarm cannot remove. The access codes are stored encrypted with a key file in the data folder; whoever has both the database and the key has the codes.
- The optional full OrcaSlicer in the browser is treated as untrusted: it runs on a network of its own behind a gate, can read the files in the archive and add files, and never sees the database, the key or the printers.
- printfarm is **not a safety device**. It does not detect fire and must not be the only thing between a printer and a hazard. See the safety note in the [README](README.md).

Reports about any of these being weaker than described here are welcome.
