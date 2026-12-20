# FTC CAD: saving, sharing and combining subsystems

Date: 2026-12-17. Status: approach approved by Vlad on 2026-12-17. A fresh engineer read it for gaps, and their findings are worked in. The details still need Vlad's look before it is planned.

It adds to [the main design](../../../ftc-cad-design.md) and wins where the two differ. Labels: **[Vlad]** = Vlad said it or approved it. **[Call]** = chosen for Vlad, who can change it. **[Tested]** = tried in a throwaway test on 2026-12-17.

## 1. What it is for

- A lost or broken laptop loses no design that was saved on the Jetson. [Vlad]
- Another person can get the newest intake without getting anything else. [Vlad]
- Every subsystem is its own assembly, and one STEP file combines them into the whole robot. [Vlad]
- It works like Git, without GitHub: what changed, get the latest, go back, branches. [Vlad]
- **Nothing updates by itself.** Files move only when someone presses a button. [Vlad]

**Not the goal:** live editing together, merging STEP files, accounts with passwords, storing other kinds of files, replacing Onshape.

**It has failed if** a save disappears without a word, a design on screen changes by itself, the robot quietly uses a different version than it says, or someone needs to know Git words to use it.

## 2. Approaches considered

| | How | Trade-off |
|---|---|---|
| **A. Extend our own version store** (picked by Vlad) | The Jetson's database already has numbered versions that can't be changed. Add parents, branches, sharing and files. | We write the branch rules ourselves, but they fit designs, and a save and its AI job are stored in one step |
| B. Real Git on the Jetson, behind the server | Branches, text merging and compact storage for free | Merges by line, which fits designs badly, and needs all the same screens |
| C. A shared folder | Least work | No record of what changed, and people overwrite each other |

## 3. Words on screen

| Word | Meaning |
|---|---|
| **Keep** | Save the design as the next version |
| **Share** | Mark a version as ready for others, with a note and a STEP file |
| **Get latest** | Load the newest shared version of this subsystem |
| **History** | All versions of this subsystem |
| **Branch** | A second line of the same subsystem, with a name |

No "commit", "push", "pull", "merge" or "head" on screen. [Call]

## 4. Versions

- One numbered series for each subsystem, over all its branches, so "Intake v14" means exactly one design. [Call]
- A version holds: number, branch, **the version or versions it was made from**, design source, the request or note, laptop, date, and the engine version that ran it. It is never changed or deleted.
- The laptop gives each version a permanent ID when it is made. "Made from" uses these IDs, so it also works for saves the Jetson doesn't have yet and after a restore. The number comes from the Jetson and is for people.
- **"Newer" never means a higher number.** A version is newer than the open one if the open one is not based on it, and it is the last on its line. Work done offline gets a late number but can be older.
- **Keep never refuses.** [Call] It adds a version made from the one that was open, whatever others did in between. Two versions made from v14 are simply both in History. This replaces today's refusal, where the second change could be lost.
- Keep takes only designs that ran, as today.
- **A save that is cut off** can be sent again without making a second version: the Jetson answers a known ID with the version it already made.
- **Go back to v9** makes a new version with v9's design, made from the version that is open now. So it can be shared like any other change. Nothing is erased, and History says "back to v9".

**Opening a project** [Call]
- The laptop opens the version it had open last. The first time, it opens the newest shared version, or the newest kept one if nothing is shared yet.
- If there is something newer on that branch, it says so and waits for a press:
  - "v15 is available. [Get latest]" for a shared version
  - "v16 was kept on Laptop A, not shared yet. [Open]" for a kept one
- If several lines were left open, it names each one. Work kept on another laptop stays on offer until it is opened, shared, or set aside with "Don't show again".
- It looks when a project is opened, after a reconnect, when "Get latest" is pressed, and with the answer to every Keep and Share. No timer.

