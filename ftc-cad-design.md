# FTC CAD app: design

Working name: **FTC CAD**. Date: 2026-12-15. Status: approved by Vlad on 2026-12-16.

How to read the labels: **[Vlad]** = Vlad said it. **[Call]** = chosen for Vlad, who can change it. **[Notes]** = from Vlad's own project notes.

## 1. What it is and why

A Windows CAD app for designing FTC robots and their subsystems (claw, arm, intake, slide mount, turret) with an AI assistant. Vlad types a request, the model changes in 3D, and Vlad exports files to build from.

- **One user, several laptops, each on a different thing.** [Vlad]
- **The AI command line tools don't run on the laptop.** Claude Code and Codex run on a Jetson (8 GB RAM) that Vlad has logged in. The app talks to the Jetson over an API. [Vlad]
- **Vlad picks the AI model**, and each one shows its current CAD rank as a number. [Vlad]
- **Nice to look at and use, and fine on decent, not crazy, hardware.** [Vlad]

## 2. Goals, non-goals, failures

**Goals**
1. Go from a typed request to a correct 3D part without leaving the app.
2. Open real vendor parts and Vlad's own robot, and export files that work in Onshape, a 3D printer and a CNC router.
3. Work on several laptops at once without losing anything.
4. Catch the mistakes that hurt earlier robots: made-up part sizes, parts that aren't attached, things that don't fit the size limit.

**Non-goals for now:** a full Fusion-style sketcher, stress analysis, match simulation, designing a whole robot in one prompt, live Onshape sync, accounts with passwords (teammates are people with positions, see the 2026-12-19 design), public release.

**It has failed if, even though it runs:**
- a made-up vendor part gets into a design without being flagged
- the app switches to a different AI model without asking
- an AI change can't be undone, or a laptop overwrites another laptop's work
- the app is useless whenever the Jetson is off

## 3. Constraints

- **Jetson:** 8 GB RAM, assumed to be an Orin Nano on a current system image (Ubuntu 20.04 or newer, which Claude Code requires). [Call] It must not do heavy geometry. In Vlad's notes, one full robot export took 15 to 20 minutes and CAD jobs overheated the server. [Notes]
- **Laptops:** target is Windows 11, Intel or AMD chip, 16 GB RAM, built-in graphics, and Vlad is allowed to install software on them. [Call] The CAD engine has no package for Windows on ARM (Snapdragon).
- **Logins:** Anthropic's published rules don't allow routing other people's requests through one person's Claude plan. They don't directly cover an app only its owner uses. OpenAI's terms forbid sharing an account and don't mention this setup; its Codex docs recommend API keys for automated jobs such as CI. So this stays single-user unless Vlad switches the AI on for someone on the Jetson (`sudo ftccad-server ai NAME on`, which warns first). If teammates join, they need their own logins or API keys.
- **If Codex can't be used** (rules, or it can't be locked down), the app runs with Claude only. Paid API keys are never switched on without asking Vlad. [Call]
- **Usage:** jobs count against Vlad's normal Claude and ChatGPT plan limits, and against FTC CAD's share of each limit (`sudo ftccad-server limit`, see the 2026-12-18 design).
- **Vendor files:** no written CAD licence was found for goBILDA or REV. Download for own use, at least 10 seconds between requests per site, never republish. [Notes]

## 4. Approaches considered

| | How | Trade-off |
|---|---|---|
| **A. Own app, CAD on the laptop** (picked by Vlad) | Laptop does geometry and drawing; Jetson runs the AI and stores projects | Bigger install, but fast, and works with the Jetson off |
| B. Everything on the Jetson | Laptop is a thin window | Tiny install, but all laptops share 8 GB and nothing works offline |
| C. AI helper for Onshape | Build only the assistant | Least work, but not Vlad's own app; the notes also record yearly API caps and a failed robot upload |

**CAD engine: build123d, not CadQuery or OpenSCAD.** [Call] Vlad was told CadQuery when picking A; this is a change.
- OpenSCAD can't open or save STEP, which is what FTC parts come in.
- build123d and CadQuery share the same geometry engine. Vlad's own December research picked build123d, and Vlad's existing robot tools use it. [Notes]
- build123d 0.14.0's engine has ready-made packages for both Windows and the Jetson's chip (checked on PyPI, 2026-12-15).

## 5. How it fits together

