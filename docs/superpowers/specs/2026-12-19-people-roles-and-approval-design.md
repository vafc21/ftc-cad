# FTC CAD: people, positions and approving designs into the robot

Date: 2026-12-19. Status: approved by Vlad on 2026-12-19, with all seven questions in section 13 answered as the [Call]s there. Nothing is built. A builder and a UI/UX reviewer read it, and their findings are worked in. Section 13 holds the questions only Vlad can answer.

It adds to [the main design](../../../ftc-cad-design.md), the [saving and sharing design](2026-12-17-saving-and-sharing-design.md) and the [usage share, helpers and version tree design](2026-12-18-limits-helpers-tree-attachments-design.md), and wins where they differ. **It replaces section 10 of the saving and sharing design** ("People and keys"). Section 10 below lists every place it changes them.

Labels: **[Vlad]** = Vlad said it or approved it. **[Call]** = chosen for Vlad, who can change it. **[Tested]** = tried in a test. Nothing in this document is tested yet.

## 1. What it is for

- **The team has positions.** A mentor and a mechanical lead look at a design and approve it before it goes into the robot everyone builds from. [Vlad]
- **One approval is enough, except for a whole new subsystem.** A new subsystem entering the robot needs both a mentor and a mechanical lead. [Vlad]
- **The mentor assigns positions to people.** [Vlad]
- **The app asks for your name the first time it opens.** [Vlad]
- **How positions are given out is Claude's to work out**, "like a key or stuff". [Vlad] This document's answer is invite codes (section 5).

**Not the goal:** accounts with passwords, email, sign-in with Google or anything else, rights per project, a usage share per person, chat between people, rules for who may change which subsystem.

**It has failed if:**
- someone gets a position by typing a name, or by anything but a mentor's invite, a mentor's change in the Team screen, or a command on the Jetson
- the robot list changes without an approval, or with fewer approvals than the rule asks for
- a mentor, or anyone, can see or copy a laptop's key
- an invite code works twice, after 24 hours, or after it was cancelled
- a removed person's laptop can still change anything on the server
- a "Changes asked" answer comes without a note, or the builder can't find it
- anything is deleted: a request, a note, an approval, a version
- someone needs Git words, or the Jetson, to join the team

## 2. Approaches

**Giving out positions** [Call]

| | How | Trade-off |
|---|---|---|
| **A. Invite codes from the app** (picked) | A mentor makes an invite: a name and a position. It gives a short one-time code. The new person types the server's address and the code; their laptop gets its own key, tied to them. | Nobody handles keys, nobody needs the Jetson for each laptop. One new route answers without a key, so it needs a rate limit. |
| B. The mentor runs commands on the Jetson | `add-laptop` with a position, for every laptop | Every mentor would need SSH on the Jetson, and whoever can log in there can read Vlad's AI logins (`deploy/jetson/README.md`, "Who can see what"). |
| C. Typed names plus a team password for mentors | Anyone who knows the password can act as a mentor | A typed name proves nothing. A shared password leaks and can't be taken back from one person. |
| D. Accounts with passwords or email | Like a website | Not the goal. Passwords get forgotten, and email needs a mail service. |

**Approving** [Call]

| | How | Trade-off |
|---|---|---|
| **A. Requests** (picked) | A builder asks for one shared version to go into the robot. Approvers see a list, compare, and approve or ask for changes. Only an approval changes the robot list. | One more screen. Every change of the robot leaves a record of who asked and who approved. |
| B. Approvers change the robot themselves | No requests; mentors and leads edit the robot list | Builders can't say what they want in, and nobody else checks an approver's own change. |
| C. Anyone changes it, approvers undo | Fast | The robot everyone builds from is wrong until someone notices. |

## 3. Words on screen

| Word | Meaning |
|---|---|
| **Position** | Mentor, Mechanical lead, Builder, or "No position yet". Vlad's word. [Call] |
| **Invite** | A name, a position and a one-time code, made by a mentor |
| **Join with a code** | Type the server's address and a code to connect this laptop |
| **Team** | The screen of people, their laptops and positions |
| **Ask for approval** | A builder's request for one shared version to go into the robot |
| **Robot requests** | The screen that lists those requests |
| **Approve** | Say yes to a request |
| **Ask for changes** | Say no, with a note saying what to change |
| **Waiting, Approved, Changes asked, Taken back, Replaced** | What happened to a request |

Always "Mechanical lead" in full, never "mech. lead". Still no "commit", "merge", "pull request" or "push" on screen. "Branch" stays, as in the saving design. [Call]

Times follow Windows' own setting (12 or 24 hours); the mock-ups use 24 hours. Days are written out for screen readers ("Saturday", not "Sat"). [Call]

## 4. People and positions

### 4.1 A person

