import { type KeyboardEvent, useEffect, useLayoutEffect, useRef, useState } from "react";
import { type Member, type NewCode, OWNER_ON_JETSON, POSITION_WORDS, dayTime, memberRow, seenText } from "../lib/team";
import type { Workspace, WorkspaceState } from "../state/workspace";
import { InviteDialog, firstName, onlyOwnerSwitchesOn } from "./InviteDialog";
import { shownAddress } from "./JoinDialog";
import { AiOff, ChangePosition, Laptops, RemovePerson, Rename, WhatChanged, isOwn } from "./TeamDialogs";
import { useMinutes } from "./useMinutes";
import { Icon, type IconName } from "./Icons";
import { PendingButton } from "./PendingButton";

/** What the Team screen asks of the workspace. Each change gives the server's sentence, or `null`. */
export type TeamActions = Pick<
  Workspace,
  "refreshTeam" | "changes" | "invite" | "newCode" | "cancelCode" | "setPosition" | "rename" | "aiOff" | "removePerson" | "removeLaptop"
>;

interface Props {
  state: Pick<WorkspaceState, "url" | "hasKey" | "me" | "team">;
  actions: TeamActions;
  /** The focus goes back to where it was when the screen opened. */
  onClose: () => void;
}

/** The server's own sentences, for what it would refuse. */
const NEEDS_A_MENTOR = "The team needs at least one mentor.";
const OWN_NAME = "Ask a mentor or the Jetson to change your name.";
const onlyThemselves = (name: string) => `Only ${name} or the Jetson can make a code for another laptop of ${name}.`;

/** A step over the Team screen. Those about a person keep its id, so that they follow the list. */
type Open =
  | { kind: "position" | "laptops" | "remove" | "rename" | "ai"; id: string }
  | { kind: "changes" | "invite" }
  | { kind: "code"; code: NewCode; title: string };

/** The strip's own presses. */
type Press = "cancel" | "code";

const actionIcons: Record<string, IconName> = {
  "team-code": "key",
  "team-rename": "edit",
  "team-position": "person",
  "team-laptops": "laptop",
  "team-remove": "trash",
  "team-cancel": "close",
};

/** Where a person stands, at the end of their row: when seen, or their invite. */
function standing(member: Member, now: number): string {
  const hasNoLaptop = (member.laptops ?? []).length === 0;
  if (hasNoLaptop && member.code) return "invite waiting";
  if (hasNoLaptop && member.ranOut) return "invite ran out";
  return seenText(member.seenAt ?? null, now);
}

/** "Monday", "10:05", "now", for the list of laptops. */
const when = (seenAt: string | null, now: number) => seenText(seenAt, now).replace(/^seen /, "");

/**
 * The team, over the 3D view. Everyone sees names and positions; mentors also see the AI, the laptops
 * and the invites, and change them. The server checks every change; what it would refuse is greyed
 * out here with its sentence.
 */
