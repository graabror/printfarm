# Licence and setup for automatic slicing (2026-11-25)

Licence assessment for automatic slicing with OrcaSlicer (AGPL), step 3 of the final phase. How slicing works now: [slicing.md](../features/slicing.md).

This is a technical assessment, not legal advice. If the software is sold or handed out outside our own business, a lawyer who knows GPL/AGPL should read it.

## Short answer

- The app can use OrcaSlicer, PrusaSlicer and Bambu Studio without the app's own code becoming AGPL. That requires the slicer to run as a separate program (command line or its own service) that only gets files and settings in and gives files out.
- If we package the slicer with the app (in the `.deb` or the Docker image), we must follow the AGPL for the slicer: include the licence text, and make the source code for exactly that version available. This does not apply to the app's own code.
- If we change the slicer or an AGPL-licensed API wrapper, and someone uses it over the network, we must also offer the source code for the changes (AGPL § 13). We avoid that by using upstream unchanged and writing our own wrapper.
- **Recommendation (built):** a separate, optional package and image, `printfarm-slicer`. It contains unchanged OrcaSlicer, the licence text and the source code for exactly that version. The app talks to it over HTTP through our own small service. No slicer code is part of the app.

## The licences

| Program | Licence | Note |
|---|---|---|
| OrcaSlicer | AGPL-3.0 | Command line: `--load-settings`, `--load-filaments`, `--arrange`, `--slice`, `--export-3mf` ([wiki](https://www.orcaslicer.com/wiki/cli/cli_actions), [cli mode](https://www.orcaslicer.com/wiki/cli/cli_mode)) |
| PrusaSlicer | AGPL-3.0 | Command line: `--export-gcode` and `--export-bgcode`. Also packaged in Debian and Ubuntu ([binary distributions](https://github.com/prusa3d/PrusaSlicer/wiki/PrusaSlicer-on-Linux---binary-distributions)) |
| Bambu Studio | AGPL-3.0 | Command line ([Command Line Usage](https://github.com/bambulab/BambuStudio/wiki/Command-Line-Usage)). The network module is closed, but is not needed for slicing |
| Bambuddy's slicer-api / orca-slicer-api | Not confirmed (AFKFelix/orca-slicer-api, fork by maziggy) | Used only as a reference for what the interface looks like ([README](https://raw.githubusercontent.com/maziggy/bambuddy/main/slicer-api/README.md)). We write our own |

**Why the app does not become AGPL:** the FSF regards programs that communicate through the command line, pipes or the network as separate programs, as long as they do not share internal data structures. The line is not entirely fixed, and in the end it is a legal question. Our use is at the safe end: files and settings in, files out.

## What we must do when the slicer is included

1. Include the AGPL text and the copyright notices for the slicer in the package and the image.
2. Make the source code for exactly that version available the same way as the package (a tarball next to the `.deb` and the image, since the receiver may have no network). A link to the GitHub tag is not enough without a network.
3. Put no restrictions on the slicer beyond the AGPL.
4. Build the slicer from unchanged upstream (a fixed tag), or use the official binary build, and record the version and checksum.
5. Keep the app's own code and our wrapper separate from the slicer's code.

## Where slicing runs

| | amd64 (Ubuntu and Debian) | arm64 (Raspberry Pi 4 and 5) |
|---|---|---|
| OrcaSlicer | Official AppImage and Flatpak | Official aarch64 AppImage and Flatpak from 2.5.0 ([release 2.5.0](https://www.orcaslicer.com/wiki/releases/release_2_5_0_rc)). Older versions only from the community ([orca-slicer-arm64](https://github.com/kldzj/orca-slicer-arm64)) |
| PrusaSlicer | Official and distribution package | Distribution package (Debian and Raspberry Pi OS), usually an older version. An official aarch64 build is uncertain after 2.6 ([forum](https://forum.prusa3d.com/forum/prusaslicer/prusaslicer-2-6-alpha-beta-rc-releases-missing-linux-aarch64-builds-why)) |

- `printfarm-slicer` runs as its own service, on the same machine or another one.
- On a Raspberry Pi it is installed only if the aarch64 build works. Otherwise the app points to a slicer service on another machine in the network.
- The app always shows which slicer, version and profile were used, and says clearly when slicing is not available.

## The operator's choices (2026-11-25)

1. **The app's own licence:** closed, for our own use. No duty to share the app's source code.
2. **Receivers:** the packages are installed only in our own farm.

When software is only copied to our own machines in the same business, it is usually not regarded as "conveying" the slicer to others, so in practice the AGPL duties above do not apply. We follow them anyway: the licence text and the source code for the slicer version are in `printfarm-slicer`. It costs little, and it is right if the packages are one day given to others. If the choice changes to selling or handing out, the points apply in full, and this document must be read again.

## Status of the open points

- **Headless command line:** confirmed on amd64. OrcaSlicer 2.5.2 slices without a display or Xvfb in the slicer image on the Ubuntu VM (2026-11-26). Open on arm64 (Pi OS) ([roadmap.md](../roadmap.md)).
- **orca-slicer-api:** not used; we wrote our own wrapper.
- **Profiles:** the system profiles come from the OrcaSlicer source tarball of the same version and are covered by its licence. Custom profiles are uploaded by the administrator. Open: whether we may ship our own locked profiles if the packages are handed out.

## The full OrcaSlicer in the browser, a third-party image (2026-12-06)

For [orca-gui.md](orca-gui.md): an optional Compose profile that names `lscr.io/linuxserver/orcaslicer`, which the user pulls from its source. Read on 2026-12-06:

| Part | Licence | Read |
|---|---|---|
| The packaging (`linuxserver/docker-orcaslicer`) | GPL-3.0 | The `LICENSE` file: the GPL version 3 text, with no copyright line of the project's own |
| OrcaSlicer inside the image | AGPL-3.0 | `LICENSE.txt` upstream. The image fetches the release when it is built |
| The base image (`docker-baseimage-selkies`) | GPL-3.0 | The label on GitHub only, not the file. It bundles Selkies, a window manager, audio and print services |
| Terms for pulling or using the images | None found | Their documentation front page and the page on container branding. Their main site and support policy were not read |

The packaging's README does not say where the source for the OrcaSlicer binary in the image can be had. That duty is on the one who distributes the image, not on the one who names it.

What it means for us:

- **We name the image; we do not distribute it.** A line in `compose.yaml` and a pull command copy nothing. The user fetches the image from linuxserver.io, who are then the ones conveying it. The GPL and AGPL duties for the image stay with them.
- **The app stays a separate program.** It links to the web interface and shares one folder with it. That is the same separation as for the slicer service above, and looser.
- **The image must stay out of our packages.** If it went into the USB installer or a release bundle, we would convey the whole image and owe the licence texts and the source for OrcaSlicer and every GPL part in it. We cannot do that for an image we do not build. An operator who saves the image to a file for the business's own offline machines is in the same position as with our own slicer image (see "The operator's choices").
- **We do not change it.** AGPL § 13 is about modified versions used over a network. We run the image as it is.
- **Their branding note** applies to those who build on their base images. We do not.

Open: the base image's licence file, their main site and their support policy are not read. None of them changes the first point, because we still only name the image.

## Sources

- [linuxserver/docker-orcaslicer](https://github.com/linuxserver/docker-orcaslicer) and its [documentation](https://docs.linuxserver.io/images/docker-orcaslicer/)
- [OrcaSlicer LICENSE.txt](https://github.com/OrcaSlicer/OrcaSlicer/blob/main/LICENSE.txt)

- [OrcaSlicer CLI Actions](https://www.orcaslicer.com/wiki/cli/cli_actions) and [CLI mode](https://www.orcaslicer.com/wiki/cli/cli_mode)
- [OrcaSlicer 2.5.0 RC](https://www.orcaslicer.com/wiki/releases/release_2_5_0_rc)
- [orca-slicer-arm64 (community)](https://github.com/kldzj/orca-slicer-arm64)
- [Bambu Studio Command Line Usage](https://github.com/bambulab/BambuStudio/wiki/Command-Line-Usage)
- [PrusaSlicer on Linux](https://github.com/prusa3d/PrusaSlicer/wiki/PrusaSlicer-on-Linux---binary-distributions)
- [Bambuddy slicer-api README](https://raw.githubusercontent.com/maziggy/bambuddy/main/slicer-api/README.md)
- [GNU GPL FAQ (mirror)](https://www.southampton.ac.uk/~qs2g22/mirror/www.gnu.org/licenses/gpl-faq.html): separate programs and communication
- [ifrOSS: when must independently developed software be licensed under the GPL](https://www.ifross.org/en/when-does-independently-developed-software-have-be-licensed-under-gpl)