- **A person has:** a name (as the mentor typed it in the invite), one position, an AI switch, and up to 5 laptops. [Call]
- **Each laptop has its own key.** The laptop makes the key itself when it joins and keeps it in Windows' Credential Manager, as today's key is kept. It sends the server only the key's SHA-256, which is all the server stores, as today. So a key never travels and is never shown to anyone. [Call]
- **One person is the owner:** Vlad. The owner is the person whose Claude and ChatGPT plans run the AI. Only the Jetson can remove the owner, change the owner's position, name or laptops, switch the owner's AI, or make a code for another laptop of the owner (other than the owner's own laptops). A mentor in the app can't. [Call]
- **Names are unique among people on the team, ignoring small and capital letters.** A second "Sam" gets: "There is already a Sam on the team. Add a last name or an initial." A removed person's name can be used again. [Call]
- **Names are shown live.** The server stores the person, not the name, on every version, request and approval, so a rename shows everywhere. A mentor can rename a person in the Team screen. A person can't rename themselves. [Call]
- **History shows the person and the laptop:** "Sam Lee · Sam's laptop". Before, it showed only the laptop. [Call]
- A removed person stays in History as "Sam Lee (removed)". Their versions, requests and approvals stay. [Call]
- **Laptop names are unique on the server**, as today. A clash gets " 2": "Sam's laptop 2". [Call]

### 4.2 What each position can do

Each position can do everything of the positions to its left. [Call]

| Can | No position yet | Builder | Mechanical lead | Mentor |
|---|---|---|---|---|
| Open every project and version, History, Compare, Get latest, export files | yes | yes | yes | yes |
| Try changes on this laptop (sliders, code) | yes | yes | yes | yes |
| Keep to the Jetson, Share, start branches, make subsystem projects | | yes | yes | yes |
| Use the AI, if their AI switch is on (section 8) | | yes | yes | yes |
| Ask for approval; take back their own request | | yes | yes | yes |
| Approve, or ask for changes | | | yes | yes |
| Make a robot project | | | yes | yes |
| Invite people, change positions, rename and remove people and laptops | | | | yes |
| Switch a person's AI off | | | | yes |
| Make a code for another laptop of their own | yes | yes | yes | yes |

- **No position yet** is for a team member who joined but has no job on the team yet. They can look at everything and try things. Nothing they do reaches the Jetson. Once the saving design's laptop-only saves exist (stage 2), their Keep stores on the laptop only, with "Only on this laptop. A mentor can give you a position so you can send it." Before that, Keep is greyed for them. Outsiders are not invited at all, because vendor files go to every person on the team (saving design, section 10). [Call]
- **The AI is a switch per person**, not a position, but it also needs Builder or up, since an AI job keeps its draft on the Jetson. [Call]
- **The server checks every right on every request**, also when a laptop talks to it directly. It looks up the laptop's person and position each time, as it looks up the key today. The app only greys out what the server would refuse. [Call]
- **A greyed-out control says why**, and keyboard users can reach the reason: the control stays focusable, is marked as not available for screen readers, and has the reason as its description. "Builders and up can share. Your position: No position yet." [Call]
- **A change of position takes effect on the next request** from any of that person's laptops. An open app learns it within 30 seconds, the same time it checks its key today, and its buttons change without a restart. [Call]
- **A change during work:** a queued AI job of someone whose AI was switched off, or whose position dropped below Builder, is refused when its turn comes. A running job finishes. An approval is checked again at the moment it is stored. [Call]
- **Approvals already given stay valid** if the approver's position changes later. [Call]
- **At least one mentor.** In the app, the last mentor can't remove themselves or change their own position: "The team needs at least one mentor." The Jetson can. [Call]
- **Mentors are trusted fully.** A mentor can make another mentor or a mechanical lead. Every such change is in the team's change list (6.4) and in `ftccad-server people --changes`, so the owner can always see who did what. [Call]

### 4.3 Today's laptops, and the first owner

- At the update, **every laptop that has a key today becomes a laptop of one person**, the owner, a mentor, with the AI on, named "Vlad". Today only Vlad has keys (main design: one user). The update step prints how to change the name: `sudo ftccad-server rename "Vlad" "..."`. [Call]
- `ftccad-server people` shows the result. If one of today's laptops is someone else's, Vlad removes it with `remove-laptop` and invites that person.
- No laptop has to join again. Its key keeps working.
- **On a new Jetson with nobody on the team,** the first person invited on the Jetson with `--role mentor` becomes the owner. [Call]

## 5. Invites, codes and keys

### 5.1 How an invite works

1. **A mentor makes an invite** in the Team screen: a name and a position. [Call]
2. **The app shows a code once**, with the server's address: `KD7F-QX3M-PW9T`. It works **once, for 24 hours**. [Call]
3. The mentor reads it out, or copies the whole invite as one message and sends it the way the team talks. FTC CAD sends nothing. [Call]
4. **The new person types the server's address and the code** in the app on their own laptop. Their laptop must already reach the Jetson over Tailscale (5.3). [Call]
5. The app shows who the code is for: "This code is for Sam Lee, Builder." The person presses Join. If it isn't them, they don't.
6. **The laptop makes its key** and sends the code, the laptop's name and the key's SHA-256. The server ties that key to the person. [Call]
7. The code is used up. The Team screen shows Sam's first laptop.

**A cut-off join:** if the answer never arrives, the laptop sends the same code and the same SHA-256 again, and gets the same answer. The code counts as used only for that key. [Call]

**A laptop that can't keep a key** (today's "This computer forgets the key when the app closes") can't join: "This computer can't store the key safely, so it can't join. Ask Vlad." Otherwise every restart would need a new code. [Call]

**A laptop that already has a key** (joining again, for example as another person) sends its old key too, and its old laptop entry is removed in the same step. [Call]

**A second laptop** for the same person: a code made by a mentor ("New code for another laptop" in the Team screen), or by the person themselves from one of their laptops (Settings, "Add another laptop of mine"). It keeps the person's position. [Call] Two limits:
- For the owner, and for anyone whose AI is on, only the person themselves or the Jetson can make such a code. Otherwise a mentor could join as them and use the AI on Vlad's plans, or put their name on approvals. [Call]
- The 5-laptop limit is checked when the code is used: "Sam has 5 laptops, the most. Remove one first." [Call]

**The first mentor is made on the Jetson.** [Call] Vlad runs `sudo ftccad-server invite "Ms. Rivera" --role mentor`. Vlad stays the owner, and the Jetson commands always work, whatever happens in the app.

### 5.2 The code