**Without the Jetson**
- Keep stores the version on the laptop and shows "2 saves are only on this laptop. [Send]". They get their numbers when sent.
- They are not sent by themselves. [Vlad: no automatic updating] This replaces "changes sync when it's back" in the main design.
- Back online, **Keep and Share count as a press:** they first send the unsent saves this design is based on, and say so. The AI asks for Send first, because the Jetson must know the version it starts from. Share needs the Jetson.
- The laptop keeps a copy of every version it has opened, so it can open them without the Jetson, and they help if the Jetson is lost.

## 5. Share

1. The user writes one line about what changed. It may not be empty.
2. The laptop keeps the design if it isn't kept yet, runs it, makes the STEP, opens that STEP again and compares it with the design: same parts by name, sizes within 0.01 mm, volumes within 0.1 %.
3. It sends the STEP and a picture first, and the "shared" mark last. If it is cut off, nothing is shared, and pressing Share again finishes it.

A design that doesn't run can't be shared. A shared version stays shared; a mistake is fixed by sharing a newer one.

**When two people changed the same subsystem.** Share looks at the newest shared version that this design comes from. If the branch has a newer shared one, the app says who shared it, with their note, shows both models, and offers:
- **Replace theirs with mine:** mine becomes the latest on this branch. Theirs stays in History, and the new version counts as made from both. The app first warns and shows what would be lost: sizes and parts that are only in theirs. Nothing is replaced until the user confirms. [Vlad]
- **Share mine as a branch**, with a name. This makes a new version on the new branch, because a kept version never changes.
- **Repeat my request on v15**: the AI does the same request again on the newest version, as a normal change with Keep and Undo. Only if the changes came from requests, and the laptop may use the AI.
- **Use theirs**: opens v15. Mine stays in History.

## 6. History and branches

- **Each line shows:** number, shared or not, note or request, laptop, date, branch, and what it was made from. Shared ones have a picture.
- **What changed** is worked out, not only written: sizes ("hole 5 to 9 mm"), parts added and removed, and the new overall size.
- **Buttons:** Open (look at it without changing anything), Go back to this, Start a branch here.
- **A branch** starts from any version. Its own "Get latest" looks at that branch only. A new branch starts a new AI chat, and each branch can have its own AI job.
- The first branch is called "main". **Make this main** shares the branch's newest shared version on main. If main has something newer, it asks the same question as Share, including "Replace theirs with mine".

## 7. Files on the Jetson

- STEP files, pictures and imported parts are stored once per content, under their SHA-256, compressed. The laptop checks the SHA-256 after a download.
- A 44-part test intake made a 1.6 MB STEP, 0.3 MB compressed. [Tested] 10 subsystems with 200 shared versions each would be about 0.6 GB. Real parts with many faces will be larger.
- Nothing is deleted by itself. Below 5 GB of free space, Share and new imported files are refused with a plain sentence. Keep still works for everything else, because a design is a few KB. A design that needs a refused file stays on the laptop as an unsent save.
- An imported part file is sent with the first Keep that uses it, once. Otherwise a wiped laptop could not open every kept version.
- File uploads need their own route, because normal requests stop at 2 MB. Largest file: 500 MB, since Vlad's robot STEP has 184 MB.
- The Jetson still does no geometry. Laptops make, check and combine all STEP files.

**To go on editing, these must be stored:** the design source with its sizes, connections and poses; every imported part file it uses; the engine version; for a robot also the list and positions. **A STEP has** shapes, part names, colours and positions, but no named sizes, connections or history. It is the fallback if a design no longer runs in a newer engine: the app then shows the STEP and says that the design can't be edited in this version.

## 8. The robot

- A robot is a project of its own, with the same versions, sharing, history and branches. Its content is a list, not code.
- **Each entry:** a name, the subsystem, an exact **shared** version, its fingerprint (SHA-256 of the design), and a position and rotation in mm and degrees. The same subsystem can be in it twice.
- **A newer version is offered, never taken:** "Intake v15 is available. [Compare]". Compare shows old and new in place on the robot. If the new one sits somewhere else, because it was drawn around another point, that is visible before accepting.
- If the version in the robot is on a branch, or main has moved to another branch, the entry says so.
- **Export full robot** combines the stored STEPs of exactly the listed versions on the laptop: one assembly for the robot, one inside it for each subsystem, with their parts. Three made-up subsystems with 52 parts combined in 0.3 s, and names, shapes and positions were the same after re-opening. [Tested]
- Sharing a robot stores that combined STEP with it.
- **First version's limits:** start pose only, and imported robot STEPs come in with the import work. Joints, poses and whole-robot checks stay in stage 3 of the main design.

