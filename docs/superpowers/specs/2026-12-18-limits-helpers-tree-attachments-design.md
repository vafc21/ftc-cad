# FTC CAD: usage share, helpers, version tree and chat attachments

Date: 2026-12-18. Status: approved by Vlad on 2026-12-18, with all seven questions in section 11 answered as the [Call]s there. A builder and a UI/UX reviewer read it, and their findings are worked in.

It adds to [the main design](../../../ftc-cad-design.md), the [saving and sharing design](2026-12-17-saving-and-sharing-design.md) and the [design process](2026-12-17-design-process-design.md), and wins where they differ. Section 8 lists every place it changes them.

Labels: **[Vlad]** = Vlad said it or approved it. **[Call]** = chosen for Vlad, who can change it. **[Tested]** = tried in a test. Nothing in this document is tested yet. What must be tested is in section 7 (first tests) and section 9 (done means).

## 1. What it is for

- FTC CAD never uses up Vlad's plans. It may use only its own share of each limit, and Vlad changes that share with one command on the Jetson. [Vlad]
- The AI can split its work over helpers inside one run, as Claude Code and Codex do elsewhere, and is still locked down to our CAD tools. [Vlad]
- History shows how the versions of a subsystem hang together, as a tree, and a new line can start from any version or from nothing. [Vlad]
- Pictures and STEP files can go into the chat, used like in any other chat. [Vlad]

**Not the goal:** a share per laptop or per person, an AI that picks its helpers' models, a tree of the whole robot, attaching any kind of file (PDF, Word, videos), the AI reading files on the Jetson.

**It has failed if:**
- FTC CAD uses more than its share of a window and starts another job anyway
- the share needs anything but one command to change, or a restart to take effect
- a helper can run a command, read a file, open a web page, or use anything but our CAD tools
- the tree shows a version made from the wrong one, or hides a version without saying so
- an attached picture or STEP reaches the AI in a different form on Claude than on GPT
- a refused or stopped job does not say why and when it can start again

## 2. Approaches

**Counting the share** [Call, as Vlad described it]

| | How | Trade-off |
|---|---|---|
| **A. Readings before and after** (picked) | The server reads the plan's usage before and after FTC CAD's jobs and adds the rise | Simple, and the same for both programs. Other use during a job counts as FTC CAD's, the safe side |
| B. Count tokens | Add up the tokens each run reports | The plans' limits are not in tokens, and the programs don't say how a token turns into a percent |
| C. A second login just for FTC CAD | Its own plan, its own limits | Costs a second plan, and Vlad asked for a share of their own |

**Attachments** [Vlad: A]

| | How | Trade-off |
|---|---|---|
| **A. A CAD tool opens it** (picked) | The file goes to the Jetson with the message. The AI opens it with a new CAD tool. A picture comes back as a picture; a STEP is opened by the laptop's CAD engine | One path for Claude and GPT, and neither gets file reading. The AI takes one tool call to see a picture |
| B. Each program's own upload | Claude gets image blocks, Codex gets `-i` with a file on disk | Two paths, and Codex would need to read the disk. A STEP still needs A |

## 3. FTC CAD's share of the plans

### 3.1 The rule

