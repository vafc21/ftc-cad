# FTC CAD: how the assistant designs bigger things

Date: 2026-12-17. Status: approved by Vlad on 2026-12-17, all four decisions in section 7 as recommended. Nothing is built yet; it comes after the stage 1 UI and gets its own plan. It adds to [the main design](../../../ftc-cad-design.md) and the [saving and sharing design](2026-12-17-saving-and-sharing-design.md), and wins where they differ.

Adapted from a report about another project of Vlad's (Best Bots V3), as background and not copied. Its measurements were made on 2026-12-17 in throwaway tests. A "run" is one start of Claude Code or Codex, like one chat message today. Helpers are not counted as runs. Check times: Mac times doubled; Windows not tried yet.

**In short**
- The server walks through the steps; inside one step the AI may start helpers. A helper is never a step and never the Second look.
- Whatever a program can measure is an engine check on the laptop: no runs, a few seconds.
- Two AI roles: the **Designer** (plans, builds, fixes) and the **Second look** (new chat, read-only).

**Why.** Every defect credited to V3's subsystem reviewers was parts cutting into each other (0.55 mm, 0.10 mm, 6.641 mm³). The engine found every planted fault of this kind, and its after-change checks take about 4 s at 300 parts. Reviewers also miss things: the intake had the flower's fault, and its review didn't report it.

## 1. Take, change, leave

| V3 idea | Verdict | Form here | Stage |
|---|---|---|---|
| Research, compare options | Change | A planning run: questions, 2 or 3 options. Facts from Vlad, the part library, the rules file | 2 |
| Frozen decisions | Take | An "agreed list" only Vlad edits, given to every run; it survives a model change, the chat doesn't | 2 |
| Interface contracts, fingerprints | Take; have it | Section 4. The robot list already pins versions by SHA-256 | 3 |
| Shared coordinate frame | Change | Same axes; each subsystem keeps its own origin, the robot list places it | 2 |
| Measured vendor parts | Take | Paste a goBILDA or REV number; measured on the laptop, stored as binary B-rep (1.5 s to open, not 169 s) | 3 |
| SOURCED / MODEL / ESTIMATE | Change | Sizes say "from you", "from part X" or "guess"; unlabelled means guess | 2 |
| Checks with witnesses | Take | Both parts, spot, depth, a tested move hint, a close-up: 0.3 to 0.5 s | 2 |
| Reviewers that measure again | Change | The engine measures. One AI run looks for what numbers can't show | 2 |
| Reference photos | Later | Vlad attaches his own; the report names no defect they found | 3 |
| Fix rounds | Change | One, then ask; in V3 one always sufficed | 2 |
| Patch-back rule | Have it | A robot is a list, so fixes happen in the subsystem | 3 |
| Rollup | Leave | The app writes History and the parts list | - |

## 2. Roles and runs

Mars's geometry, motion, rules and fabrication reviewers become engine checks; Vlad owns the interfaces. The Second look judges meaning and buildability from the request, agreed list, design, checks and pictures, without the Designer's explanation; each finding names a part and a measurement or picture. A job holds one of the Jetson's two places, none while waiting for Vlad.

**(a) Small change: 1 run, +1 with the [Second look] button**
```
You ask -> Designer changes, runs, sees checks (1) -> YOU: Keep / Undo
```

**(b) New subsystem: 3 runs, 4 with a fix**
```
Designer plans: questions, options (1) -> YOU pick; agreed list saved
-> Designer builds, repairs until checks pass (1) -> in 3D, YOU may keep it now
-> Second look (1) -> problems? Designer fixes (1) -> YOU: Keep / Undo
```

**(c) Robot of 4 new subsystems: 14 to 18 runs, over days**
```
Robot plan: space, mounting, motors per subsystem (1) -> YOU accept
-> each subsystem as (b), then YOU share it (3 to 4 each)
-> YOU place exact versions -> checks between subsystems (0)
-> Second look at the robot (1) -> problems go to their subsystem as (a)
```

**Cost.** V3 took 16 runs for four subsystems at very high effort; (c) is no fewer, but Vlad starts each part and can stop anywhere. **Cheapest:** 2 per subsystem (plan, build), 6 per robot (plan, 4 builds, one look). It keeps every check, which covers the defects V3's reviewers caught, and loses only "is this what was meant, can it be built?". A Normal run took 3 to 30 minutes on the public board; its share of the weekly limit will show on the usage display.

**Model rule.** Vlad picks model and speed once per job and sees its run limit. "Second look by" starts on the same model; only Vlad changes it. At a usage limit the job stops after its last step and asks. The same holds at FTC CAD's share.

## 3. What Vlad sees

```
New intake                                   [Stop]
 v Plan           You picked B: 2 rollers, 1 motor
 v Build          14 parts                   [Show]
 ! Checks         Screw 3 cuts 0.10 mm into the plate [Show]
 > Second look    Opus 5.5, Normal, 4 min
 Runs: 3 of at most 4        [Keep what's there now]
```

- 3D shows the newest good build, "not kept yet"; [Show] turns to the spot, both parts see-through.
- At the end: what changed, what is open, what nobody checked ("grip on the ball"), Keep and Undo. Never "approved".

## 4. The interface contract

An optional new part of the design file; old designs stay valid. Made-up numbers:

```python
def interface(s):      # mm. Origin: middle of the mounting face. +X front, +Y left, +Z up
    return {
        "mounts": [{"name": "chassis", "part": "base", "hole": 4.0,
                    "at": [(-s["pitch"]/2, 0, 0), (s["pitch"]/2, 0, 0)]}],
        "openings": [{"name": "in", "at": (140, 0, 65), "toward": (-1, 0, 0), "size": (300, 130)}],
        "drives": [{"part": "fold_servo", "kind": "servo", "moves": "fold"}],
        "space": {"start": ((-60, -160, 0), (60, 160, 250)),
                  "extended": ((-60, -160, 0), (200, 160, 250))},
    }
```

- **The AI states, the engine checks:** the 4 mm holes exist, parts stay inside `space` through the motion, the servo is real. The engine makes the parts list.
- **CONNECTIONS** join parts inside a subsystem; a mount is one with an open end, closed in the robot ("intake.chassis to chassis.front") and checked by Attached. **POSES** set moving connections (`"extended": {"fold": 90}`).
- **Compare** adds "same mounting" or "hole 2 moved 4 mm". It is a function because sliders change sizes; CONNECTIONS' fixed positions need the same fix.

## 5. Checks, and what to build first

**After every change** (about 4 s at 300 parts, under 1 GB): mesh overlap (above 0.01 mm³ and 0.02 mm thick), not floating (gap up to 0.1 mm), each bolt's proof, size, a sweep through each joint. 1,000 parts take about 19 s, so cache per shape.

**On a button:** the exact OpenCascade check (each pair in its own process with a time limit), the STEP read-back, a robot import (about 80 s once for a real robot of about 800 parts).

1. **Better eyes** (stage 2): part positions (today only sizes) and close-ups. Tell the AI to reuse shapes: 1,000 parts make 8.2 MB of STEP, not 108 MB.
2. **Right part names in STEP** (stage 2, before Share): with reused shapes, 293 parts read back with 16 names.
3. **Fixed form for CONNECTIONS and POSES** (stage 2), with "threaded" and "press fit" and the overlap each allows.
4. **Overlap and not-floating after every change, with witnesses** (stage 2, moved from 3).
5. **Plan step, agreed list, size labels** (stage 2).
6. **Second look button** (end of stage 2): read-only tools, own chat (today it would overwrite the Designer's). Then (b) as one job.
7. **Vendor parts by number, bolt proof, motion sweep, exact-check button, interface** (stage 3). The library must mark threaded holes.
8. **Robot plan, joined mounts, robot checks** (stage 3).

## 6. What changes, and what to doubt

**Our design should change**
- "Overlap in every pose" becomes "through the whole motion": 30 sampled angles missed a rod; the sweep found it in 0.24 s.
- "Attached" means a named connection plus its proof (bolt proof for bolts); touching alone passes a loose block or an unscrewed motor.
- A version also stores the agreed list; the robot list stores joined mounts.
- goBILDA doesn't "block automated search": robots.txt bars site search only and allows product pages and STEP files, 10 s apart. Paste-a-number stays; a full index (2,422 pages, about 7 hours) stays out. (Changed 2026-12-27: search covers both catalogues, from the sitemaps and without reading goBILDA's pages; see the [part library design](2026-12-27-parts-library-design.md).) AndyMark: import by hand, as now; it bars AI crawlers and allows only personal non-commercial downloads.
- **Vendor files and other people:** any paired laptop now gets every project, part file and combined STEP, but our design says "own use, never republish". REV allows non-commercial use (CC BY-NC-SA); AndyMark forbids passing files on; goBILDA has no terms. Decision 3.
- python-fcl (BSD) and manifold3d (Apache-2.0) have Windows wheels; pin numpy.

**Our design stays:** geometry on the laptop, not the Jetson; no whole robot in one prompt.

**Report claims to doubt**
- Exact Booleans as the last word: on real vendor parts they silently missed 5 real overlaps, and one threaded pair took 15 s. V3's "maximum overlap 0" proves less than it sounds.
- V3's "attached within 0.140 mm" only proves "not floating".
- goBILDA SKU check: confirmed, but pages also hold related products' SKUs.
- V3 ran on GPT-6.3 Astra. Opus 5.5 scores 0.297 at Normal, 0.653 at Best: speed may matter more than extra roles.
- V3 passed with 13 open items; we show lists, not PASS. A real robot of about 800 parts had 161 flagged pairs (28 round fits, 133 unexamined), so imports show "to look at".
- V3's 512 MB file exceeds our 500 MB upload limit; reused shapes keep ours far smaller.

## 7. Decided by Vlad on 2026-12-17

1. **Second look:** on for new subsystems, a button for small changes, same model unless you pick another? **Decided: yes.** [Vlad]
2. **Overlap and not-floating after every change from stage 2, not 3?** About 4 s at 300 parts fits; stage 2 grows, so steps 5 and 6 may slip to stage 3. **Decided: yes, after one timing on a real Windows laptop.** [Vlad]
3. **May a teammate's laptop get vendor part files, and STEPs containing them?** **Decided: yes inside the team, never public, each STEP listing where its parts came from; hand-imported files such as AndyMark's only with your OK. Not legal advice.** [Vlad]
4. **A 4-run test first?** After step 4, build one small subsystem with Opus at Normal and at Best, each with a Second look by hand: it shows the cost and whether a Second look finds what checks miss. **Decided: yes, before step 6.** [Vlad]