export function TeamScreen({ state, actions, onClose }: Props) {
  const { url, hasKey, me, team } = state;
  const dialog = useRef<HTMLDialogElement>(null);
  const opener = useRef<Element | null>(null);
  const [pickedId, setPickedId] = useState<string | null>(null);
  /** The row of the picked person, so that a person who leaves the list leaves the next one picked. */
  const pickedAt = useRef(0);
  const [open, setOpen] = useState<Open | null>(null);
  const [said, setSaid] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [pressed, setPressed] = useState<Press | null>(null);
  const busy = useRef(false);
  /** Where the focus goes after this render, by id. */
  const focusTo = useRef<string | null>(null);
  /** The last refusal in the open step. */
  const stepRefusal = useRef<string | null>(null);
  /** The focus starts on the picked person, once the list is there. */
  const startsOnList = useRef(true);
  const [isAsked, setIsAsked] = useState(false);
  const now = useMinutes(team);

  // A position taken away counts at once, before the list comes again.
  const isMentor = !!team?.isMentor && (me === null || me.position === "mentor");
  const people = (team?.people ?? []).map((member) =>
    isMentor ? member : { id: member.id, name: member.name, position: member.position, isOwner: member.isOwner },
  );
  /** Only the owner switches the AI on, on the Jetson. */
  const owner = people.find(({ isOwner }) => isOwner)?.name ?? null;
  const found = people.findIndex(({ id }) => id === pickedId);
  const index = found >= 0 ? found : Math.min(pickedAt.current, people.length - 1);
  const picked: Member | null = people[index] ?? null;
  if (found >= 0) pickedAt.current = found;
  const rowId = (member: Member) => `team-row-${member.id}`;
  // The picked person left the list: the one now in their place is picked, and gets the focus, so that
  // no button of the strip is pressed for someone else by mistake.
  if (pickedId !== null && found < 0 && picked) {
    setPickedId(picked.id);
    focusTo.current = rowId(picked);
  }

  useLayoutEffect(() => {
    opener.current ??= document.activeElement; // React's strict mode runs this twice
    if (!dialog.current!.open) dialog.current!.showModal();
    // Whatever went before, the screen shows the team as it is now.
    void actions.refreshTeam().finally(() => setIsAsked(true));
  }, []);

  // After each change: the focus goes where it was sent, or back to the picked person if it was lost.
  useEffect(() => {
    const box = dialog.current;
    if (!box?.open || open) return;
    if (startsOnList.current && picked) {
      startsOnList.current = false;
      focusTo.current ??= rowId(picked);
    }
    const wanted = focusTo.current && document.getElementById(focusTo.current);
    focusTo.current = null;
    if (wanted && box.contains(wanted)) return wanted.focus();
    const active = document.activeElement;
    if (picked && (active === box || active === document.body || !box.contains(active))) {
      document.getElementById(rowId(picked))?.focus();
    }
  });

  // A step about someone who is no longer on the team, or no longer to be changed, ends.
  if (open && (!isMentor || ("id" in open && !people.some(({ id }) => id === open.id)))) {
    setOpen(null);
    // The step's last refusal said why; it stays said when the step goes.
    if (stepRefusal.current !== null) setProblem(stepRefusal.current);
    stepRefusal.current = null;
  }

  function pick(member: Member) {
    if (member.id !== picked?.id) setProblem(null); // it was about the one picked before
    setPickedId(member.id);
    focusTo.current = rowId(member);
  }

  function move(event: KeyboardEvent) {
    const to = { ArrowDown: index + 1, ArrowUp: index - 1, Home: 0, End: people.length - 1 }[event.key];
    if (to === undefined) return;
    event.preventDefault();
    const member = people[Math.max(0, Math.min(people.length - 1, to))];
    if (member) pick(member);
  }

  /** Ends a step; the focus goes back to the button that opened it. */
  function end(focusOn: string, message?: string) {
    setOpen(null);
    stepRefusal.current = null;
    focusTo.current = focusOn;
    if (message) say(message);
  }

  function say(message: string) {
    setProblem(null);
    setSaid(message);
  }

  /** One press at a time. A sentence that comes back is shown. */
  async function press<T>(which: Press, work: () => Promise<T | string | null>, then: (result: T | null) => void) {
    if (busy.current) return;
    busy.current = true;
    setPressed(which);
    const result = await work();
    busy.current = false;
    setPressed(null);
    if (typeof result === "string") {
      setSaid(null);
      return setProblem(result);
    }
    setProblem(null);
    then(result);
  }

  const person = (id: string) => people.find((member) => member.id === id)!;
  /** A step's request; a refusal is kept, see above. */
  const asked = async (work: Promise<string | null>) => (stepRefusal.current = await work);
  let step = null;
  if (open?.kind === "position") {
    step = (
      <ChangePosition
        person={person(open.id)}
        onChange={(position) => asked(actions.setPosition(open.id, position))}
        onDone={(message) => end("team-position", message)}
        onClose={() => end("team-position")}
      />
    );
  } else if (open?.kind === "laptops") {
    step = (
      <Laptops
        person={person(open.id)}
        thisLaptop={me?.laptopId}
        onRemove={(laptopId) => asked(actions.removeLaptop(laptopId))}
        onClose={() => end("team-laptops")}
      />
    );
  } else if (open?.kind === "remove") {
    step = (
      <RemovePerson
        person={person(open.id)}
        isMe={open.id === me?.personId}
        onRemove={() => asked(actions.removePerson(open.id))}
        onDone={(message) => end("", message)} // the next person is picked, and gets the focus
        onClose={() => end("team-remove")}
      />
    );
  } else if (open?.kind === "ai") {
    step = (
      <AiOff
        person={person(open.id)}
        owner={owner}
        onSwitchOff={() => asked(actions.aiOff(open.id))}
        onDone={(message) => end("team-ai", message)}
        onClose={() => end("team-ai-off")}
      />
    );
  } else if (open?.kind === "rename") {
    step = (
      <Rename
        person={person(open.id)}
        onRename={(name) => asked(actions.rename(open.id, name))}
        onDone={(message) => end("team-rename", message)}
        onClose={() => end("team-rename")}
      />
    );
  } else if (open?.kind === "changes") {
    step = <WhatChanged load={() => actions.changes()} onClose={() => end("team-changes")} />;
  } else if (open?.kind === "invite") {
    step = (
      <InviteDialog
        address={shownAddress(url)}
        people={people.map(({ name }) => name)}
        owner={owner}
        onInvite={(name, position) => actions.invite(name, position)}
        onClose={() => end("team-invite")}
      />
    );
  } else if (open?.kind === "code") {
    step = <InviteDialog address={shownAddress(url)} made={open} onClose={() => end("team-code")} />;
  }

  let empty = null;
  if (!hasKey) empty = "Join with a code to see your team.";
  else if (!team) empty = isAsked ? "The team's server can't be reached right now." : "Getting the team…";

  return (
    <dialog
      className="team"
      ref={dialog}
      aria-labelledby="team-title"
      onClose={(event) => {
        if (!isOwn(event)) return;
        (opener.current as HTMLElement | null)?.focus?.();
        onClose();
      }}
    >
      <div className="head">
        <h2 id="team-title"><Icon name="team" size={21} />Team</h2>
        {/* Always there, so that screen readers read out what comes into it. */}
        <p className="quiet" role="status">
          {said}
        </p>
        {isMentor && (
          <>
            <button type="button" id="team-changes" onClick={() => setOpen({ kind: "changes" })}>
              <Icon name="history" />What changed
            </button>
            <button type="button" className="primary" id="team-invite" onClick={() => setOpen({ kind: "invite" })}>
              <Icon name="invite" />Invite someone
            </button>
          </>
        )}
        <button type="button" className="tool close" aria-label="Close" title="Close" onClick={() => dialog.current!.close()}>
          <Icon name="close" size={18} />
        </button>
      </div>
      {!isMentor && team && <p className="who-approves">Mentors and mechanical leads approve what goes into the robot.</p>}
      {empty !== null && <p className="quiet">{empty}</p>}
      {people.length > 0 && (
        <div className={isMentor ? "people" : "people names-only"} role="listbox" aria-labelledby="team-title" onKeyDown={move}>
          {people.map((member) => (
            <div
              key={member.id}
              id={rowId(member)}
              role="option"
              aria-selected={member.id === picked?.id}
              aria-label={memberRow(member, now)}
              tabIndex={member.id === picked?.id ? 0 : -1}
              onClick={() => pick(member)}
            >
              <span className="member">
                <Icon name={member.id === picked?.id ? "check" : "person"} />
                {member.isOwner ? `${member.name} (owner)` : member.name}
              </span>
              <span>{POSITION_WORDS[member.position]}</span>
              {isMentor && (
                <>
                  <span className={member.ai ? "ai-on" : "ai-off"}>{member.ai ? "AI on" : "AI off"}</span>
                  <span className="standing">
                    {!(member.laptops ?? []).length && (member.code || member.ranOut) &&
                      <Icon name={member.code ? "mail" : "clock"} size={14} />}
                    {standing(member, now)}
                  </span>
                </>
              )}
            </div>
          ))}
        </div>
      )}
      {isMentor && picked && me && (
        <Strip
          owner={owner}
          member={picked}
          me={me.personId}
          mentors={people.filter(({ position }) => position === "mentor").length}
          now={now}
          pressed={pressed}
          onOpen={(kind) => setOpen({ kind, id: picked.id })}
          onAiOff={() => setOpen({ kind: "ai", id: picked.id })}
          onCancelInvite={() =>
            void press("cancel", () => actions.cancelCode(picked.id), () => say(`The invite for ${picked.name} is cancelled.`))
          }
          onNewCode={() =>
            void press("code", () => actions.newCode(picked.id), (code) => {
              const isInvite = (picked.laptops ?? []).length === 0;
              const title = isInvite ? `Invite for ${picked.name}` : `Code for another laptop of ${picked.name}`;
              setOpen({ kind: "code", code: code!, title });
            })
          }
        />
      )}
      {problem !== null && (
        <p className="problem" role="alert">
          {problem}
        </p>
      )}
      {step}
    </dialog>
  );
}

