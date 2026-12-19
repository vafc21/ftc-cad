# FTC CAD

A Windows CAD app for FTC robots and subsystems, with an AI assistant. The CAD
runs on the laptop. A Jetson runs Claude Code and Codex and stores the projects.

Status: stage 1 is being built.

- [Design](ftc-cad-design.md)
- [Stage 1 plan](docs/superpowers/plans/2026-12-16-ftc-cad-stage-1.md)

## Installing on Windows

Installers are on this repo's Releases page, one per version tag. Each release has
`FTC-CAD_X.Y.Z_x64-setup.exe` and `FTC-CAD_X.Y.Z_x64-setup.exe.sha256`.

1. Download both files. In PowerShell, `Get-FileHash .\FTC-CAD_X.Y.Z_x64-setup.exe` must print
   the SHA-256 that is in the `.sha256` file (upper or lower case letters, both are fine).
2. Run the installer. It installs for your Windows user only and needs no administrator rights.
3. The installer is not signed, so Windows SmartScreen warns once ("Windows protected your PC").
   Choose **More info**, then **Run anyway**.

Installers come from releases. To try a change before it is released, open the CI workflow on
the Actions page, choose **Run workflow** with **installer** ticked; the run keeps the installer
14 days as the artifact `installer`. Ordinary pushes don't build one (Windows minutes cost double).

## Releasing a version

1. Set `version` in `app/src-tauri/tauri.conf.json` to the new version `X.Y.Z`, and push.
2. Push the tag `vX.Y.Z` on that commit. The Release workflow (`.github/workflows/release.yml`)
   checks that the tag is `v` + that version and that the version has no release yet, runs every
   test (app, engine, Windows, server), builds the installer and creates the GitHub Release with
   the installer and its SHA-256. If anything fails, there is no release.

A published version is never replaced: a tag is never moved or reused, and the workflow refuses
to make a second release for a tag or to publish a tag that was moved during its run. A fix gets
a new version. Only a draft release left by a failed upload may be deleted by hand, and the same
tag run again.

The Windows engine's packages are pinned with their SHA-256 in `engine/requirements-windows.lock`,
and the Jetson server's in `server/requirements-jetson.lock`, so that a release can be built again
with the same parts. To change one, make the lock again with the command in its first lines.

## License

FTC CAD's own code is under the [MIT License](LICENSE). The Windows installer also carries
third-party software under its own licenses, among them Python, build123d, OCP and Open CASCADE
(LGPL 2.1 with an exception), three.js and Tauri; their license files ship inside the installed
app. The AI programs (Claude Code, Codex) are not part of this repository or the installer.