## 9. Merging, later

Only one case is merged: since the common version, one side changed nothing but the values of named sizes. Those values go into the other side's design, the laptop runs it, and the result is shown as a change with Keep and Undo. If both changed the same size, the user sees both numbers and picks.

Everything else stays a choice between two versions. Reason: in a test, a text merge without any conflict put a post completely inside a motor. [Tested]

## 10. People and keys (replaced)

Replaced by [people, positions and approving](2026-12-19-people-roles-and-approval-design.md), section 4 and 5.

- History shows the laptop's name ("Sam's laptop"). There are no accounts. [Call]
- **Each laptop key gets a switch: may use the AI or not.** It is off unless Vlad turns it on when adding the laptop. The AI runs on Vlad's own Claude and ChatGPT logins, and the main design found that other people's requests must not go through them. A laptop without it can do everything else, and the assistant panel says why it is off.
- Any laptop with a key can keep, share and get every project. Rights per project are not part of this.
- Vendor part files, and STEPs that contain them, may go to every laptop of the team, never public, each with its source. Files imported by hand, such as AndyMark's, only with Vlad's OK. Not legal advice. [Vlad, 2026-12-17]

## 11. Backup

- Starts with the first real install on the Jetson, not in stage 4, because the Jetson has the only complete history.
- Once a night the Jetson makes a checked copy of the database (`VACUUM INTO`; a plain copy of the open file missed saved versions in a test [Tested]) and the new files. The second computer gets it over Tailscale.
- Restoring is tried once for real before it counts as done. After a restore, a number could be given out twice, which is why a robot stores the version's ID and fingerprint too and refuses a version that doesn't match. Laptops offer to send versions the restored Jetson doesn't have; they get new numbers.
- **Open for Vlad:** which computer holds the backup. Needed when the Jetson is set up.

## 12. Order

1. **Now, with the chat panel:** a newer version is offered with a button and never swapped in. [Vlad]
2. **With the Jetson install:** the backup.
3. **Stage 2:** versions with parents, saves without the Jetson, Share, Get latest, History, branches, the AI switch.
4. **Stage 3:** the robot list, Compare, the combined STEP.
5. **After that:** merging sizes.

Versions made before step 3 stay valid: each counts as made from the one before it, on main, not shared.

## 13. Done means

- A laptop is wiped, gets a new key, and opens every version that was kept on the Jetson.
- Laptop A keeps and shares an intake. Laptop B sees the offer, its screen does not change until the button is pressed, and then it has the same design and a STEP with the same measurements. No other subsystem was downloaded.
- Both change v14 and share. Both designs are still there, and the second person was asked.
- **One person's week:** A shares v3. B keeps v4 and v5 without sharing. A, open since before that, keeps and shares v6 from v3. B keeps two more offline, reconnects and sends them. At every point both laptops name the work that the open design doesn't include, B can share with "Replace theirs with mine", and nothing is missing from History.
- Keep and Share are cut off at every step and tried again: never two versions, never a half-shared one.
- Going back to v9 leaves v10 to v15 in History.
- A robot of three subsystems exports one STEP, which opens **in Onshape** with three assemblies at the right places. Not tested yet; try it before building the rest of section 8.
- The robot keeps Intake v14 after v15 is shared, until Vlad accepts v15.
- A laptop without the AI switch can't start a job, also when it talks to the server directly.
- The database is restored from the backup on another computer, and every shared STEP matches its SHA-256.

## 14. Left to the builder

Tables and routes, how uploads continue after a break, folder layout on the laptop, the form of the robot list, how "what changed" is worked out, how pictures are made, screen layout (with mock-ups shown to Vlad first), and how the second computer fetches the backup.
