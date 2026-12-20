import { type SubmitEvent, useEffect, useId, useRef, useState } from "react";
import { Icon } from "./Icons";
import { PendingButton } from "./PendingButton";
import {
  type NewCode,
  POSITION_HELP,
  POSITION_WORDS,
  type Position,
  dayTime,
  inviteMessage,
  normalizeCode,
  showCode,
  spokenCode,
} from "../lib/team";

/** Never "No position yet": the server refuses such an invite. Builder is picked first. */
const INVITE_POSITIONS: readonly Position[] = ["builder", "lead", "mentor"];
/** How long "Copied" stays. */
export const COPIED_MS = 2000;

/** "Only Ms. Rivera can switch it on.": the owner, from the team list, or "the owner" if not known. */
export const onlyOwnerSwitchesOn = (owner: string | null | undefined) => `Only ${owner || "the owner"} can switch it on.`;

/** "Sam" for "Sam Lee". A title stays with the name: "Ms. Rivera", not "Ms.". */
export function firstName(name: string): string {
  const words = name.trim().split(/\s+/);
  return words.length > 1 && words[0].endsWith(".") ? words.join(" ") : words[0];
}

/**
 * A name as the server's people.name_key compares names, near enough: composed (NFC), without control
 * or format characters, one space between words, without capitals.
 */
const nameKey = (name: string) =>
  name
    .normalize("NFC")
    .replace(/\s+/g, " ") // a tab or a line break is a space first, as on the server
    .replace(/[\p{Cc}\p{Cf}]/gu, "")
    .replace(/\s+/g, " ")
    .trim()
    .toLocaleLowerCase();

/** Inviting someone already on the team: their next laptop gets a code from their row, not an invite. */
export const alreadyOnTeam = (name: string) =>
  `${name} is already on the team. For another laptop of theirs, pick ${name} in the list and press New code for another laptop. For a different person, add a last name or an initial.`;

interface Props {
  /** The team's server, as `shownAddress` writes it. */
  address: string;
  /** The names on the team, to say who a refused name belongs to, in the team's spelling. */
  people?: readonly string[];
  /** The owner's name, who alone switches the AI on. `null`: not known. */
  owner?: string | null;
  /** The code, or the server's sentence. Not needed with `made`. */
  onInvite?: (name: string, position: Position) => Promise<NewCode | string>;
  /** A code that the Team screen already made: the dialog shows it, under this title. */
  made?: { code: NewCode; title: string };
  /** Also when the dialog is closed before Done: the invite waits in the Team list. */
  onClose: () => void;
}

/**
 * Invite someone, then the code, which is shown this once. It is never written to a log; only Copy
 * invite message puts it on the clipboard.
 */
export function InviteDialog({ address, people = [], owner = null, onInvite, made, onClose }: Props) {
  const dialog = useRef<HTMLDialogElement>(null);
  const field = useRef<HTMLInputElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const id = useId();
  const [name, setName] = useState("");
  const [position, setPosition] = useState<Position>("builder");
  const [code, setCode] = useState<NewCode | null>(made?.code ?? null);
  const [problem, setProblem] = useState<string | null>(null);
  const [isBusy, setIsBusy] = useState(false);
  const busy = useRef(false);
  const [copied, setCopied] = useState<string | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined);

  useEffect(() => {
    if (!dialog.current!.open) dialog.current!.showModal();
    (made ? heading : field).current?.focus();
    return () => clearTimeout(timer.current);
  }, []);

  async function make(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault();
    if (code || busy.current || !onInvite) return;
    busy.current = true;
    setIsBusy(true);
    const answer = await onInvite(name, position);
    busy.current = false;
    setIsBusy(false);
    if (typeof answer === "string") {
      // The server refuses a name already on the team; that person's next laptop gets another code.
      const taken = people.find((person) => nameKey(person) === nameKey(name));
      return setProblem(taken === undefined ? answer : alreadyOnTeam(taken));
    }
    setProblem(null);
    setCode(answer);
    requestAnimationFrame(() => heading.current?.focus());
  }

  async function copy(made: NewCode) {
    clearTimeout(timer.current);
    try {
      await navigator.clipboard.writeText(inviteMessage(made.name, address, made.code, Date.parse(made.expiresAt), Date.now()));
      setCopied("Copied");
    } catch {
      setCopied("Can't copy here. Write the code down instead.");
    }
    timer.current = setTimeout(() => setCopied(null), COPIED_MS);
  }

  let title;
  let middle;
  let buttons;
  if (code) {
    const normalized = normalizeCode(code.code) ?? code.code;
    title = made?.title ?? `Invite for ${code.name}`;
    middle = (
      <>
        <p>{POSITION_WORDS[code.position]}</p>
        <dl className="code-facts">
          <dt>Code</dt>
          <dd>
            {/* Read one character at a time. */}
            <span className="code-shown" role="img" aria-label={spokenCode(normalized)}>
              {showCode(normalized)}
            </span>
          </dd>
          <dt>Server address</dt>
          <dd>{address}</dd>
        </dl>
        <p>It works once, until {dayTime(Date.parse(code.expiresAt), Date.now())}.</p>
        <p>{firstName(code.name)} opens FTC CAD and picks "Join with a code".</p>
        <p>This code won't be shown again.</p>
      </>
    );
    buttons = (
      <>
        <button type="button" className="copy" onClick={() => void copy(code)}>
          <Icon name="copy" />Copy invite message
        </button>
        <p className="quiet" role="status">
          {copied}
        </p>
        <button type="button" className="primary" onClick={() => dialog.current!.close()}>
          Done
        </button>
      </>
    );
  } else {
    const who = name.trim() ? `${firstName(name)}'s` : "Their";
    title = "Invite someone";
    middle = (
      <>
        <label className="field">
          Name
          <input ref={field} value={name} onChange={(event) => setName(event.target.value)} autoComplete="off" spellCheck={false} />
        </label>
        <fieldset className="choices">
          <legend>Position</legend>
          {INVITE_POSITIONS.map((choice) => (
            <div className="choice" key={choice}>
              <input
                type="radio"
                id={`${id}-${choice}`}
                name={`${id}-position`}
                value={choice}
                checked={position === choice}
                onChange={() => setPosition(choice)}
                aria-describedby={`${id}-${choice}-help`}
              />
              <label htmlFor={`${id}-${choice}`}>{POSITION_WORDS[choice]}</label>
              <span className="help" id={`${id}-${choice}-help`}>
                {POSITION_HELP[choice]}
              </span>
            </div>
          ))}
        </fieldset>
        <p>The AI starts off. {onlyOwnerSwitchesOn(owner)}</p>
        <p>{who} laptop must be on Tailscale first. Vlad sets that up.</p>
        {problem !== null && (
          <p className="problem" role="alert">
            {problem}
          </p>
        )}
      </>
    );
    buttons = (
      <>
        <button type="button" onClick={() => dialog.current!.close()}>
          Cancel
        </button>
        <PendingButton type="submit" className="primary" pending={isBusy}>
          <Icon name="key" />{isBusy ? "Making a code…" : "Make the code"}
        </PendingButton>
      </>
    );
  }

  return (
    <dialog className="dialog" ref={dialog} aria-labelledby={`${id}-title`} onClose={onClose}>
      {/* So that Enter in Name makes the code. */}
      <form onSubmit={(event) => void make(event)} noValidate>
        <h2 id={`${id}-title`} ref={heading} tabIndex={-1}>
          <Icon name={code ? "key" : "invite"} size={21} />{title}
        </h2>
        <div className="scroll">{middle}</div>
        <div className="buttons">{buttons}</div>
      </form>
    </dialog>
  );
}