```
 Laptop 1 (claw)      Laptop 2 (intake)      Laptop 3 ...
 +------------------+ +------------------+
 | 3D view, chat    | | 3D view, chat    |
 | sliders, code    | | sliders, code    |
 | build123d engine | | build123d engine |
 +--------+---------+ +--------+---------+
          |   private Tailscale link  |
          +-------------+-------------+
                        |
              Jetson: API server
         projects, versions, job queue,
         part files, model ranks
              |                 |
        Claude Code CLI     Codex CLI
              |                 |
           Claude             GPT      (cloud)
```

**What happens when Vlad types "make the hole 5 mm wider":**
1. The app sends the message, the current design code and whatever is selected to the Jetson.
2. The Jetson starts the chosen model's CLI. The CLI gets only our CAD tools, and the helper tool where helpers are on (Claude Code since 2026-12-18; not Codex, see `deploy/jetson/README.md`).
3. The AI edits the code. To test it, it calls a tool; the Jetson passes that call back to **the laptop that asked**, which runs the code, measures it and takes pictures.
4. The AI sees the real result (errors, sizes, pictures), fixes problems and finishes.
5. The app shows the change as a before/after. Vlad keeps it or undoes it.

So the laptop does all geometry and the Jetson stays light.

**What a design contains** [Call], from stage 1 on:
- **Two kinds of project.** A *subsystem* (claw, intake) and a *robot*, which places subsystems and imported STEP files together. Whole-robot rules (size, motor and servo counts) are only judged on a robot. A subsystem just shows its own size and counts.
- **Sizes:** the named numbers that become sliders.
- **Connections:** how parts are joined: bolted through a hole pattern, moving joint (turning or sliding), or pressed/glued.
- **Poses:** at least "start" and "extended", so folding parts can be checked both ways.

## 6. The laptop app

**Screen**

```
+----------------------------------------------------------------+
| Claw v12   [Undo] [Redo]     [Import] [Export]     Jetson: on  |
+-----------+--------------------------------------+-------------+
| PARTS     |                                      | ASSISTANT   |
| > Claw    |                                      | [#1 GPT-6.2 |
|   plate L |            3D view                   |  Sol     v] |
|   plate R |   click a hole, face or part         |             |
|   servo   |                                      | You: make   |
|           |                                      | the hole    |
| SIZES     |                                      | 5 mm wider  |
| width  80 |                                      |             |
| hole  4.0 |                                      | Done. 4>9mm |
| [--o----] |                                      | [Keep][Undo]|
+-----------+--------------------------------------+-------------+
| Size: 80 x 60 x 45  |  2 screws not attached  |  [Show code]   |
+----------------------------------------------------------------+
```

**Ways to change a design** [Call]
- **Chat** with the assistant.
- **Click and ask:** click a hole, face or part, then type "make this 5 mm". The selection goes with the message.
- **Sliders:** named sizes at the top of the design show as sliders and number boxes. No AI needed.
- **Code panel:** the build123d code, hidden by default.
- **Place parts:** pick a vendor part and snap its holes onto a hole pattern (stage 3).

**Files**

| | Formats |
|---|---|
| Import | STEP, IGES, BREP, STL, OBJ, 3MF, glTF binary, also in a zip (see [any CAD file](docs/superpowers/specs/2026-12-27-any-cad-file-design.md)); build123d `.py` (`.py` runs in the same locked-down process as AI code) |
| Export | STEP (Onshape and others), STL and 3MF (3D printing), DXF (flat plates for the CNC router), PNG picture |

- DXF is included because the team cuts 1/8 in aluminium plate on a router. [Notes]
- **Imported STEP** has no sliders, because the file holds shapes, not sizes. You can view, measure and place it, and ask for simple changes: add material, cut, drill, or resize a plain round hole. Bigger changes mean redrawing the part. [Call]
- **Imported STL and 3MF** are for viewing, measuring, placing and simple cuts only. The app says all this on import.
- Imported STEP units are checked, because some vendor files are in inches. [Notes]

**Without the Jetson:** open projects stay on the laptop. Viewing, sliders, code and export all work. Only the assistant, new part downloads and other laptops' projects are unavailable. Saves made meanwhile stay on the laptop until Vlad presses Send, see the [saving and sharing design](docs/superpowers/specs/2026-12-17-saving-and-sharing-design.md). [Vlad]