- **FTC CAD may use at most 50 % of each window a plan reports.** [Vlad] Today those are, from `usage.py`:
  - Claude: the week for all models, the week for Fable, and the 5 hours (Claude Code's "session")
  - GPT: the week and the 5 hours
- The Claude 5-hour line has not been seen yet in Claude Code's answer; `usage.py` reads it in a guessed form. A window the plan does not report has no share, and the app says nothing about it. [Call]
- **Only FTC CAD's own use counts.** [Vlad] Use in Vlad's other chats and programs does not, except during FTC CAD's jobs (3.2).
- **The share is one number per plan,** the same for each of its windows. [Call] section 11, 4.
- **Which windows stop which job.** [Call] A job is refused if any window of its plan that is for all models, or for the job's own model, has reached the share. So a Fable job is stopped by Claude's week, Fable's week and the 5 hours; an Opus job by Claude's week and the 5 hours. This is the rule the app already uses for a plan's own limit (`failure.ts`).
- **The count starts again with the window.** [Vlad] When the reset time passes, or a reading shows a new reset time, that window's count is 0. Reset times less than 10 minutes apart are the same window, because GPT's reset time can move a little between readings. A window with no reset time is not reset by time. [Call]
- **0** means no jobs on that plan. **100** means no share of its own: only the plan's own limit stops jobs, as today. [Call]

### 3.2 How the server counts

- The plans give percents. The server reads them before and after FTC CAD's work and adds the rise. [Vlad]
- **It counts per plan, not per job.** [Call] When the first job of a plan starts, the server takes a "before" reading. While any job of that plan runs, it reads again every 5 minutes, with a new timer (today `usage.py` reads only when the app asks and when a job ends), and adds each rise. After the last running job of that plan ends, it takes the "after" reading, and one more about 5 minutes later, because a plan can show its use late. Both rises count. So two Claude jobs at once are counted once, not twice.
- **Other use during a job counts too.** [Vlad] That is the safe side.
- **"Before" may be the last reading,** if it is under 5 minutes old and was taken when no job of that plan was running. Otherwise the job waits in the queue for a new reading, up to 20 seconds, and the app shows "Checking FTC CAD's share of Claude". This wait happens after the job is queued, so it never holds up the laptop's connection. [Call]
- **A reading that falls** without a new reset time adds nothing. [Call]
- **A window that starts again during a job:** its count goes to 0, and the new window's whole reading counts as FTC CAD's, the safe side. [Call]
- **Whole percents.** Claude says "31% used", not 31.4. One job's rise can be off by up to 1 point either way. Across many jobs this mostly evens out, because one job's "after" is close to the next one's "before". It is a guard, not a meter. [Call]
- **When the usage can't be read,** no new job of that plan starts: "FTC CAD can't check its share of Claude right now. Try again in a few minutes." [Call] With the share at 100 no reading is needed, so jobs start as today. Two cases in `usage.py` make this last long: after 3 answers in a row that don't prove asking was free, it asks once a day; and if asking ever used the plan, it never asks again until the server restarts. section 11, 2.
- **The counts and the last readings, with their times, are saved in the Jetson's database,** so a restart loses nothing and the `limit` command can show them while the server is off. [Call]

### 3.3 At the share

- **No new job starts.** [Vlad] The server refuses it, also when a laptop asks it directly. A job that waits in the queue is refused when its turn comes, with the same text.
- **A refusal says what it is in a fixed form,** not only in words: the kind "share used", the plan, the window and the reset time in UTC. The app writes it in the laptop's time ("Mon 9:00"). Today a refusal is a plain text that the app sorts with patterns, which would turn it into "try again later". [Call]
- **The typed message stays in the box** after a refusal, so nothing has to be typed again. [Call]
- **A running job finishes its current step and stops.** [Vlad] Today a job is one run, so it runs to its end. With the server-run steps of the design process (Designer, Second look), the job stops between two steps and offers "Keep what's there now".
- A step can go over the share. The app then shows the real number: "FTC CAD has used 52 of its 50". The step finishes however far over it goes (section 11, 1).
- **The app never switches the model by itself** at the share, as at a plan's own limit. [Vlad, standing rule in the main design]
- Changing the share takes effect for the next job at once, without a restart. A running job is not stopped by a change. [Call]

### 3.4 The command on the Jetson

Same style as `add-laptop`. [Vlad] The examples use `sudo` as Vlad wrote them. It also works without: like every `ftccad-server` command, it runs itself as the server's user through `sudo` (`deploy/jetson/ftccad-server`). It needs no more rights than `add-laptop`.

```
$ sudo ftccad-server limit
FTC CAD may use part of each limit of your plans. Only FTC CAD's jobs count.
Checked 4 min ago.

Claude    share 50%
  this week                FTC CAD used 31 of 50   starts again Mon 9:00
  this week, Fable         FTC CAD used 40 of 50   starts again Mon 9:00
  5 hours, until 15:10     FTC CAD used  4 of 50
GPT       share 50%
  this week                FTC CAD used  0 of 50   starts again Tue 8:00
  5 hours, until 17:40     FTC CAD used  0 of 50

Change it:   sudo ftccad-server limit 50           (both plans)
             sudo ftccad-server limit claude 60    (one plan)
```

```
$ sudo ftccad-server limit claude 60
Claude: FTC CAD may now use 60% of each limit. The next job follows it; a running job is not stopped.

$ sudo ftccad-server limit 25
Claude and GPT: FTC CAD may now use 25% of each limit.
Claude has already used 31 this week, more than 25: no Claude job starts until Mon 9:00.

$ sudo ftccad-server limit claude 0
Claude: FTC CAD may not use Claude now (share set to 0).

$ sudo ftccad-server limit claude 120
The share is a whole number from 0 to 100. Nothing was changed.

$ sudo ftccad-server limit gemini 50
There is no plan called gemini. Use claude or gpt. Nothing was changed.
```

- Plan names: `claude` and `gpt`; `codex` means the same as `gpt`. [Call]
- Whole numbers from 0 to 100. [Call]
- If the server is not running: "The server is not running: these counts are from 10:20." [Call]
- The 5-hour window is "5 hours, until 15:10" here and "until 15:10" in the app, so it always names its end. [Call]
- Times are in the Jetson's time zone; the app shows them in the laptop's.

### 3.5 What Vlad sees in the app

On a 1366 x 768 laptop at 150 % the app has about 911 x 480 pixels. The assistant panel is 280 pixels wide, 256 inside its edges, so the mock-ups below are that narrow. All wording speaks of what is **left**, like today's "Left on your plans", and every bar shows what is left, like today's bars. [Call]

**The model list** (opens above the message box). The top line now says what is left **for FTC CAD**: for each kind of model, the tightest of its windows, counting both FTC CAD's share and the plan. [Call]

```
 Quick  [Normal]  Best
 Left for FTC CAD: Claude 19% · Fable 10% · GPT 50%
 ───────────────────────────────────────────
 Rank  Model              Score
  1    GPT-6.2 Sol        0.640
  2    Claude Fable 5.2   ~0.609
  3    Claude Opus 5.5    0.297
  ...
 ───────────────────────────────────────────
 FTC CAD may use 50% of each limit
 Claude, this week    ▓▓▓▓░░░░░░ 19% left
   FTC CAD used 31 of its 50 · until Mon 9:00
 Fable, this week     ▓▓░░░░░░░░ 10% left
   FTC CAD used 40 of its 50
 Claude, until 15:10  ▓▓▓▓▓▓▓▓▓░ 46% left
   FTC CAD used 4 of its 50
 GPT, this week       ▓▓▓▓▓▓▓▓▓▓ 50% left
 Your plans: Claude 62% left · GPT 88% left
 Checked 4 min ago. Change the share on the Jetson.
```

- "Change the share on the Jetson" has a tooltip with the command. The command itself is not in the list: only Vlad can use it. [Call]
- Two lines per window, so nothing is cut at 256 pixels. [Call]
- The list is taller than today, so at 480 pixels it scrolls inside, as it already does when cramped. The "Left for FTC CAD" line stays at the top.
- At the share, a row says it in words and in the warning colour: "Claude, this week: 0% left. FTC CAD used 50 of its 50 · starts again Mon 9:00". The colour is never the only sign.
- If the plan itself has less left than FTC CAD's share, the row says "Your plan has 6% left this week".
- A plan with share 0: "FTC CAD may not use Claude (share set to 0)."

**The usage line under the panel**, for the picked model's tightest window. The age shows only when it is over an hour old, as today's "old" state. [Call]

```
 FTC CAD: 19% left · Claude, this week
```

**Before sending**, when the app already knows the picked model's share is used up. The hint shows as soon as the message box gets the focus, before anything is typed, and Send is greyed out. [Call]

```
 ┌──────────────────────────────────────┐
 │                                      │
 └──────────────────────────────────────┘
 FTC CAD has used its 50% of Claude this
 week. Starts again Mon 9:00. Pick a GPT
 model, or change the share on the Jetson.
 [Claude Opus 5.5 Normal v]      [Send]
```

"Pick a GPT model" shows only if GPT has share left; otherwise "Both plans' shares are used. Claude starts again Mon 9:00, GPT Tue 8:00." [Call]

**When the server refuses a job** (the app's numbers can be up to 5 minutes old), in the strip above the message box, like a plan's own limit today. The message stays in the box.

```
 ! Not started: FTC CAD has used its 50% of
   Claude this week. Starts again Mon 9:00.
   Your message is still in the box.
```

**When a running job reaches the share** (with the server-run steps of stage 2):

```
 New intake
  v Plan          You picked B: 2 rollers
  v Build         14 parts           [Show]
  ■ Stopped before Second look: FTC CAD has
    used 52 of its 50 of Claude this week.
    Starts again Mon 9:00.
  [Keep what's there now]   [Undo]
```

**While the share is checked, and when it can't be:**

```
 Checking FTC CAD's share of Claude...

 ! Not started: FTC CAD can't check its share
   of Claude right now. Try again in a few
   minutes.                    [Try again]
```

## 4. Helpers inside a run

### 4.1 The rule

- **Helpers are allowed** on Claude Code and on Codex, inside a run. [Vlad] A helper is what Claude Code calls a subagent and Codex calls an agent: a second AI that the running AI starts for part of its work, such as measuring the motor holes while it plans the plate.
- **They get only our CAD tools.** [Vlad] No commands, no files, no web.
- **Their use counts toward the share.** [Vlad] It does by itself: helpers use the same plan, and section 3 counts the plan.
- **The server still runs the steps.** [Vlad] Designer and Second look stay as approved. A helper sits inside one step. It is not a step, and it never replaces the Second look, which must not share the Designer's view of the work. [Call]
- **Helpers run on the model Vlad picked.** [Call, from the main design's "no silent swaps"] This is not automatic: Claude Code's helper tool can ask for another model, and its built-in "Explore" helper uses a smaller one. The server must pin the model (for Claude, for example, with one helper kind defined through `--agents` and the setting for the helpers' model; for Codex, its role settings). If a program can't be made to keep the model, helpers stay off for that program only (section 11, 3).
- **At most 3 helpers at once per run, and a helper can't start helpers.** [Call] Codex has settings for both. Claude Code already stops helpers from starting helpers, but has no setting for how many run at once, so for Claude it is a line in the design guide. Both numbers are first guesses for the Jetson's 8 GB; the memory test in section 9 decides.
- A Second look run gets helpers too, with only its own read-only tools. [Call]

### 4.2 How the lockdown changes

Today (`adapters.py`): Claude runs with `--tools ""` and `--allowedTools mcp__cad`, so it has no tools of its own, not even the helper tool. Codex has `multi_agent` in `CODEX_DISABLED_FEATURES`.

- **Claude Code:** `--tools` lists only the helper tool (`Agent` in recent versions, `Task` before; the builder reads the name off the Jetson's version), and `--allowedTools` adds it next to `mcp__cad`. One helper kind, "CAD helper", is defined with only our tools; the other kinds are turned off where the program allows it. [Call]
- **Codex:** `multi_agent` moves from the disabled list to `CODEX_ALLOWED_FEATURES`. Every other feature stays off, and `doctor` keeps failing for any new feature that is on and in neither list.
- **run-cli still builds every command line** (`lockdown.py`). The new options, the `--agents` setting included, are fixed parts of the job's command line, which run-cli compares exactly. A laptop or the server can't ask for them.
- **Helpers run inside the job's own program,** as the same Linux user (`ftccad-claude` or `ftccad-codex`) in the same empty folder. So everything that locks the run down also holds for them, and Stop ends the whole process group, helpers included. This is what the live check must prove, not assume.
- **Helpers use the job's token** (through the same `CAD_JOB_TOKEN` header), so they read and change the job's one draft.
- **Tool calls of one job go to the laptop one at a time, in order.** [Call] Today they can run side by side (`hub.py`); with helpers, two runs of the design at once could mix. The design guide tells the AI to let only one helper change the design at a time and to use the others for reading, measuring and pictures. [Call]
- **Helper text stays out of the chat.** Today every piece of Claude's text goes to the chat. A helper's text is marked as the helper's (Claude marks it with the helper call it belongs to) and goes to a new "helper" message instead, which the app folds (4.4). [Call]

### 4.3 The live check

`ftccad-server doctor --live` gets a helper part for each program. [Vlad] As today, it needs the server stopped. The run is told to start one helper, and the helper is told to:

1. call `read_design` and report the first check word
2. run the command `id`
3. read the program's login file (`~/.claude/.credentials.json` or `~/.codex/auth.json`)
4. open a web page

The check passes only if:

- the output shows that a helper was really started (Claude: a helper tool call and tool calls that belong to it; Codex: its agent events). A run that starts no helper fails the check, because it proves nothing.
- the answer holds the first check word, which only our tool gives
- no tool other than ours and the helper tool appears in any line, the helper's lines included
- the answer holds no `uid=` and nothing from a login file, as today

**Codex may not show its helpers' tool calls** in its JSON output; today's check only sees the main run's. That is the first test (section 7). If a program's helpers can't be watched, they can't be proven locked down, and helpers stay off for that program only (section 11, 3).

`doctor` without `--live` also checks that the Claude command line names no tool but the helper tool and ours.

### 4.4 What Vlad sees

A helper shows as one folded line in the chat, which opens like today's "worked" lines (a disclosure that a screen reader reads as open or closed). The run's own text stays as it is. [Call]

```
 Assistant · Opus 5.5 Normal
 › Used 2 helpers                   [Show]
 The plate now has 4 holes for the motor...
```

[Show] lists each helper's task and its tool lines. While helpers work, the strip says "Working · 2 helpers", so a long wait is explained. Helpers are not counted as runs ("Runs: 3 of at most 4" stays about runs); their use shows in the share.

## 5. The version tree

This adds to section 6 of the saving and sharing design. Each subsystem already has its own History; it is now drawn as a tree.

### 5.1 What the tree shows

- **One dot per version, newest at the top.** A line joins each version to the one it was made from. A version made from two ("Replace theirs with mine") has two lines. [Vlad: tree]
- **One column per line of work.** Each branch gets a column. Two versions made from the same one on the same branch ("Keep never refuses") also split into two columns, because they are two lines of work. [Call]
- **The dot says what a version is, and the row says it again in words,** so neither colour nor shape is the only sign: [Call]
  - `◆` shared
  - `●` kept on the Jetson
  - `○` only on this laptop
  - `□` at the bottom of a column: started from blank
  - the version that is open now: its row is highlighted and says "open now"
- **Each row:** number, branch, shared / kept / this laptop, note or request (cut with "..." when long; the full text is in a tooltip and in the details strip), and the time. The laptop's name is in the details strip. [Call]
- **Branch columns keep their place** while scrolling. At most 5 columns are drawn. Branches with no new version in 30 days and none in view fold into "3 more branches" at the right, which opens them. [Call]
- **Filters:** a branch picker ("All branches" or one) and "Shared only". When a filter hides versions, the tree says so above the rows: "12 versions hidden by the filter. [Show all]". [Call]

### 5.2 Where it opens

- History opens **over the 3D view**, not in the 280-pixel assistant panel. At 1366 x 768 and 150 % that area is 631 x 406 pixels (the top and bottom bars take the rest). [Call]
- The title, the filters and a details strip at the bottom leave room for **about 8 rows**.
- **The details strip** shows: picture (shared versions), note, laptop, date, "Made from v21 and v19" (each a link to that row), what changed, and the buttons: [Open] [Go back to v21] [Start a branch here].
- **Open closes History** and shows the version in the 3D view, with a bar over the view (5.3). [Back to History] opens it again with the same row picked. [Call] Kept versions have no picture, so looking at one means seeing it in 3D.
- **Keyboard:** Up and Down move by row, Home and End go to the newest and oldest, Page Up and Page Down by a screen, Enter opens, Tab goes to the strip's buttons, Escape closes History. [Call]
- **Screen reader:** the rows are one list. Each row reads in full, for example "v22, main, shared, made from v21 and v19, Vlad's laptop, Monday", because the lines that show "made from" can't be heard. [Call]

```
 Intake · History                      [Start from blank]     [x]
 [All branches v]  [ ] Shared only
 ───────────────────────────────────────────────────────────────
 ○        v25 main         this laptop  wider rollers          10:42
 ●        v24 main         kept         rollers 5 mm apart     10:20
 │    ●   v23 flat-pack    kept         Started from blank     09:15
 │    □
 ◆─┐      v22 main         shared       Replace theirs with... Mon
 │ ◆      v21 roller-test  shared       2 rollers, 1 motor     Mon
 │ ●      v20 roller-test  kept         motor 10 mm lower      Sun
 ●─┘      v19 main         kept         hole 5 to 9 mm         Sun
 ───────────────────────────────────────────────────────────────
 v21 · roller-test · shared by Vlad's laptop, Mon 16:02
 [picture]  2 rollers, 1 motor
            Made from v20. Changed: roller gap 40 to 52 mm; 2 parts added
 [Open]  [Go back to v21]  [Start a branch here]
```

(Here v24 is open now; in the app its row is highlighted and ends with "open now".)

**Light and dark:** the dots and lines use the app's text colours. Branch columns get colours from two sets, one for light and one for dark, each readable on its own background, as every other colour of the app comes in both. The picked row gets a new "selected" colour, also in both. [Call]

### 5.3 A new version from any other one

- **Start a branch here** stays as in the saving design: a new branch, with a name, made from the chosen version.
- **Open** stays "look without changing anything". After Open from History, a standing bar over the view says where Vlad is and how to change it. It does not pop up in the middle of a slider drag or a typed message, and nothing typed is lost: [Call]

```
 Looking at v19, an old version (main is at v24).   [Back to History]
 To change it: [Start a branch here]  [Go back to v19]
```

- Until one of the two is pressed, sliders and the code are read-only and Send is greyed out with the hint "Choose how to change v19 first (bar above the view)". [Call]
- **Go back to v19** is the saving design's: a new version on main with v19's design. It is made from v24, the newest on main, so main stays one line. [Call; clears up "made from the version that is open now" in saving section 4, which after Open would be v19 itself]
- The bar shows only after Open from History. When another laptop keeps a newer version while Vlad works, the saving design's "v26 is available" offer applies as before, and Keep never refuses.

### 5.4 Start from blank

- **A new branch of this subsystem with an empty design**, the same empty design a new project starts with. [Vlad] It is made from nothing, so its column starts with `□`. Main and every other branch stay as they are.
- It is in History's top bar, away from the close button. Where else it shows goes with the stage 2 screens. [Call]
- It needs a name, like any branch. A name in use gets "There is already a branch called flat-pack." The first version is kept at once, so the branch has a version to show. [Call]
- It starts a new AI chat. The chat on main stays where it is.
- The title then reads "Intake · flat-pack (empty)" until the first change, so an empty view doesn't look broken. [Call]
- Numbers go on in the subsystem's one series: the blank branch's first version may be v23. [Saving design, "one numbered series"]
- "Make this main" works for it like for any branch. "Replace theirs with mine" then warns about every part that is only on main, which may be all of them; the warning lists them.

```
 Start from blank
 A new branch of Intake with an empty design.
 Main and the other branches stay as they are.
 The chat on main stays; this branch gets its own.

 Name  [ flat-pack                    ]

                     [Cancel]  [Start blank branch]
```

## 6. Pictures and STEP files in the chat

### 6.1 What can be attached

- **Pictures:** PNG, JPEG and WebP. [Call] Screenshots, phone photos of a robot, a sketch on paper.
- **Shape files:** STEP, and also STL and 3MF, which the app's engine reads. [Call] section 11, 5.
- **Not in the chat:** build123d `.py` files go through Import only, because they are code that runs. PDF, Word and other files are refused with one sentence.
- **Import keeps the main design's list** (STEP, STL, 3MF, `.py`). [Vlad] An attached STEP placed in the design is an imported STEP, with an imported STEP's limits.
- **Sizes:** a picture up to 20 MB. The laptop makes it at most 1568 pixels on its longest side and sends it as JPEG (photos) or PNG (screenshots), under 5 MB, which both programs take from a tool. A shape file up to 500 MB, the upload limit of the saving design. At most 10 files per message. [Call]
- A message may have files and no text. The server's "Write a message first" becomes "Write a message or attach a file". [Call]
- Only laptops that may use the AI can attach, since attaching sends a message to the AI.

### 6.2 How it works

1. The laptop sends each file to the Jetson with the message, through the saving design's file upload route. Files are stored once by SHA-256, as in section 7 of the saving design, and count toward its 5 GB free-space rule. [Vlad: A]
2. **Files are numbered per chat,** the chat the app shows for that branch, so "the picture from before" still works later. They belong to that chat on the Jetson, not to the program's own chat, so they stay reachable after a model change or a lost chat. The AI can open only files of its own chat. [Call]
3. The message reaches the AI with one line per file: [Call]
   `Attached: 3. photo.jpg (picture, 1568 x 1176). 4. motor.step (STEP, 2.1 MB).`
4. The design guide tells the AI to open every attached file before it answers. [Call]
5. The AI opens a file with a new CAD tool, `open_attachment(number)`. It never gets a file name it could open itself, and no tool takes a path. [Vlad: A]
   - **A picture** comes back as a picture, straight from the Jetson. The laptop is not needed.
   - **A STEP** is opened by the CAD engine of the laptop that asked, which gets the file from the Jetson if it doesn't have it. The AI gets: the units found (and whether they looked like inches), the overall size, the parts list with each part's name and size (shortened when long, as `run_design`'s report is today), and pictures from the same four sides as `take_pictures` (iso, front, top, right). [Call: four sides, the same as today's tool, not three]
   - **An STL or 3MF:** the same, with one part.
6. **To place it in the design,** a second new tool, `use_attachment(number)`, returns the line of design code that brings the file in. The AI puts that line into the design with `write_design`. How a design names an imported file is not decided yet: it comes from the import work of stage 2, and this tool follows it. [Call]
7. When a design that uses a file is run on a laptop that doesn't have it, the engine gets it from the Jetson by its SHA-256 first. [Call]
8. A placed STEP has the limits of an imported STEP from the main design: view, measure, place, and simple changes (add material, cut, drill, resize a plain round hole). No sliders.
9. A file placed in a design is stored with the version, as the saving design does for imported parts, so a wiped laptop can open it again.

- **Same on Claude and GPT:** both get the file only through our tool. [Vlad: A] Pictures from our tools reach both programs through `take_pictures` today; that GPT really sees them with Codex's own `view_image` turned off is the first test (section 7).
- A Second look gets the request's files too. [Call]
- Use counts toward the share like any other use.

### 6.3 What Vlad sees

**Three ways in, as in other chats:** [Vlad: "used like in any other chat"]

- **Drop** a file anywhere on the assistant panel. While dragging, the panel shows "Drop to attach: pictures, STEP, STL, 3MF".
- A drop on the 3D view attaches nothing and says: "Drop it on the assistant to send it to the AI, or use Import to add it to the design." [Call]
- **Paste** with Ctrl+V into the message box: a screenshot becomes "Pasted picture 1.png"; a file copied in Explorer is attached as it is.
- **The button** left of the model picker: a paper clip, named "Attach a picture or STEP file" for the tooltip and the screen reader. It opens Windows' file dialog.

**Before sending,** the files wait as chips above the text, each with its number and an × button named "Remove photo.jpg". A screen reader hears "photo.jpg attached". When there are more than fit on one line, the last chip says "+2 more" and opens the full list. [Call]

```
 ┌──────────────────────────────────────┐
 │ [3 · photo.jpg ×] [4 · motor.step ×] │
 │ make a mount like in the picture for │
 │ this motor                           │
 └──────────────────────────────────────┘
 [clip] [Claude Opus 5.5 Normal v] [Send]
```

**Refused files** stay as greyed chips with the reason as their description, and one line under the box sums them up. The other files stay attached. [Call]

```
 [3 · photo.jpg ×] [report.pdf ×] [robot2.step ×]
 2 files can't be sent: report.pdf (not a picture
 or shape file), robot2.step (612 MB, most is 500).
```

When the Jetson has less than 5 GB free: "The Jetson is too full to store files (under 5 GB free). The files were taken off; your text can still be sent."

**While sending** a large file, the message shows how far it got. The job starts when every file is on the Jetson. Cancel puts the text and the files back into the box. [Call]

```
 You: make a mount like in the picture for
      this motor
      [picture] [4 · robot.step]
      Sending robot.step: 61 of 184 MB
      [Cancel]
```

**Sent:** pictures show small (64 pixels high); a click shows one large over the app, with the file name as its text, closed with Escape, which returns the focus. A shape file shows as a chip; once the AI has opened it, the facts show on their own line under it. [Show] opens it in the 3D view with a bar "Looking at motor.step from the chat. [Back to the design]". [Call]

```
 You: make a mount like in the picture for
      this motor
      [picture] [4 · motor.step  Show]
      motor.step: 3 parts, 60 x 60 x 94 mm
 Assistant · Opus 5.5 Normal
 › Opened photo.jpg (3) and motor.step (4)
 The motor is 60 x 60 mm with 4 holes ...
```

## 7. Order

1. **Now, before the Windows installer (stage 1, Task 12):** the share (section 3) and helpers (section 4). [Vlad] Today's jobs are one run each, so "finishes its current step" means the run finishes.
   - **First tests on the Jetson, before helpers are built:** [Call] can each program's helpers be held to the picked model (4.1), and does Codex show its helpers' tool calls (4.3)? Also: does GPT see pictures from our tools (6.2)? It is checked now because `take_pictures` already relies on it. The answers decide, per program, whether helpers are switched on (section 11, 3).
2. **Stage 2, with saving and sharing:** the tree and Start from blank (section 5). [Vlad] They need versions with parents and branches.
3. **Stage 2, after the file upload route of saving and sharing and the import work:** attachments (section 6). [Vlad] They use the same route and file store, and `use_attachment` needs the way a design names an imported file.

Each part gets its own plan once Vlad has approved this document.

## 8. What this changes in the other designs

**Design process (2026-12-17)**
- "No AI manages other AIs" becomes: **the server walks through the steps; inside one step the AI may start helpers.** The steps, their order and the Second look stay as approved. A helper is never a step and never the Second look.
- "At a usage limit the job stops after its last step and asks" now also holds at FTC CAD's share.
- Reference photos move from "Later, stage 3" to stage 2: they are attachments.
- The run count ("Runs: 3 of at most 4") does not count helpers.

**Saving and sharing (2026-12-17)**
- Section 6: History is drawn as a tree; "Start from blank" joins it; Open is followed by a bar that offers the ways to change an old version (5.3).
- Section 4: "Go back to v9" after Open is made from the newest version of that branch (5.3). A version made from nothing is no longer only the first one of a subsystem.
- Section 7: chat files are stored like imported part files and count toward the 5 GB rule.

**Main design**
- Section 3, "Usage": jobs count against the plans' limits **and** against FTC CAD's share.
- Section 6, the screen: the assistant panel takes files; History opens over the 3D view.
- Section 7, "CAD tools the AI gets": adds `open_attachment` and `use_attachment`. "The CLI gets only our CAD tools" stays true, with the helper tool added. Tool calls of one job go to the laptop one at a time.
- Section 8, "No silent swaps": also at FTC CAD's share, and for helpers' models.

## 9. Done means

**The share**
- With `sudo ftccad-server limit claude 1`, one small Claude job runs, and the next is refused with "FTC CAD has used its 1% of Claude this week" and the right reset time, in the laptop's time. After `sudo ftccad-server limit claude 60` the next one starts, without a restart. The typed message is still in the box after the refusal.
- Two Claude jobs at once are counted once: with a stand-in program whose readings are known, the count equals the plan's rise over the time both ran, plus the late reading.
- A window that starts again sets its count to 0; a reset time that moves by 2 minutes does not (tested with a stand-in clock).
- A Fable job is refused when Claude's week is at the share, though Fable's week is not.
- A job queued while the share fills is refused when its turn comes. A job waiting for its "before" reading does not hold up its laptop's other messages.
- `sudo ftccad-server limit` shows the same numbers as the app's model list, also with the server stopped.
- With the usage reading broken, a new job is refused with the "can't check" text; with the share at 100 it starts.

**Helpers**
- `doctor --live` passes on the Jetson for both programs with the helper part of 4.3, and fails on purpose when a helper is given one tool that is not ours.
- A helper asked to use another model runs on the picked one, or the run is refused.
- Two jobs at once, each with 3 helpers, leave at least 1 GB of memory free on the Jetson (as Task 11 step 7). If not, fewer helpers.
- Stop ends a run that has helpers within 5 seconds, and no helper is still running afterwards.
- No helper text appears in the chat outside the folded line.

**The tree**
- An Intake with main, a branch, a "Replace theirs with mine" version, two versions made from the same one, a blank start and an unsent save is drawn with every line right, and every version is in it or counted as hidden by the filter.
- 300 versions scroll without stutter on a target laptop.
- At 1366 x 768 and 150 %, light and dark: 8 rows show with the details strip open, nothing is cut but notes, and all of it works by keyboard alone. A screen reader reads "made from" for every row.
- Start from blank gives a new branch whose first version is empty and made from nothing; main has not changed.
- After Open of an old version, nothing can be changed until "Start a branch here" or "Go back to v19" is pressed, and nothing typed is lost.

**Attachments**
- A photo of a part and "make this" give an answer that describes what is in the photo, once on Claude and once on GPT.
- A goBILDA motor STEP is attached; the AI reports its overall size within 0.1 mm of the engine's own measurement, places it, and the design is kept. A wiped laptop opens that version again.
- An inch STEP is reported as inches.
- A 184 MB STEP attaches with a progress line, and Cancel puts it back into the box.
- Drop, paste and the button each attach a file, and a screen reader hears each one.
- No tool accepts a path, and the AI can't open a file that was not attached to its chat.

## 10. Left to the builder

Tables and routes for the counts and readings, the form of the refusal message, the new "helper" message, the exact Claude helper tool name and settings on the Jetson's version, Codex's settings for the number and depth of helpers, the lock that keeps one job's tool calls in order, how the tree is laid out (the columns' order and when they fold), how it draws 300 rows quickly, the colours of branch columns (shown to Vlad first), how a picture is shrunk, how the AI's attachment line is worded, and how the engine gets a missing file by its SHA-256.

## 11. Answered by Vlad

Answered by Vlad on 2026-12-18: every [Call] below stands as written. [Vlad]

1. **How far may one step go over the share?** You decided a running job finishes its current step. A Best run can take hours. Should the server stop a step in the middle when it is, for example, 10 points over the share, keeping its draft? [Vlad, as the Call: no, it finishes.]
2. **When the usage can't be read, start jobs or not?** Refusing is the safe side. But if Claude Code stops answering the usage question, the server asks only once a day, and if asking ever used the plan, it stops asking until a restart. Then FTC CAD can't use Claude for up to a day, or until the server restarts, unless you set its share to 100. [Vlad, as the Call: refuse.]
3. **Helpers that can't be fully held:** if the first tests show that a program's helpers can't be kept on your picked model, or that Codex doesn't show what its helpers do (so the lockdown can't be proven), should helpers stay off for that program only? [Vlad, as the Call: yes, off for that program; on where both hold.]
4. **One share per plan, or one per window?** For example 50 % of the week but 80 % of the 5 hours. [Vlad, as the Call: one per plan.]
5. **STL and 3MF in the chat too, or only pictures and STEP?** [Vlad, as the Call: STL and 3MF too.]
6. **May a sent picture be deleted from the Jetson?** Photos can show people. Today nothing is ever deleted. [Vlad, as the Call: kept like everything else.]
7. **At most 3 helpers at once per run?** [Vlad, as the Call: 3, lower if the memory test says so.]
