import { type ReactNode, type RefObject, type SyntheticEvent, useEffect, useId, useRef, useState } from "react";
import { type Member, POSITIONS, POSITION_HELP, POSITION_WORDS, type Position, dayTime, seenText } from "../lib/team";
import { firstName } from "./InviteDialog";
import { Icon, type IconName } from "./Icons";
import { PendingButton } from "./PendingButton";

/**
 * React passes a dialog's close event on to the dialogs around it, which the browser doesn't: only
 * the dialog's own close counts.
 */
export const isOwn = (event: SyntheticEvent) => event.target === event.currentTarget;

/** One at a time: a press while it works does nothing. */
function useOnce(): [boolean, <T>(work: () => Promise<T>) => Promise<T | undefined>] {
  const [isBusy, setIsBusy] = useState(false);
  const busy = useRef(false);
  async function once<T>(work: () => Promise<T>): Promise<T | undefined> {
    if (busy.current) return undefined;
    busy.current = true;
    setIsBusy(true);
    try {
      return await work();
    } finally {
      busy.current = false;
      setIsBusy(false);
    }
  }
  return [isBusy, once];
}

interface StepProps {
  title: string;
  icon: IconName;
  /** Where the focus starts. */
  focus: RefObject<HTMLElement | null>;
  /** Escape, Cancel, or the step is over. */
  onClose: () => void;
  children?: ReactNode;
  buttons: ReactNode;
  problem?: string | null;
  /** The ids of what a screen reader reads with the title, such as a warning: the focus starts on a button. */
  describedBy?: string;
}

/**
 * A 440 px dialog over the Team screen. Escape closes only this step, the one on top, as its Cancel
 * does; the Team screen stays.
 */
export function Step({ title, icon, focus, onClose, children, buttons, problem, describedBy }: StepProps) {
  const dialog = useRef<HTMLDialogElement>(null);
  const id = useId();
  useEffect(() => {
    if (!dialog.current!.open) dialog.current!.showModal();
    focus.current?.focus();
  }, []);
  return (
    <dialog
      className="dialog"
      ref={dialog}
      aria-labelledby={id}
      aria-describedby={describedBy || undefined}
      onClose={(event) => isOwn(event) && onClose()}
    >
      <h2 id={id}><Icon name={icon} size={20} />{title}</h2>
      <div className="scroll">
        {children}
        {problem != null && (
          <p className="problem" role="alert">
            {problem}
          </p>
        )}
      </div>
      <div className="buttons">{buttons}</div>
    </dialog>
  );
}

/** "Sam Lee is now a Mechanical lead." */
export const positionSaid = (name: string, position: Position) =>
  position === "none" ? `${name} has no position now.` : `${name} is now a ${POSITION_WORDS[position]}.`;

/** The four positions as choices. Nothing changes until Change position is pressed. */
export function ChangePosition({
  person,
  onChange,
  onDone,
  onClose,
}: {
  person: Member;
  /** The server's sentence, or `null`. */
  onChange: (position: Position) => Promise<string | null>;
  onDone: (said: string) => void;
  onClose: () => void;
}) {
  const id = useId();
  const [chosen, setChosen] = useState<Position>(person.position);
  const [problem, setProblem] = useState<string | null>(null);
  const [isBusy, once] = useOnce();
  const first = useRef<HTMLInputElement>(null);

  async function change() {
    if (chosen === person.position) return onClose();
    const answer = await once(() => onChange(chosen));
    if (answer === undefined) return;
    if (answer !== null) return setProblem(answer);
    onDone(positionSaid(person.name, chosen));
  }

  return (
    <Step
      title={`${person.name}'s position`}
      icon="person"
      focus={first}
      onClose={onClose}
      problem={problem}
      buttons={
        <>
          <button type="button" onClick={onClose}>
            Cancel
          </button>
          <PendingButton type="button" className="primary" pending={isBusy} onClick={() => void change()}>
            {isBusy ? "Changing…" : "Change position"}
          </PendingButton>
        </>
      }
    >
      <fieldset className="choices">
        <legend className="for-readers">Position</legend>
        {POSITIONS.map((position) => (
          <div className="choice" key={position}>
            <input
              ref={position === person.position ? first : undefined}
              type="radio"
              id={`${id}-${position}`}
              name={`${id}-position`}
              value={position}
              checked={chosen === position}
              onChange={() => {
                setChosen(position);
                setProblem(null);
              }}
              aria-describedby={`${id}-${position}-help`}
            />
            <label htmlFor={`${id}-${position}`}>{POSITION_WORDS[position]}</label>
            <span className="help" id={`${id}-${position}-help`}>
              {POSITION_HELP[position]}
            </span>
          </div>
        ))}
      </fieldset>
    </Step>
  );
}

