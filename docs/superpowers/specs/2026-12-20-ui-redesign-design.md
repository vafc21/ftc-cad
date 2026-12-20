# A new look for the FTC CAD app

Date: 2026-12-20. Asked for by Vlad, who will judge only the finished product.

## Why

Vlad's verdict on the app today: it looks plain and unfinished. It should look like a finished developer tool:
dense, calm, dark-first, with clear panels and structure. Vlad's references:

- **VS Code** and **Cursor:** a thin title bar, an icon rail, side panels, tabs, a status bar along the bottom,
  a command feel, monospace where it helps.
- **Pedro Pathing's visualizer** (visualizer.pedropathing.com, an FTC tool): near-black, rounded panels with small
  gaps between them, a floating tool strip on the canvas, a labelled settings panel on the right, segmented
  controls, one strong accent colour, a timeline along the bottom.
- **Onshape:** a CAD workspace: a feature or part list on the left, a big 3D view, a view cube, tabs along the
  bottom, a toolbar of icon buttons along the top.

## Who does what

- **The designer: GPT-6.3 Astra** (through Codex on Vlad's Mac, on Vlad's ChatGPT plan). Astra starts fresh: it designs
  and builds the new look of every screen. It isn't asked to keep today's layout or colours.
- **The design reviewer: GPT-6.2 Sol** (same way). After each round it looks at screenshots of every screen
  and the changed code, and says whether the look is good, what isn't, and how bad each problem is.
  Up to three rounds of Astra fixing and Sol reviewing; then it goes on with what's left written down.
- **Claude (Opus 5.5):** sets up the branch and the screenshots, connects anything new to the app's logic, keeps the
  tests passing, has the result checked for broken behaviour, and hands it to Vlad.
- **Vlad:** scores the whole product at the end.

## Approaches considered

- **Straight into the app (chosen):** Astra rebuilds the screens inside the real app, on a branch of its own.
  Vlad sees only the finished result, which is what Vlad asked for.
- Three directions of the main screen first, Vlad picks: dropped, because Vlad doesn't want to judge in between.
- Mock-ups of everything outside the app, then copied in: dropped, because it's slower and copying drifts.

## What Astra may change

- `app/src/App.tsx`, `app/src/App.css` and everything in `app/src/components/`: layout, structure, styling,
  icons, spacing, type, colours, motion. New files for new parts of the screen are fine.
- The colours of the 3D view (background, grid, edges, the model's colours) in `app/src/view/`, but not how it
  loads, moves or picks.
- New things on screen (an icon rail, a status bar, tabs, a toolbar, a command list) only when they show
  something the app already knows or do something it can already do. Anything that would need new logic goes in
  a list (`REDESIGN-NEEDS.md` in the branch) for Claude, and is not faked.

## What Astra must not change

- The logic: `app/src/lib/`, `app/src/state/`, `app/src-tauri/`, `server/`, `engine/`, `protocol/`, the tests'
  helpers `app/src/testing.ts` and `app/src/testingServer.ts`.
- **The words.** Every sentence, label, reason and button name the user sees or a screen reader reads stays the
  same, because the specs fixed them and the tests find buttons by these names. Words may move to another place on
  screen. A word may be dropped only where an icon replaces it and the word stays as the button's accessible name
  (with a tooltip).
- No new packages. Icons are inline SVG in the app's own code. Fonts are the system's (Segoe UI Variable and
  Cascadia Mono on Windows, with fallbacks); nothing is downloaded, because the app works offline.

## Fixed rules for every screen

- It is a Windows desktop app. A 1366 x 768 laptop at 150 % gives about 911 x 480 pixels: everything must fit
  there, and what is long scrolls. It also must look right at 1366 x 768 and larger.
- Dark and light, from the system setting. Dark is the one people will see most, but light must look finished
  too.
- Text contrast at least 4.5:1, and 3:1 for icons and control edges, in both themes.
- Colour is never the only sign of a state: there is always a word or an icon with a name.
- Everything works with the keyboard alone, and the focus is always visible.
- A greyed-out control stays focusable and says why (`aria-disabled` plus `aria-describedby`), as today.
- Dialogs keep the focus inside them, and Escape closes them as today.

## Decided during the work

- **Send names the real reason.** When Send is greyed out, its description is the reason that blocks it
  ("Keep or undo the change first.", "Pick a model.", the connection's or the position's sentence), even while the
  message box is empty. Before, an empty box made it say only "Describe a part or a change". The visible hint under
  the box still appears only once there is a message. Asked for by the design review (GPT-6.2 Sol); Claude's call.
- **The dialog backdrop blur stays.** It made the software-drawn test browser slow, so the Chrome tests now put the
  page together on the processor (`--disable-gpu-compositing`). If dialogs feel slow on a weak Windows laptop, the
  blur is the first thing to drop.
- **Not built:** a view cube, picking a part in 3D, and a version timeline (Astra's `REDESIGN-NEEDS.md`). They are
  new features, not part of the look; the timeline belongs to the planned version tree.

## How the work is checked

- **Screenshots:** the clickable demo (`.superpowers/sdd/2026-12-16-ftc-cad-stage-1/ux-demo/`) runs the real screens
  with fake data. A script captures every state in its README at 1366 x 768 and 911 x 480 (@1.5), dark and
  light. These go to Sol each round, and to Astra so it can see its own work.
- **Behaviour:** the app's tests (`npm run check`, `npm test` and the Chrome tests) must pass at the end. Tests
  that look for a class name or a layout detail may be changed; tests that check what the user can do and read
  may not be weakened.
- **Code review:** a fresh reviewer reads the whole change for broken behaviour, lost accessibility, and anything
  that touched the logic.
- **Vlad** gets the demo with the new look to click through, and scores it.

## Left to the builder

Everything about the look: the layout, the panels, the colours, the type, the icons, the motion. Astra decides it,
and Sol judges it.