- **12 characters, in three groups of four:** digits and capital letters, without I, L, O and U, so nothing looks like something else (Crockford's alphabet). Typing is forgiving: small letters, spaces and missing dashes are fine, and O, I and L are read as 0, 1 and 1. That is about 10^18 codes. [Call]
- **Stored only as its SHA-256,** like keys. It is shown once, to the person who made it, and never again. A lost code is cancelled and a new one made. [Call]
- **Dead when** it was used, after 24 hours, when cancelled, when the person it is for was removed, or when the laptop that made it was removed. [Call]
- **A mentor can cancel** any waiting invite. A person can cancel their own laptop code. [Call]
- **At most 10 waiting invites for new people**, and **at most 1 waiting laptop code per person.** A new laptop code replaces that person's older one. So a builder's codes never block a mentor's invites. [Call]
- **An invite that runs out** leaves the person on the team, with "No laptop yet. The invite ran out." and [New code] in the Team screen. A mentor can also remove them. [Call]

### 5.3 Joining, on the server

- **One new route, `join`, is the only one the server answers without a key.** Today every route needs a key, "not even a 404" without one (`app.py`). The gate lets through only a POST to `join`, with a body of at most 1 KB. [Call]
- It does two things:
  - **check:** says whose code it is and for which position. It does not use the code up.
  - **join:** takes the code, the laptop's name and the key's SHA-256. It answers with the person's name, their position and their AI switch, or with a sentence.
- **Tailscale only, as today (ruling R63).** The route is on the same port, on the Jetson's Tailscale address, never on the public internet. So a laptop must already reach the Jetson over Tailscale before a code can work. Getting someone onto Tailscale stays Vlad's step, outside FTC CAD (section 13, 5).
- **The rate limit** [Call]: 5 wrong codes from one Tailscale address in 10 minutes, and that address waits until 10 minutes after its first wrong try: "Too many wrong codes from this laptop. Try again at 10:40." Only wrong codes count, in check or join. The counts are kept in the database, so a restart doesn't reset them. There is no limit for the whole server: with 10^18 codes and at most 10 waiting, it would add no safety, and one laptop could use it to stop everyone from joining.
- **What a wrong code hears:** "This code isn't right. Check it, or ask a mentor for a new one." Only a code that matches exactly says more: "This code was already used." or "This code ran out on Saturday 10:42. Ask for a new one." [Call]
- **The code never goes into a web address, a log or an error report.** It goes in the request's body only. Today's logs already leave out what a request holds (`LogFormat`). [Call]

### 5.4 Removing

- **Removing a person switches off all their laptops.** Their keys stop working on the next request, and their open connections close within 30 seconds, as for a removed key today. Their waiting codes die. Their waiting requests become "Taken back". Their approvals stay. Their work stays. [Call]
- **Removing one laptop** (lost or given away) stops only its key and the codes it made. A mentor can remove any laptop but the owner's; a person can remove their own other laptops in Settings. [Call]
- A removed laptop's app hears "This laptop was removed from the team. Ask a mentor for a new code." Its unsent saves stay on it. [Call]
- Nothing in History is deleted.

### 5.5 Commands on the Jetson

`add-laptop` **moves to invites.** [Call] A laptop with no person would have no position, no AI switch and no name in History, so every laptop belongs to someone now. A shared shop laptop is invited as a person of its own, named for the laptop ("Shop laptop"), as a Builder at most, because anyone at it acts as that person. Running `add-laptop` prints: `Laptops now join with a code: sudo ftccad-server invite "NAME" --role builder`. `remove-laptop` stays.

```
$ sudo ftccad-server invite "Ms. Rivera" --role mentor
Invite for Ms. Rivera, mentor. AI: off.
Code: KD7F-QX3M-PW9T
It works once, until Saturday 10:42.
In the app: Join with a code. Server address: 100.104.22.23

$ sudo ftccad-server invite "Sam Lee"
Sam Lee is already on the team (builder).
Code for Sam Lee's next laptop: 7HN2-WQ4E-R8ZC, until Saturday 10:45.

$ sudo ftccad-server people
Owner: Vlad

  Vlad         mentor           AI on   Vlad's laptop, Vlad's desktop
  Ms. Rivera   mentor           AI off  Rivera laptop
  Sam Lee      builder          AI off  Sam's laptop
  Ana Cruz     mechanical lead  AI off  invite waiting, until Sat 10:42

Change it:  sudo ftccad-server role "Sam Lee" lead
            sudo ftccad-server ai "Sam Lee" on
            sudo ftccad-server rename "Sam Lee" "Sam L."
            sudo ftccad-server remove-person "Sam Lee"
            sudo ftccad-server remove-laptop "Sam's laptop"
See who changed what:  sudo ftccad-server people --changes
```

- Positions on the command line: `mentor`, `lead` (also `mechanical-lead` and `"mechanical lead"`), `builder`, `none`. `--role` is needed for a new person. [Call]
- `invite` with the name of someone on the team makes a code for another laptop, and refuses a different `--role`: `Sam Lee is already a builder. To change it: sudo ftccad-server role "Sam Lee" lead`. [Call]
- `ai NAME on` asks first (section 8). [Call]
- `owner NAME` moves the owner mark. Only on the Jetson. [Call]
- They work with the server stopped, like `limit`. With the server running, it uses a change on the next request, and open apps learn it within 30 seconds. [Call]

## 6. What people see

On a 1366 x 768 laptop at 150 % the app has about 911 x 480 pixels. The dialogs here are 440 pixels wide (today's Settings dialog is 360, too narrow for the code). The Team and Robot requests screens open over the 3D view, like History: 631 x 406 pixels. Text is 13 pixels with lines of about 19; every mock-up below fits, and what can grow scrolls, as said for each. [Call] All of it comes in light and dark, with the app's colours. Colour is never the only sign: every state is also a word.

The top bar gets two buttons next to Settings: **Team**, and **Robot requests**, which shows a number when something waits for you ("Robot requests 2"). For approvers that is requests waiting for them; for builders, answers to their own requests they haven't opened yet. Its name for a screen reader says it in words: "Robot requests, 2 waiting for you". When the number rises, a polite status line says "New request: Intake v15 from Sam Lee" or "Ms. Rivera answered your request for Intake v15". [Call]

**Team and Robot requests act as dialogs:** the focus stays inside while they are open, Escape closes them, and the focus goes back to their top-bar button. [Call]

### 6.1 The name, at first start

The first time the app opens on a laptop, before anything else. [Vlad]

```
 ┌ Welcome to FTC CAD ─────────────────────────┐
 │                                             │
 │  What's your name?                          │
 │  [ Sam                                   ]  │
 │                                             │
 │  This laptop will be called "Sam's laptop". │
 │  Next, you'll join your team.               │
 │                                             │
 │                                [Continue]   │
 └─────────────────────────────────────────────┘
```

- The name field has the focus. Enter presses Continue. Continue with an empty field shows "Type your name first." under the field, read out at once, as today's Settings dialog does. [Call]
- **What the name does:** it names this laptop, and it is compared with the invite when joining (6.3). It gives no rights. Positions come only from a mentor. [Call]
- After Continue comes the join dialog (6.3), with "Not now" for working on this laptop alone.
- On a laptop that already has a key from before this update, the field is filled with the name the Jetson has ("Vlad"), so Continue is one press.
- The name can be changed in Settings until the laptop joins. After that the team name is the mentor's to change. [Call]
- Escape does nothing here, because the question comes first. The dialog's text is its description for a screen reader, so it is clear why. [Call]

### 6.2 Making an invite (mentors)

From the Team screen, [Invite someone]:

```
 ┌ Invite someone ─────────────────────────────┐
 │  Name      [ Ana Cruz                    ]  │
 │                                             │
 │  Position  ( ) No position yet              │
 │                can look and try things      │
 │            (•) Builder                      │
 │                can share and ask for        │
 │                approval                     │
 │            ( ) Mechanical lead              │
 │                also approves                │
 │            ( ) Mentor                       │
 │                also runs the team           │
 │                                             │
 │  The AI starts off. Only Vlad can switch    │
 │  it on.                                     │
 │  Ana's laptop must be on Tailscale first.   │
 │  Vlad sets that up.                         │
 │                                             │
 │                 [Cancel]  [Make the code]   │
 └─────────────────────────────────────────────┘
```

This dialog is taller than 480 pixels at 150 %, so its middle scrolls, and the buttons stay at the bottom. [Call]

Then, in the same dialog:

```
 ┌ Invite for Ana Cruz ────────────────────────┐
 │  Mechanical lead                            │
 │                                             │
 │  Code            KD7F-QX3M-PW9T             │
 │  Server address  100.104.22.23              │
 │                                             │
 │  It works once, until Saturday 10:42.       │
 │  Ana opens FTC CAD and picks                │
 │  "Join with a code".                        │
 │  This code won't be shown again.            │
 │                                             │
 │  [Copy invite message]            [Done]    │
 └─────────────────────────────────────────────┘
```

- Builder is picked first, so a quick invite gives the smallest rights that let someone work. [Call]
- The code is large, in a font where 0 and O, 1 and I look different. A screen reader reads it one character at a time: "K, D, 7, F, then Q...". [Call]
- **[Copy invite message]** copies one message, ready to text: "FTC CAD invite for Ana Cruz: server 100.104.22.23, code KD7F-QX3M-PW9T, works once until Saturday 10:42." It then says "Copied" for 2 seconds, also to a screen reader. [Call]
- Closing the dialog before Done asks nothing: the invite stays in the Team list as "Invite waiting" and can be cancelled there. The code itself can't be shown again.

### 6.3 Joining with a code

From the first start, or Settings, [Join with a code]. This replaces today's "This laptop's key" field: no key is ever typed. [Call]

```
 ┌ Join your team ─────────────────────────────┐
 │  Server address  [ 100.104.22.23         ]  │
 │                  The address a mentor       │
 │                  gave you.                  │
 │  Code            [ KD7F-QX3M-PW9T        ]  │
 │                  12 letters and numbers.    │
 │  Laptop name: Sam's laptop       [Change]   │
 │                                             │
 │               [Not now]  [Check the code]   │
 └─────────────────────────────────────────────┘
```

[Check the code] asks the server who the code is for. It does not use up the code. [Call]

```
 ┌ Join your team ─────────────────────────────┐
 │  This code is for:                          │
 │     Sam Lee · Builder                       │
 │  You typed "Sam" at the start. The team     │
 │  will call you Sam Lee.                     │
 │                                             │
 │  Not you? Don't join. Ask the mentor.       │
 │                                             │
 │                          [Back]  [Join]     │
 └─────────────────────────────────────────────┘
```

Then: "You joined as Sam Lee, Builder, on Sam's laptop." and the project list opens.

- **Problems show under their field**, as in today's Settings dialog, and are read out. Address: "This laptop can't reach the team's server. Is Tailscale on and signed in? Vlad can add you." Code: the sentences of 5.3. [Call]
- The "You typed..." line shows only when the two names differ. [Call]
- A wrong address or a closed Tailscale never counts as a wrong code.
- Settings, once joined, shows "Joined as Sam Lee · Builder, on Sam's laptop", and [Add another laptop of mine], [My laptops] and [Remove this laptop from the team].

### 6.4 The Team screen

Everyone can open it. Everyone sees names and positions, so a builder knows who can approve. Only mentors see laptops, AI switches, invites and the buttons. [Call]

**For a mentor:**

```
 Team             [What changed]  [Invite someone]  [x]
 ──────────────────────────────────────────────────────────
 Vlad (owner)   Mentor           AI on    seen now
 Ms. Rivera     Mentor           AI off   seen 10:05
 Ana Cruz       Mechanical lead  AI off   invite waiting
 Sam Lee        Builder          AI off   seen Monday
 Shop laptop    Builder          AI off   seen Friday
 ──────────────────────────────────────────────────────────
 Sam Lee · Builder
 [Change position...]   AI: off. Only Vlad can switch it on.
 2 laptops: Sam's laptop (Monday), Sam's desktop (Sunday)
 [Laptops...]  [New code for another laptop]  [Rename...]
 [Remove Sam from the team]
```

- **Rows:** name, position, AI, and when a laptop of theirs last talked to the server, or "invite waiting" or "invite ran out". The owner's row says "(owner)". Only the list scrolls, and it shows at least 5 rows; the details strip stays below it. [Call]
- **[Change position...]** opens a small dialog with the four positions as choices and [Change position]. Nothing changes until that button is pressed, so moving through the choices with the arrow keys changes nothing. Afterwards a status line says "Sam Lee is now a Mechanical lead." [Call]
- **The AI is text, not a switch:** "AI: on [Switch off]", or "AI: off. Only Vlad can switch it on." (section 8). For the owner: "AI: on. The owner's AI is set on the Jetson." [Call]
- **[Laptops...]** opens a small dialog listing each laptop with when it was last seen and [Remove]. [Call]
- **For an invite waiting,** the strip shows its position, when it runs out, and [Cancel invite]. For one that ran out: [New code]. [Call]
- **For the owner,** the strip has no Rename, Remove, Laptops buttons or new code: "The owner is changed on the Jetson." [Call]
- **Removing asks first:**

```
 Remove Sam Lee from the team?
 Sam's 2 laptops stop working. Sam's versions,
 requests and approvals stay in History.
                         [Cancel]  [Remove Sam Lee]
```

- **[What changed]** lists the team's changes, newest first: "Ms. Rivera made Sam Lee a Builder, Monday 16:02", "Vlad (on the Jetson) switched the AI on for Ana Cruz". Nothing in it is ever deleted. [Call]
- **Keyboard:** Up and Down move by person, Tab goes into the details strip, Escape closes. **Screen reader:** the people are one list; the picked row is marked as selected (and in the "selected" colour, in both themes). Each row reads in full: "Sam Lee, Builder, AI off, seen Monday". [Call]

**For everyone else:** the same list with only name and position, and a line at the top: "Mentors and mechanical leads approve what goes into the robot."

## 7. Asking for approval

### 7.1 The rules

- **Only approvers change the robot list.** [Call] A builder's request never changes it by itself. Approvers are mentors and mechanical leads.
- **Every change of the robot's main line is a request**, also one by an approver. [Call] A change is one of:
  - put a shared version of a subsystem in (new, or in place of the version that is there)
  - take a subsystem out
  - move a subsystem (position or rotation)
  - "Make this main" from a robot branch, which may be several of the above at once
- **The server takes new versions of a robot's main line only through an approval.** Keep, Go back, "Replace theirs with mine" and the sending of laptop-only saves are refused there: "The robot's main line changes only through approval. Ask for approval instead." [Call]
- **Each entry in the robot list has its own permanent ID**, so a request names the exact entry it changes, also when the same subsystem is in the robot twice. [Call]
- **One approval is enough. A new subsystem needs a mentor and a mechanical lead.** [Vlad] "New" means that subsystem project is not in the robot when the request is approved. A second copy of a subsystem already in it, taking one out, and moving one need one approval. A "Make this main" that adds a new subsystem needs two. [Call] section 13, 6.
- **The two approvals of a new subsystem come from two different people:** one a mentor, the other a mechanical lead or a second mentor. Since a mentor can do everything a mechanical lead can (4.2), a second mentor counts. [Call] section 13, 2.
- **Nobody approves their own request.** [Call] When nobody else can give a needed approval, the request waits and says so: "Needs a mechanical lead or mentor other than you. There is none on the team yet." section 13, 3.
- **A request is for one exact shared version,** by its ID and fingerprint, as the robot list stores it. A kept version that is not shared can't be asked for: "Share it first." [Call]
- **Approving makes the new robot version on the Jetson, in one step.** The robot list is data, not geometry, so the server can make it: it takes the newest robot list, makes exactly the asked change, stores the new robot version and marks the request "Approved", all at once. It never takes a robot list from a laptop. If it is cut off, nothing changed. [Call]
- **The combined robot STEP comes after.** The approver's laptop then makes it, as Export full robot does, checks it as Share does, and sends it. Until then the robot version says "Robot STEP not made yet. [Make it]", and any laptop with Builder or up can make it. [Call] This changes the saving design, where a shared robot version stores its STEP from the start.
- **For a new subsystem, the first approval is recorded and the request waits for the second:** "Mentor: approved by Ms. Rivera. Mechanical lead: not yet." The second approval makes the robot version. [Call]
- **The robot changed while the approver looked:** the server refuses the approval if the entry it changes is not as it was when the approver opened the request: "Intake was changed by another approval (now v16). Look again." The request stays waiting. A change to another entry doesn't matter: the server makes the change on the newest robot list. [Call]
- **A request that would put in an older version** than the one in the robot now shows: "The robot has Intake v16 now, newer than this v15." Approving it is still allowed. [Call]
- **Checks:** the builder's laptop runs the checks when asking, and they are stored with the request. They are the robot checks there are at that time: in stage 3's first version the start pose only (starting size, motors and servos, Overlap, Attached); expanded size and moving joints join when stage 3 adds them. The approver sees the stored ones, and can press [Check again] to run them on the newest robot. [Call]
- **A failed check doesn't block approving,** but then the approver must write a note saying why it is fine. [Call] section 13, 7.
- **Robot branches** stay, as a place to try layouts. Anyone with Builder or up changes them freely. Only the main line is "the robot everyone builds from". [Call]
- **Nothing is deleted.** Every request, note, approval and "Changes asked" stays, with who and when. [Call]
- **The asker can take back** a waiting request: it shows "Taken back". Asking again for the same entry replaces their older waiting request: "Replaced by the request for v16". [Call]
- **A newer version is still offered, never taken.** The saving design's "Intake v15 is available. [Compare]" gets [Ask for approval] next to Compare. If someone already asked: "Sam Lee asked for approval. Waiting." [Call]

### 7.2 The request form

It opens from three places: the robot's "v15 is available" offer, a shared version's details strip in History, and "Add a subsystem" in the robot. [Call]

```
 ┌ Ask for approval ───────────────────────────┐
 │  Robot     Robot 2027 (main)                │
 │  Version   [ Intake v15 · main · Monday  v] │
 │  Replaces  Intake v14, same place           │
 │                                             │
 │  What changed, and why                      │
 │  [ Wider rollers so the ball doesn't     ]  │
 │  [ slip.                                 ]  │
 │                                             │
 │  Checks: all pass. Starting size: fits,     │
 │  3 mm spare.                                │
 │  Needs one approval: a mentor or a          │
 │  mechanical lead.                           │
 │                                             │
 │       [Cancel]  [Compare]  [Send request]   │
 └─────────────────────────────────────────────┘
```

**For a new subsystem**, "Replaces" becomes the place, and the approval line changes:

```
 │  New in the robot. Place it:                │
 │  Left-right  [ 0     ] mm                   │
 │  Front-back  [ 180   ] mm                   │
 │  Up-down     [ 40    ] mm                   │
 │  Turn        [ 0     ] degrees, around the  │
 │                        up axis              │
 │                            [Show on robot]  │
 │  ...                                        │
 │  Needs two approvals: a mentor, and a       │
 │  mechanical lead or a second mentor.        │
```

The new-subsystem form is taller than 480 pixels, so its middle scrolls and the buttons stay at the bottom. [Call]

- **The focus starts in "What changed, and why".** Enter makes a new line in it; Ctrl+Enter sends. [Call]
- The note may not be empty: "Write what changed and why." At most 500 characters. [Call]
- The version list has only shared versions, newest first, with the branch. [Call]
- **[Compare] and [Show on robot]** hide the form and show old and new in place on the robot, as in the saving design, with a bar: "Comparing Intake v14 and v15 in Robot 2027. [Back to the request]". The form comes back as it was, note included. [Call]
- If a check fails, the line says which, in words, and Send request still works: approvers decide. [Call]
- After sending: "Request sent. Mentors and mechanical leads will see it in Robot requests." The version's History row shows "shared · waiting".
- Sending needs the Jetson. Without it: "Sending a request needs the Jetson. Your note stays here." The note is kept in the form. [Call]

### 7.3 The approval list (Robot requests)

Opens over the 3D view. Approvers see "Waiting for me" first. Builders don't have that tab; they see "Mine" first. [Call]

```
 Robot requests                                         [x]
 [Waiting for me (2)]  [All open (3)]  [Mine]  [Closed]
 ──────────────────────────────────────────────────────────
 > Intake v15   Sam Lee    new · 1 of 2 approvals   Monday
   Claw v9      Ana Cruz   replaces Claw v7         10:20
 ──────────────────────────────────────────────────────────
 Intake v15 into Robot 2027 · asked by Sam Lee, Monday
 "Wider rollers so the ball doesn't slip."
 Mentor: approved by Ms. Rivera
 Mechanical lead: not yet
 Changed: new in the robot, 44 parts, 1 motor
          (the robot now uses 7 of 8 motors)
 Checks:  Starting size: fits, 3 mm spare
          Attached: fails, 2 screws not attached
 [Compare in the robot]  [Approve]  [Ask for changes]
```

- **Rows:** subsystem and version, who asked, what kind and how far, when. The rows list always shows at least 3 rows. The strip below it scrolls on its own, and its three buttons stay pinned at its bottom. [Call]
- **The note shows in 2 lines**, with [Show the whole note] when longer. [Call]
- **"Changed"** is the saving design's worked-out "what changed": sizes ("roller gap 40 to 52 mm"), parts added and removed, and the new overall size, between the version in the robot and the asked one. [Call]
- **Checks** list each one in words ("fits", "fails"), passed ones folded into "4 more pass" when there is little room. [Check again] is next to them for approvers. [Call]
- **[Compare in the robot]** closes the list and shows before and after in place, with a bar: "Comparing Intake v14 and v15 in Robot 2027. [Back to Robot requests] [Approve] [Ask for changes]". So the approver can decide from the 3D view. [Call]
- **[Approve]** opens a small box with an optional note (needed when a check fails), and [Approve] again. Then "Approved. Robot 2027 is now v8." and, while the STEP is made, "Making the robot STEP: 3 of 7 subsystems". A screen reader hears the start and the end, not every step. [Call]
- **[Ask for changes]** opens a box with the note, which may not be empty: "Say what to change, so Sam knows what to do." [Call]
- **Your own requests** have no Approve: "You asked for this. Someone else approves it." [Call]
- **The count in the top bar** is sent by the server over the connection the app already has. It changes a number, never a design, so it is not "updating by itself". Without that connection it is checked when the app opens, after a reconnect, and when Robot requests is opened, like the saving design's checks. [Call]
- **Keyboard:** Left and Right move between the tabs, Up and Down by request, Tab to the strip's buttons, Escape closes. **Screen reader:** the picked row is marked as selected. Each row reads in full: "Intake v15, asked by Sam Lee Monday, new subsystem, 1 of 2 approvals". [Call]

### 7.4 When the answer is no: "Changes asked"

[Call, Vlad said "idk"]

- **The reviewer must write a short note** saying what to change.
- **The request is closed as "Changes asked"**, with the note. An approval that was already given for it stays in the record; the next request starts again from 0. [Call]
- **The builder sees it in three places:** the version's row in History ("shared · changes asked"), Robot requests under "Mine", and a notice when they open the project. The notice is a bar across the top of the 3D view, like the "Looking at v19" bar of the 2026-12-18 design, 631 pixels wide: [Call]

```
 ! Ms. Rivera asked for changes to Intake v15:
   "Move the motor 10 mm lower so it clears the drivetrain."
   [Open the request]  [Ask the assistant to fix it]  [Hide]
```

- **The note shows in at most 3 lines** in the bar; [Open the request] shows the whole note. [Call]
- **[Open the request]** opens Robot requests at that request, with its note and checks.
- **[Ask the assistant to fix it]** opens the newest version on that branch and puts the note into the message box, ready to edit, not sent: "Ms. Rivera asked for changes to v15: Move the motor 10 mm lower so it clears the drivetrain." Sending stays a press, as every AI request is. If the open version is newer than v15, a line above the box says "You're on v17, made after v15." [Call]
- If the person's AI is off, that button is not available and says why: "The AI is off for you. Ask a mentor." [Call]
- **[Hide]** hides the bar on this laptop. Nothing is sent. The note stays in History and Robot requests. A new request for that subsystem also hides it. [Call]
- **The builder can make a new version and ask again,** or use the assistant. The new request says "Asked again after changes" and links the earlier one, so the reviewer sees both notes. [Call]
- **Screen reader:** when the bar appears, a polite status line says only "Ms. Rivera asked for changes to Intake v15". The bar is reached with the keyboard like the saving design's offers. [Call]
- Nothing is deleted.

## 8. The AI switch and FTC CAD's share

- **The AI switch moves from each laptop key to each person.** [Call] It replaces the saving design's "switch per laptop key". All of a person's laptops follow it.
- **It is off for every new person.** [Call, as in the saving design]
- **Switching it on for someone other than Vlad is done only on the Jetson,** with `sudo ftccad-server ai NAME on`. [Call] Reason: the AI runs on Vlad's own Claude and ChatGPT plans. The main design found that their rules may not allow other people's requests through one person's plan, and that the AI stays single-user unless teammates bring their own logins. So turning it on is Vlad's own choice, made with that in front of them. The command first asks: "The AI runs on Vlad's Claude and ChatGPT plans. Their rules may not allow other people's requests (main design, section 3). Switch it on for Sam Lee? [y/N]". This narrows what was asked ("the mentor turns the AI on or off per person"): a mentor in the app can switch it off for anyone but the owner, and see it for everyone. section 13, 1.
- **A person with the AI off** can do everything else of their position. The assistant panel says: "The AI is off for you. A mentor can tell you why." [Call] They can't attach files (2026-12-18 design), start jobs, or use "Ask the assistant to fix it". The server refuses their jobs also when a laptop asks it directly, as the saving design's done-means asks.
- **FTC CAD's share stays one per plan, for the whole team.** [2026-12-18 design: a share per person is not the goal] Everyone's jobs count toward it. When it is used up, a job from anyone is refused with the same words. Only the Jetson changes it (`limit`); a mentor can't. [Call]
- **The queue stays two jobs at a time for the whole team.** [Main design]
- Approving, Compare and the checks use no AI and no share.

## 9. Order

This needs Share and the robot list (stages 2 and 3 of the saving design). Some of it can come earlier. [Call]

1. **Can come now, before Share:**
   - the name at first start (6.1)
   - people, invites, codes, `join`, the rate limit, the Jetson commands, `add-laptop` moving to invites (sections 4 and 5)
   - the Team screen (6.4)
   - the AI switch per person (section 8). It replaces the per-key switch the saving design put in stage 2, so it is built once.
   - the person's name next to the laptop, wherever versions are listed.
   With only today's Keep, a position decides who may keep to the Jetson; the rest of the table in 4.2 applies as each part arrives.
2. **With Share (stage 2):** the rights for Share, branches and Send (4.2); "No position yet" keeping on the laptop only.
3. **With the robot list (stage 3):** entry IDs, requests, the request form, Robot requests, approving, "Changes asked", and the robot's main line locked to approvals (section 7).

Each part gets its own plan once Vlad has approved this document.

## 10. What this changes in the other designs

**Saving and sharing (2026-12-17)**
- **Section 10 is replaced** by this document. "No accounts, laptop names, any laptop with a key can keep, share and get every project, an AI switch per laptop key" becomes: people with positions and no passwords; History shows person and laptop; what a laptop can do depends on its person's position; an AI switch per person. Vendor files still go to every laptop of the team, and everyone invited is the team.
- Section 8: "A newer version is offered, never taken" stays; taking it is now a request and an approval. Each entry gets a permanent ID. A robot's main line gets new versions only through approval, made by the server; the combined STEP follows from a laptop. "The robot keeps Intake v14 after v15 is shared, until Vlad accepts v15" becomes "until a request for v15 is approved".
- Section 13, done means: "A laptop is wiped, gets a new key" now means "joins again with a new code".

**Usage share, helpers and version tree (2026-12-18)**
- The tree's rows can show "waiting", "in the robot" and "changes asked" after "shared". The screen-reader text of a row says it too.
- "Only laptops that may use the AI can attach" becomes "only people whose AI is on".

**Main design**
- Section 2, non-goals: "accounts for teammates" becomes "accounts with passwords". Teammates are people with positions.
- Section 3, logins: the AI stays single-user unless Vlad switches it on for someone on the Jetson.
- Section 7, pairing: "added once with a short code shown on the Jetson" becomes "a code from a mentor's invite, or from `invite` on the Jetson". The laptop makes its own key.
- Section 10, stage 4: the "pairing screen" comes earlier, as the join dialog and the Team screen.

**The app today**
- Settings loses "This laptop's key" and its help text with `add-laptop`. It gets [Join with a code].

## 11. Done means

**People and codes**
- A fresh laptop asks for a name first, then joins with a code typed by hand. The person never sees a key; the key is in the Credential Manager, and the server has only its SHA-256.
- A code works once. A second try with it says "already used". After 24 hours, after Cancel, or after the laptop that made it was removed, it gives no key and says so.
- A join cut off after the server stored it, and sent again, gives the same answer and one laptop, not two.
- Codes typed with small letters, spaces, O for 0 and no dashes still work.
- 5 wrong codes from one laptop make it wait, also after a server restart. A right code from another laptop still works meanwhile.
- The `join` route is the only one that answers without a key, and only to a POST of at most 1 KB. The code appears in no log line (checked in the logs of a test run).
- A mentor's Team screen shows no key and no code of anyone else's. A mentor can't make a code for the owner's laptops, or for anyone whose AI is on.
- Removing a person: their laptops get 401 on the next request, and an open connection closes within 30 seconds.
- `add-laptop` prints the sentence about codes and makes no key.
- After the update, every laptop that worked before still works, as Vlad's, and `people` shows them.
- A typed name gives no rights: a laptop that joined as Builder and calls itself "Ms. Rivera" at first start can't approve, also when it talks to the server directly.

**Positions**
- Each right in the table of 4.2 is tried for each position, through the app and straight on the server. Every refusal is the server's, with a sentence.
- The last mentor can't remove themselves or change their own position in the app.
- A position change reaches an open app within 30 seconds, without a restart.

**Approving**
- A builder asks for Intake v15 with a note. The robot list is unchanged until an approval.
- A new subsystem with only a mentor's approval is not in the robot. After a mechanical lead approves, it is, as exactly the asked version with its fingerprint, in a new robot version; then the approver's laptop adds the combined STEP.
- Nobody can approve their own request, also through the server.
- Keep, Go back and sending a laptop-only save on a robot's main line are refused by the server.
- "Ask for changes" without a note is refused. With a note, the builder sees it in History, in Robot requests and as a bar, and "Ask the assistant to fix it" puts the note into the box, unsent.
- Two approvals of different entries of the same robot at once: both changes are in, in two robot versions. Two of the same entry: the second is refused with "Look again".
- An approval cut off and tried again: never two robot versions, never a request marked "Approved" without its robot version.
- No route deletes a request, note or approval.

**Screens**
- At 1366 x 768 and 150 %, light and dark: the name prompt, both invite dialogs, the join dialog, the Team screen with 15 people, the request form, Robot requests with a 500-character note, and the "Changes asked" bar show their buttons without cutting anything; what is long scrolls or folds as described. All of it works by keyboard alone; moving through the position choices changes nothing. A screen reader reads every row in full, the code one character at a time, and the reason of every control that isn't available.

**AI**
- A person with the AI off can't start a job, also directly on the server. A mentor in the app can switch it off and can't switch it on. `ai NAME on` asks first.
- Two people's jobs count toward the one share, and a refused job says the same for both.

## 12. Left to the builder

Tables and routes (people, the laptops' person, invites and codes, requests, approvals, the team's change list, the rate-limit counts) and the layout upgrade step, which must add a person to every laptop without breaking the versions and jobs that point at laptops; how an open app learns about a position change or a removed laptop within 30 seconds; how the combined STEP is made and sent after an approval and continues after a break; how "what changed" and the checks are stored with a request; the Tauri side of joining (it replaces `save_server`'s key); exact screen layout (with mock-ups shown to Vlad first, as before); and the README's new steps for adding people.

## 13. Answered by Vlad

Answered by Vlad on 2026-12-19: every [Call] below stands as written. [Vlad]

1. **Who may switch the AI on for someone else?** It runs on your Claude and ChatGPT plans, and the main design found their rules may not allow other people's requests through them. [Call: only you, on the Jetson, after a warning. Mentors can switch it off in the app.]
2. **For a new subsystem, may a second mentor stand in for the mechanical lead?** [Call: yes. Two different people, one a mentor, the other a mechanical lead or a second mentor.]
3. **May someone approve their own request?** On a small team the only lead may be the one asking. [Call: no. The request waits and says which position is missing.]
4. **What is your own position?** [Call: Mentor, as the owner, until you change it with `sudo ftccad-server role "Vlad" ...`.]
5. **How do teammates get onto Tailscale?** A code only works on a laptop that already reaches the Jetson, and that step is yours. [Call: you add each person in Tailscale, outside FTC CAD, before the mentor makes their invite.]
6. **What needs two approvals?** [Call: only a subsystem that isn't in the robot yet. A second copy of one that is, taking one out, and moving one need one.]
7. **May an approver approve a design that fails a check?** [Call: yes, with a note saying why it is fine.]