/** Said before removing the laptop in use, or oneself: it stops at once. */
export const IN_USE = "This is the laptop you're using. It will stop working at once.";
export const YOURSELF = "This is you. The laptop you're using will stop working at once.";

/** Each laptop with when it was last seen, and Remove, which asks first. */
export function Laptops({
  person,
  thisLaptop,
  onRemove,
  onClose,
}: {
  person: Member;
  /** The laptop in use, which is marked. */
  thisLaptop?: string;
  onRemove: (laptopId: string) => Promise<string | null>;
  onClose: () => void;
}) {
  const id = useId();
  const done = useRef<HTMLButtonElement>(null);
  const sure = useRef<HTMLButtonElement>(null);
  const [asked, setAsked] = useState<{ id: string; name: string } | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [isBusy, once] = useOnce();
  const laptops = person.laptops ?? [];

  /** Back to the list, with the focus on that laptop's Remove, or on Done. */
  function back(focusOn: string | null) {
    setAsked(null);
    requestAnimationFrame(() => (focusOn ? document.getElementById(focusOn) : done.current)?.focus());
  }

  async function remove(laptop: { id: string; name: string }) {
    const answer = await once(() => onRemove(laptop.id));
    if (answer === undefined) return;
    if (answer !== null) return setProblem(answer);
    setProblem(null);
    back(null);
  }

  return (
    <Step
      title={`Laptops of ${person.name}`}
      icon="laptop"
      focus={done}
      onClose={onClose}
      buttons={
        <button type="button" ref={done} className="primary" onClick={onClose}>
          Done
        </button>
      }
    >
      {laptops.length === 0 ? (
        <p>No laptops.</p>
      ) : (
        <ul className="laptops">
          {laptops.map(({ id, name, seenAt }) => (
            <li key={id}>
              <Icon name="laptop" size={18} />
              <span>
                {name}
                {id === thisLaptop && " (this laptop)"}, {seenText(seenAt, Date.now())}
              </span>
              <button type="button" id={`laptop-remove-${id}`} aria-label={`Remove ${name}`} onClick={() => setAsked({ id, name })}>
                Remove
              </button>
            </li>
          ))}
        </ul>
      )}
      {asked && (
        // It can't be undone, so it asks, with the focus on Cancel.
        <Step
          title={`Remove ${asked.name}? It will need a new code to join again.`}
          icon="alert"
          focus={sure}
          onClose={() => back(`laptop-remove-${asked.id}`)}
          problem={problem}
          describedBy={asked.id === thisLaptop ? `${id}-in-use` : undefined}
          buttons={
            <>
              <button type="button" ref={sure} onClick={() => back(`laptop-remove-${asked.id}`)}>
                Cancel
              </button>
              <PendingButton type="button" className="primary danger" pending={isBusy} onClick={() => void remove(asked)}>
                {isBusy ? "Removing…" : "Remove"}
              </PendingButton>
            </>
          }
        >
          {asked.id === thisLaptop && <p id={`${id}-in-use`}>{IN_USE}</p>}
        </Step>
      )}
    </Step>
  );
}

/** "Sam's 2 laptops stop working." */
function whatStops(person: Member): string {
  const first = firstName(person.name);
  const count = person.laptops?.length ?? 0;
  if (count > 1) return `${first}'s ${count} laptops stop working. `;
  if (count === 1) return `${first}'s laptop stops working. `;
  return person.code ? `${first}'s invite stops working. ` : "";
}

/** Asks first, with the focus on Cancel, and says what stays. */
export function RemovePerson({
  person,
  isMe,
  onRemove,
  onDone,
  onClose,
}: {
  person: Member;
  /** This laptop's own person: their laptop in use stops too. */
  isMe: boolean;
  onRemove: () => Promise<string | null>;
  onDone: (said: string) => void;
  onClose: () => void;
}) {
  const id = useId();
  const cancel = useRef<HTMLButtonElement>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [isBusy, once] = useOnce();

  async function remove() {
    const answer = await once(onRemove);
    if (answer === undefined) return;
    if (answer !== null) return setProblem(answer);
    onDone(`${person.name} is no longer on the team.`);
  }

  return (
    <Step
      title={`Remove ${person.name} from the team?`}
      icon="alert"
      focus={cancel}
      onClose={onClose}
      problem={problem}
      describedBy={isMe ? `${id}-stops ${id}-yourself` : `${id}-stops`}
      buttons={
        <>
          <button type="button" ref={cancel} onClick={onClose}>
            Cancel
          </button>
          <PendingButton type="button" className="primary danger" pending={isBusy} onClick={() => void remove()}>
            {isBusy ? "Removing…" : `Remove ${person.name}`}
          </PendingButton>
        </>
      }
    >
      <p id={`${id}-stops`}>
        {whatStops(person)}
        {firstName(person.name)}'s versions, requests and approvals stay in History.
      </p>
      {isMe && <p id={`${id}-yourself`}>{YOURSELF}</p>}
    </Step>
  );
}