/** The picked person, for a mentor: what can be changed, and why not where the server would refuse. */
function Strip({
  member,
  owner,
  me,
  mentors,
  now,
  pressed,
  onOpen,
  onAiOff,
  onCancelInvite,
  onNewCode,
}: {
  member: Member;
  /** The owner's name, or `null`. */
  owner: string | null;
  /** This laptop's person. */
  me: string;
  mentors: number;
  now: number;
  pressed: Press | null;
  onOpen: (kind: "position" | "laptops" | "remove" | "rename") => void;
  onAiOff: () => void;
  onCancelInvite: () => void;
  onNewCode: () => void;
}) {
  const { name, isOwner } = member;
  const laptops = member.laptops ?? [];
  const isLastMentor = member.position === "mentor" && mentors <= 1;
  const isMe = member.id === me;
  // Each reason is said once, below the buttons that it greys out.
  const reasons: string[] = [];
  /** A button, greyed out with its reason if the server would refuse it, or while it works. */
  const button = (id: string, label: string, onClick: () => void, reason: string | null = null, isBusy = false) => {
    if (reason !== null && !reasons.includes(reason)) reasons.push(reason);
    const describedBy = reason === null ? undefined : reason === OWNER_ON_JETSON ? "team-owner" : `team-why-${reasons.indexOf(reason)}`;
    return (
      <PendingButton
        type="button"
        id={id}
        pending={isBusy}
        aria-disabled={reason !== null || undefined}
        aria-describedby={describedBy}
        onClick={() => reason === null && onClick()}
      >
        {reason ? <Icon name="lock" size={15} /> : actionIcons[id] && <Icon name={actionIcons[id]} size={15} />}
        {label}
      </PendingButton>
    );
  };
  const codeButton = (label: string) =>
    button("team-code", pressed === "code" ? "Making a code…" : label, onNewCode, !isMe && member.ai ? onlyThemselves(name) : null, pressed === "code");
  const renameButton = () => button("team-rename", "Rename...", () => onOpen("rename"), isMe ? OWN_NAME : null);

  const changeButton = button(
    "team-position",
    "Change position...",
    () => onOpen("position"),
    isOwner ? OWNER_ON_JETSON : isLastMentor ? NEEDS_A_MENTOR : null,
  );

  let ai;
  if (isOwner) {
    ai = (
      <p id="team-ai" tabIndex={-1}>
        AI: {member.ai ? "on" : "off"}. The owner's AI is set on the Jetson.
      </p>
    );
  } else if (member.ai) {
    ai = (
      <>
        <p id="team-ai" tabIndex={-1}>
          AI: on
        </p>
        {button("team-ai-off", "Switch off", onAiOff)}
      </>
    );
  } else {
    ai = (
      <p id="team-ai" tabIndex={-1}>
        AI: off. {onlyOwnerSwitchesOn(owner)}
      </p>
    );
  }

  let laptopLine;
  let buttons = null;
  if (laptops.length > 0) {
    const list = laptops.map(({ name, seenAt }) => `${name} (${when(seenAt, now)})`).join(", ");
    laptopLine = `${laptops.length} ${laptops.length === 1 ? "laptop" : "laptops"}: ${list}`;
    if (!isOwner) {
      buttons = (
        <>
          {button("team-laptops", "Laptops...", () => onOpen("laptops"))}
          {codeButton("New code for another laptop")}
          {renameButton()}
        </>
      );
    }
  } else if (member.code) {
    laptopLine = `Runs out ${dayTime(Date.parse(member.code.expiresAt), now)}`;
    if (!isOwner) {
      buttons = (
        <>
          {button("team-cancel", pressed === "cancel" ? "Cancelling…" : "Cancel invite", onCancelInvite, null, pressed === "cancel")}
          {renameButton()}
        </>
      );
    }
  } else {
    laptopLine = member.ranOut ? "No laptop yet. The invite ran out." : "No laptops.";
    if (!isOwner) {
      buttons = (
        <>
          {codeButton("New code")}
          {renameButton()}
        </>
      );
    }
  }

  return (
    <section className="picked" aria-labelledby="team-picked">
      <h3 id="team-picked">
        {isOwner ? `${name} (owner)` : name} · {POSITION_WORDS[member.position]}
      </h3>
      <div className="team-line">
        {changeButton}
        {ai}
      </div>
      <p className="devices"><Icon name={laptops.length ? "laptop" : "mail"} />{laptopLine}</p>
      {isOwner ? (
        <p id="team-owner">{OWNER_ON_JETSON}</p>
      ) : (
        <>
          <div className="team-line">{buttons}</div>
          <div className="team-line">
            {button("team-remove", `Remove ${firstName(name)} from the team`, () => onOpen("remove"), isLastMentor ? NEEDS_A_MENTOR : null)}
          </div>
        </>
      )}
      {reasons
        .filter((reason) => reason !== OWNER_ON_JETSON)
        .map((reason) => (
          <p className="quiet" id={`team-why-${reasons.indexOf(reason)}`} key={reason}>
            {reason}
          </p>
        ))}
    </section>
  );
}
