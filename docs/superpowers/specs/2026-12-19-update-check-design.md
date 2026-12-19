# FTC CAD: checking for a newer version

Date: 2026-12-19. Status: approved by Vlad on 2026-12-19 ("yes" to the update check first, as proposed). A small change; it adds to [the main design](../../../ftc-cad-design.md), whose stage 4 lists "polished installer with updates".

Labels: **[Vlad]** = Vlad said it or approved it. **[Call]** = chosen for Vlad, who can change it.

## What it is for

- A "Check for updates" button, and the same check by itself every time the app opens. [Vlad]
- People on the team learn that a newer FTC CAD exists without anyone telling them.

**Not the goal:** installing an update by itself, updating the Jetson, betas or pre-releases.

**It has failed if** the app says it is up to date when a newer release exists, nags about the version it already has, slows down or blocks opening, or sends anything about the laptop or the team to GitHub beyond the request itself.

## Approaches

| | How | Trade-off |
|---|---|---|
| **A. Ask GitHub for the newest release** (picked) [Call] | The app reads `https://api.github.com/repos/vafc21/ftc-cad/releases/latest` (public since 2026-12-19, no key). Newer: it shows the version with Download, which opens the release page; Vlad runs the installer. | Small. Installing stays one manual step. |
| B. Tauri's updater | The app downloads and installs by itself. | Needs a signing key kept safe, signed release files and a second release format. Later, with the signed installer. |
| C. Ask the Jetson | The server knows the newest version. | Laptops without a server key would never learn of updates, and the Jetson needs internet for it. |

## How it works

- **When:** once each time the app opens, a few seconds after the window shows, so opening is never slower; and when "Check for updates" is pressed (in Settings). [Vlad, Call for the place]
- **Where it asks:** only that one fixed address, from the app's Rust side. Nothing is sent but the request; no laptop id, no key, no project. This is the only place the app talks to the internet; everything else still goes only to the server over Tailscale. [Call]
- **What counts as newer:** the release's tag `vX.Y.Z` compared with the app's own version by number (0.10.0 is newer than 0.9.0). Drafts and pre-releases are never offered. A tag that isn't `vX.Y.Z` is ignored. [Call]
- **What it shows:**
  - newer: a quiet line in the top bar, "FTC CAD 0.1.1 is available · Download", until the app closes; "Download" opens the release page in the browser. Not a pop-up. [Call]
  - pressed and up to date: "FTC CAD 0.1.0 is the newest version." in Settings.
  - pressed and GitHub can't be reached: "Can't check for updates right now. Check your internet." The automatic check says nothing when it fails. [Call]
- **The release page link** is built from the fixed repository and the checked tag, never taken from GitHub's answer, so a bad answer can't send Vlad to another site. [Call]
- At most one check runs at a time; GitHub's limit of 60 requests an hour per address is never close.

## Done means

- On v0.1.0 with v0.1.1 released, opening the app shows the line within a few seconds, and Download opens the v0.1.1 release page.
- On the newest version, opening shows nothing, and the button says it is the newest.
- With Wi-Fi off, opening is as fast as before and shows nothing; the button shows the can't-check sentence.
- Tests cover version comparison (0.10.0 > 0.9.0, equal, older, bad tags, drafts, pre-releases) and that the link is built from the tag.

## Left to the builder

Where the Rust request lives, the request's timeout (a few seconds), and the exact styling, following the app's existing patterns.