/**
 * Asks before switching someone's AI off, with the focus on Cancel: only the owner switches it on
 * again, on the Jetson.
 */
export function AiOff({
  person,
  owner,
  onSwitchOff,
  onDone,
  onClose,
}: {
  person: Member;
  /** The owner's name, or `null` if not known. */
  owner: string | null;
  /** The server's sentence, or `null`. */
  onSwitchOff: () => Promise<string | null>;
  onDone: (said: string) => void;
  onClose: () => void;
}) {
  const id = useId();
  const cancel = useRef<HTMLButtonElement>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [isBusy, once] = useOnce();

  async function switchOff() {
    const answer = await once(onSwitchOff);
    if (answer === undefined) return;
    if (answer !== null) return setProblem(answer);
    onDone(`The AI is off for ${person.name}.`);
  }

  return (
    <Step
      title={`Switch the AI off for ${person.name}?`}
      icon="alert"
      focus={cancel}
      onClose={onClose}
      problem={problem}
      describedBy={`${id}-again`}
      buttons={
        <>
          <button type="button" ref={cancel} onClick={onClose}>
            Cancel
          </button>
          <PendingButton type="button" className="primary danger" pending={isBusy} onClick={() => void switchOff()}>
            {isBusy ? "Switching off…" : "Switch off"}
          </PendingButton>
        </>
      }
    >
      <p id={`${id}-again`}>Only {owner || "the owner"} can switch it on again, on the Jetson.</p>
    </Step>
  );
}

/** A mentor renames anyone but the owner and themselves. */
export function Rename({
  person,
  onRename,
  onDone,
  onClose,
}: {
  person: Member;
  onRename: (name: string) => Promise<string | null>;
  onDone: (said: string) => void;
  onClose: () => void;
}) {
  const id = useId();
  const field = useRef<HTMLInputElement>(null);
  const [name, setName] = useState(person.name);
  const [problem, setProblem] = useState<string | null>(null);
  const [isBusy, once] = useOnce();

  async function rename() {
    const answer = await once(() => onRename(name));
    if (answer === undefined) return;
    if (answer !== null) {
      setProblem(answer);
      return field.current?.focus();
    }
    onDone(`${person.name} is now called ${name.trim()}.`);
  }

  return (
    <Step
      title={`Rename ${person.name}`}
      icon="edit"
      focus={field}
      onClose={onClose}
      buttons={
        <>
          <button type="button" onClick={onClose}>
            Cancel
          </button>
          <PendingButton type="button" className="primary" pending={isBusy} onClick={() => void rename()}>
            {isBusy ? "Renaming…" : "Rename"}
          </PendingButton>
        </>
      }
    >
      <label className="field">
        Name
        <input
          ref={field}
          value={name}
          onChange={(event) => {
            setName(event.target.value);
            setProblem(null);
          }}
          onKeyDown={(event) => event.key === "Enter" && void rename()}
          autoComplete="off"
          spellCheck={false}
          aria-invalid={problem !== null}
          aria-describedby={problem === null ? undefined : `${id}-problem`}
        />
      </label>
      {problem !== null && (
        <p className="problem" id={`${id}-problem`} role="alert">
          {problem}
        </p>
      )}
    </Step>
  );
}

/** The team's changes, newest first, as the server gives them. Nothing in it is ever deleted. */
export function WhatChanged({ load, onClose }: { load: () => Promise<{ at: string; text: string }[]>; onClose: () => void }) {
  const close = useRef<HTMLButtonElement>(null);
  const [changes, setChanges] = useState<{ at: string; text: string }[] | null>(null);
  const [problem, setProblem] = useState<string | null>(null);

  useEffect(() => {
    let isOn = true;
    load().then(
      (loaded) => isOn && setChanges(loaded),
      (error: unknown) => isOn && setProblem(error instanceof Error ? error.message : String(error)),
    );
    return () => {
      isOn = false;
    };
  }, []);

  const now = Date.now();
  return (
    <Step
      title="What changed"
      icon="history"
      focus={close}
      onClose={onClose}
      problem={problem}
      buttons={
        <button type="button" ref={close} onClick={onClose}>
          Close
        </button>
      }
    >
      {/* Always there, so that screen readers read out what comes into it. */}
      <p className="quiet" role="status">
        {changes === null && problem === null && "Getting the changes…"}
        {changes?.length === 0 && "Nothing has changed yet."}
      </p>
      {changes && changes.length > 0 && (
        <ul className="changes">
          {changes.map(({ at, text }, index) => (
            <li key={index}>
              {text}, <time dateTime={at}>{dayTime(Date.parse(at), now)}</time>
            </li>
          ))}
        </ul>
      )}
    </Step>
  );
}