**Built with** [Call]: Tauri, React and three.js for the window and 3D view, plus a Python worker running build123d. Windows comes first: every stage ends with a Windows build tested on a real Windows PC. Most coding happens on a Mac, but a Mac release is not promised. Installers are published on the project's private GitHub repo, one Release per version tag (`v0.1.0`, `v0.2.0` and so on). [Vlad]

**Running AI-written code safely:** build123d designs are real Python. The worker runs them in a separate locked-down process with no internet, access only to that project's temp folder, and memory and time limits. A crash or timeout shows an error and keeps the last good model.

## 7. The Jetson server

- **API server** [Call]: Python (FastAPI), WebSocket for live progress, SQLite plus a project folder on disk, started automatically at boot.
- **Network:** listens only on the Tailscale private network Vlad already uses. Never on the public internet.
- **Pairing:** each laptop joins once with a code from a mentor's invite, or from `invite` on the Jetson. The laptop makes its own key and sends only its SHA-256; each key can be removed.
- **AI logins:** Vlad logs in to both CLIs on the Jetson in person. The app never sees or stores those passwords or tokens.
- **Jobs:** two AI jobs at a time, the rest wait in a visible queue. [Call] Measure memory in stage 1 and adjust. Every job has a Stop button.
- **Laptop drops mid-job:** the AI keeps thinking until it needs the laptop, then waits up to 30 minutes. After that the job stops, and the unfinished change is saved as a draft. The last good version is untouched.
- **Projects:** every kept change is a numbered version that can be restored. Sharing, getting the latest, history, branches and the combined robot STEP are in the [saving and sharing design](docs/superpowers/specs/2026-12-17-saving-and-sharing-design.md) (2026-12-17). It replaces the earlier "one laptop edits at a time" rule: both versions are kept and the user picks. [Vlad]
- **Backup:** a nightly copy of all projects to one paired computer Vlad chooses, from the first install on. [Call]

