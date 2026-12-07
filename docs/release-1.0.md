# Release 1.0: what it was released with (2026-12-07)

`1.0.0` was released 2026-12-07 as the first public version (operator 2026-12-07). It has everything that was planned for 1.0 in the code. It was released with the items under "Before 1.0" either done, decided, or **assumed to work and not verified**: those are listed below as they stood at the release and stay open until someone has run them.

- Every automated test passes.
- Everything new since `0.4.0-beta.10` is tried in the simulator or in containers. Almost none of it is tried on a printer or on a real machine by a person.
- The update channels are tried for real with the first outside users, not before.

## The criteria for 1.0

| Requirement | Status 2026-12-07 |
|---|---|
| Cold start without WAN for `.deb`, Docker and USB stick | Simulated, and tried in containers without a network (the USB installer with Docker and everything from the stick). Not on a real machine with the WAN cable out |
| Update and rollback tested (signed package, USB stick, apt, Docker) | Update from the app is in use on the VM. A deliberate rollback is not tried. There is no apt source yet |
| Restore from a backup on a new machine, with and without the key | Simulated 2026-12-06 |
| Installation from a USB stick by a person without Linux knowledge | Not done |
| The hands-on tests in [roadmap.md](roadmap.md), run or deliberately postponed and marked in [compat-matrix.md](compat-matrix.md) | 7 of 41 done. The rest are sorted into "next visit", "assumed" and "deferred" there |
| No known errors that stop the app or a start | None known. The open beta reports are not gone through again for this release, and the operator decided 2026-12-07 to leave them |
| Unstable tests fixed | `test_form_send_anyway_with_a_blocked_printer_sends_on_first_click` waited too little; fixed 2026-12-07 and run repeatedly. No other known |
| Documentation for external users in English | Done for the product, the guides and the code |
| A licence | AGPL-3.0, chosen by the operator 2026-12-06. `LICENSE` and `THIRD_PARTY.md` are in the repository |
| A notice about fire hazard in the README | In the README. The notice in the app at the first start-up was built and then removed by the operator 2026-12-07 |
| The beta forms off by default, with a link to GitHub Issues | Changed by the operator 2026-12-07: the Feedback button stays on (an administrator can turn it off), since reports are exported as a ZIP file and can be carried on a USB stick. The page says so and links to GitHub Issues |
| No data leaves the house | The app has no telemetry and loads nothing from other hosts |

## Before 1.0 (as it stood at the release)

**Needs the operator and a printer or a machine**

The operator decided 2026-12-07 to treat items 1–5 as assumed to work for 1.0. They stay on the list and in [compat-matrix.md](compat-matrix.md) as not verified, and are never written as verified until they are run.

1. The hands-on tests under "Next visit" in [roadmap.md](roadmap.md): start-failure reasons, a print of a file the app sliced, multi-filament, manual slicing, the Prusa MK4S and XL 2T.
2. The full OrcaSlicer in the browser, by a person. It runs on the VM behind the gate since 2026-12-07, tried only with curl: accept the certificate, open it from the app on a PC and a tablet, log out and see it close, and one failed slice job from the project to a print.
3. The USB installer on a real machine: the simple way and the Docker way, online and without a network, on a PC (amd64) and a Raspberry Pi. So far it is tried only in arm64 containers.
4. The build tool `printfarm-stick.ps1` on a Windows PC (Windows PowerShell 5.1). It is run only in PowerShell 7 on Linux.
5. A deliberate rollback, and a cold start with the WAN cable out.

**Needs a decision or an account**

6. Publishing: done 2026-12-07. The public repository starts with one first commit; the earlier history, with the working records of the development, is kept privately (operator 2026-12-07). The name is `printfarm`. Other small projects on GitHub use the word; trademarks are not checked.
7. The pictures of three printer models in `app/web/static/img/printers/` are generic pictures found on the net (operator 2026-12-07), so their rights are unknown and they cannot be in the public code or packages. Done 2026-12-07: they are out of the tree, the app reads such pictures from the installation's own data folder (`printer-images/`) and shows our own line drawings when there are none. They are still in this private repository's history, which is one more reason the public code starts in a new repository.
8. Public Docker images on ghcr.io (operator 2026-12-07); no apt source, the `.deb` is a download on GitHub Releases.
9. CI on GitHub, and the files for contributors: `.github/workflows/tests.yml` (the tests on Python 3.9 and 3.11), `CONTRIBUTING.md`, `SECURITY.md`, issue templates and a pull request template. Private vulnerability reporting is on, and `main` is protected.
10. Channels (`stable` and `beta`) for the self-update: built (operator 2026-12-07), off by default, with a notice and a download that ends in the usual signature check and "Install" ([features/updates.md](features/updates.md)). Tried against a stand-in for the release list only. To try for real once the repository is public: a check, and a download of the first published update file.

**Open in the code**

11. Upload from OrcaSlicer on a PC straight to the app, and starter projects per model: deferred until after 1.0 (operator 2026-12-07), since it is an addition. The proposal is in [design/orca-gui.md](design/orca-gui.md) and the item is in [roadmap.md](roadmap.md).
12. The working rules of the development sessions (`CLAUDE.md`) are kept out of the repository, and the plan is rewritten as [requirements.md](requirements.md) for public readers (operator 2026-12-07).

## Simulated and physically verified

Per model and firmware this is in [compat-matrix.md](compat-matrix.md), on separate lines. For this release as a whole:

- **Simulated or tried in containers:** everything in the changelog section for 1.0.0.
- **Physically verified since 0.4.0-beta.10:** nothing new. The app as it was in beta.10 is what the farm has run.