**Driving the CLIs** (options confirmed on the versions on Vlad's Mac: Claude Code 2.1.346, Codex 0.164.0)
- Claude Code: `claude -p` with `--output-format stream-json`, `--model`, `--effort`, `--resume`, `--restricted`, `--tools ""`, `--strict-mcp-config` and our own `--mcp-config`.
- Codex: `codex exec --json` with `--ignore-user-config`, `--sandbox read-only`, `-m`, our tool server set through `-c`, and `codex exec resume`.
- Codex's own command tools are the features `shell_tool` and `unified_exec`, both on by default. Turn them off with `--disable`, along with its browser, computer-use, apps and plugin features, and run Codex as its own Linux user in an empty folder. Tested on Vlad's Mac on 2026-12-16 with Codex 0.164.0: with these off it could not run commands or read files. With apps left on it could see Vlad's ChatGPT account apps, so that switch matters. Stage 1 must repeat the test on the Jetson.
- Use Codex 0.177.1 or newer, since GPT-6.3 Astra needs it, and recheck these options on that version. 0.178.0 has a build for the Jetson's chip (`codex-aarch64-unknown-linux-musl`). Claude Code lists ARM64 Linux as supported, with 4 GB RAM or more.
- Running both on the real Jetson is the first task in stage 1.

**CAD tools the AI gets:** read the design, change the design, run it, take pictures, measure, find a vendor part, read a part's real hole positions and size, run the checks. Nothing else. These are our own tools, because they run on the laptop. Tool calls of one job go to the laptop one at a time. Borrow ideas and code from `build123d-mcp` (Apache-2.0), but don't depend on it: its current version (0.3.92) doesn't accept build123d 0.14.

## 8. Model picker and rank

Vlad picks a **model** and a **speed**. The speed is how hard the model is set to think: Quick (medium), Normal (high, the default) or Best (max). [Call] Each row shows rank, model, score, and the score's source and date. A model with no score shows "unranked", not a guess.

**Only the newest models are listed.** [Vlad] That means the newest version of each line; older versions are hidden. On 2026-12-27 that is:
- Claude: Fable 5.2, Opus 5.6, Sonnet 5.6, Haiku 5.5 (Opus 5.6 and Sonnet 5.6 need Claude Code 2.1.354 or newer)
- GPT (from the list Vlad's own Codex login shows): 6.3 Astra, 6.2 Sol, 6.1 Terra, 6 Luna

The Jetson checks for new versions daily (`ftccad-models.timer`, built 2026-12-28; how it works is in [deploy/jetson/README.md](deploy/jetson/README.md), "New AI models"). A new version replaces the old one in the list only after it has passed the server's own checks, and never under a running job: the job finishes on the model it started with, and the change waits for the next night. The one-line notice is in the Jetson's log and in `sudo ftccad-server update-models --check`; the app has no place for a notice from the server yet, so there it only shows as "New, not scored yet". Newer Claude models come with a newer Claude Code, which the Jetson installs itself; a newer Codex is still installed by hand.

**The rank changes with the speed**, so the list re-sorts when the speed changes. Scores are from BenchCAD's Claude Code / Codex board, read 2026-12-27:

| # | Normal (high) | Score | # | Best (max) | Score |
|---|---|---|---|---|---|
| 1 | Claude Opus 5.6 | about 0.790 | 1 | Claude Opus 5.6 | 0.914 |
| 2 | Claude Sonnet 5.6 | about 0.708 | 2 | Claude Fable 5.2 | 0.835 |
| 3 | GPT-6.2 Sol | 0.640 | 3 | Claude Sonnet 5.6 | 0.820 |
| 4 | Claude Fable 5.2 | about 0.609 | 4 | GPT-6.2 Sol | 0.731 |
| 5 | Claude Haiku 5.5 | 0.112 | 5 | Claude Haiku 5.5 | 0.229 |
| New | GPT-6.3 Astra | no score yet | New | GPT-6.3 Astra | no score yet |

- **Newest often means unscored.** GPT-6.3 Astra came out 2026-12-11 and has no score on this board. The version before it, 6.2 Astra, scored 0.746 (high) and 0.825 (max), so 6.3 may well belong near the top. The app shows it first in the list as "New, not scored yet" with that note, and never invents a number. GPT-6.1 Terra and GPT-6 Luna also have no score and sit at the bottom.
- **How far to trust it:** this is the best public match, since it tests models inside the same two CLIs. It is not a neutral referee: the board credits each score to the company that makes the model, and it isn't an FTC test. Treat close scores as a tie. The picker says this in one line.
- **Best is slow.** On the board's older, harder test, "max" took about 1 to 8 hours per task and "high" about 3 to 30 minutes. The app warns before a Best job.
- **Keeping it current:** the Jetson re-reads the board weekly. If it can't, it keeps the old list and shows its date. A new version never takes over the old one's score. The list is a plain file Vlad can edit (`/etc/ftccad/models.json` on the Jetson).
- **Not used for the rank:** CADGenBench. Its feed is live, but entries mix models with many different toolkits under free-form names, so it can't be turned into a model list reliably.
- **Only models that work:** the server tests each model on Vlad's logins and greys out ones that fail.
- **No silent swaps:** if a model is out of limit or fails, the app stops and asks. This is Vlad's standing rule. [Notes] This also holds at FTC CAD's share, and for helpers' models.
- **"My FTC test"** (stage 3): 10 fixed FTC parts run through this app to rank models on Vlad's own kind of work. It is also how a brand-new model gets a number: the app offers "Test it now" when one appears. It uses plan limits, so it runs only when Vlad presses the button. These scores show as a separate "My rank", never mixed with the public one.

## 9. FTC parts and checks

**Vendor parts**
- **Search covers the whole goBILDA and REV catalogues**, about 2,500 parts, found by name, size or part number, with the team's own parts first. [Vlad, 2026-12-27: "the whole FTC parts library"] It replaces the rule of 2026-12-17 that search covers only parts already in the library. The Jetson reads each vendor's list of products (its sitemap, which its robots.txt allows) once a week, never the site search, which it bars. REV's list holds only part numbers, so its product pages are read for names, one a minute at night, at most 150 a night. See the [part library design](docs/superpowers/specs/2026-12-27-parts-library-design.md).
- **Bringing a part in:** pick it from the search, or paste a goBILDA or REV part number or product link. Only then the Jetson downloads that part's official STEP, once, checks it, records its fingerprint, source and date, and shares it with all laptops. STEP files are never downloaded in bulk. Other brands by importing the file: AndyMark forbids passing files on, so those are imported by hand.
- **Vendor files may go to teammates' laptops, never public,** with their source listed. [Vlad, 2026-12-17] No written CAD licence was found for either vendor.
- **Vendor parts must be loaded from real files.** The AI's tools give it real hole positions and sizes, and it is told to say so when a part is missing. Anything named like a vendor part but not loaded from a file is flagged in red. The app can't stop the AI typing a wrong number in its own printed parts, which is why the checks exist. An earlier robot failed because about 100 part sizes were estimates. [Notes]

**Checks** (shown in the bottom bar, each clickable to see the spot)

| Check | Rule |
|---|---|
| Starting size (robot) | start pose fits 18 x 18 x 18 in |
| Expanded size (robot) | extended pose fits 18 x 24 x 29 in, 29 vertical |
| Motors and servos (robot) | at most 8 and 8, counted from vendor parts; for an imported robot, Vlad types in how many it has |
| Attached | every part has a connection, and the geometry proves it: holes line up and faces touch |
| Overlap | parts don't cut into each other, through the whole motion of each joint, not only at sample angles |
| Printable | fits a 256 mm printer, walls at least 2 mm |

An imported robot STEP counts as one solid block for "Attached", because the file doesn't say what is fastened to what. The app shows "not checked inside" for it.

Season rules live in one file so next season is a small edit. Checks always show the margin ("fits, 3 mm spare"), because thin margins hurt the last robot. [Notes] Checks prove the CAD fits together. They don't prove it picks up a ball, and the app should say so.

## 10. Build order

Each stage ends with something Vlad can use.

1. **Thin slice.** Type a request, the AI builds a simple plate, it appears in 3D, export STEP. One Windows PC with a basic installer, the Jetson, both CLIs. Proves the risky parts: CLIs on the Jetson, tool calls relayed to the laptop, AI code locked down on Windows.
2. **Real editor.** Full screen layout, import and export, sliders, click and ask, before/after, versions and undo, offline use, the ranked picker. Also the Overlap and Attached checks after every change, and the Second look; see the [design process](docs/superpowers/specs/2026-12-17-design-process-design.md). [Vlad, 2026-12-17]
3. **FTC parts and robots.** Part library, hole snapping, joints and poses, robot projects that combine subsystems, all checks, "My FTC test".
4. **Several laptops and polish.** Pairing screen (it came earlier, as the join dialog and the Team screen), weekly rank refresh, polished installer with updates.

Project types, connections, poses, versions and laptop IDs are in the data format from stage 1, so later stages aren't rewrites.

## 11. Done means

- **Stage 1:** "Make a 60 x 40 x 6 mm plate with two 5 mm holes 40 mm apart" gives a STEP file with those measured sizes, once with Claude and once with Codex. On Windows, test code that tries to open the internet or read outside its folder is blocked. Codex and Claude can't run commands on the Jetson.
- **Stage 2:** Vlad's current robot file (184 MB STEP) opens and can be turned smoothly on a target laptop. First open shows progress; later opens take under 10 seconds. [Call, not measured] With the Jetson off, sliders and export still work.
- **Stage 3:** a claw using a real goBILDA servo and channel passes all checks. A copy with one part floating 4 mm away fails "Attached". Two subsystems placed on Vlad's imported robot give one robot project with a size result in both poses.
- **Stage 4:** two laptops run jobs on different projects at once and both finish. Unplugging one mid-job loses nothing already kept.

Automated tests cover exports (re-open the file and measure it), each check with one good and one deliberately broken model, versions and sync, and a fake CLI so tests don't use plan limits.

## 12. Left to the builder

Exact folder layout, API names, database tables, how Windows locks down the worker, how large models are simplified for drawing, icons and colours (with mockups shown to Vlad before stage 2), and how much code to borrow from `build123d-mcp`.

**Not touched:** the existing 2027 robot project and its agents on `vlad-desktop`. This app is separate and only copies part files from there.

## Sources

- BenchCAD board: https://benchcad.com/leaderboard
- Anthropic rules: https://code.claude.com/docs/en/legal-and-compliance
- OpenAI terms and Codex: https://openai.com/policies/row-terms-of-use/ and https://learn.chatgpt.com/docs/auth
- Claude Code requirements: https://code.claude.com/docs/en/setup
- build123d packages: https://pypi.org/project/build123d/ and https://pypi.org/project/cadquery-ocp-novtk/
- build123d-mcp: https://github.com/pzfreo/build123d-mcp
- FTC size limits: https://ftc-resources.firstinspires.org/ftc/volunteer/robot-inspector and the 2026-27 manual, via Vlad's notes
- Vlad's notes: Obsidian, `AgentMemory/projects/biobuzz-robot-2027` (README, research A and D) and `AgentMemory/projects/cadclaw`
