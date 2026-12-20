import { type SubmitEvent, useEffect, useRef, useState } from "react";
import { type NewCode, OWNER_ON_JETSON, POSITION_WORDS, dayTime, normalizeCode, seenText, showCode, spokenCode } from "../lib/team";
import type { UpdateCheck } from "../lib/updates";
import { REMOVED_HERE, type WorkspaceState } from "../state/workspace";
import { shownAddress } from "./JoinDialog";
import { UpdateLine } from "./UpdateLine";
import { Icon } from "./Icons";
import { PendingButton } from "./PendingButton";

interface Props {
  state: Pick<WorkspaceState, "url" | "hasKey" | "name" | "me"> & Partial<Pick<WorkspaceState, "connection">>;
  /** Returns what is wrong. */
  onSaveName: (name: string) => Promise<string | null>;
  /** Opens the dialog for joining, in place of this one. */
  onJoin: () => void;
  /** A code for another laptop of this person, or the server's sentence. */
  onMyCode: () => Promise<NewCode | string>;
  /** Each returns the server's sentence, or `null`. */
  onCancelMyCode: () => Promise<string | null>;
  onRemoveMyLaptop: (laptopId: string) => Promise<string | null>;
  onRemoveThisLaptop: () => Promise<string | null>;
  onClose: () => void;
  /** Rejects when GitHub can't be reached. */
  onCheckUpdates: () => Promise<UpdateCheck>;
  /** Opens the release page of that version. */
  onDownload: (version: string) => void;
}

type Checked = UpdateCheck | { kind: "checking" } | { kind: "unreachable" };
/** What the dialog shows: the settings, or one of the steps that they lead to. */
type Step = "main" | "code" | "laptops" | "remove" | "removeOther";

/**
 * Before joining: the name, and joining with a code. Once joined: who this laptop joined as, its other
 * laptops, and leaving the team. Always: the updates. No key is ever typed or shown.
 */
export function SettingsDialog({ state, onClose, onCheckUpdates, onDownload, ...ask }: Props) {
  const { url, me } = state;
  // A laptop whose key the server refuses was removed from the team: it joins again with a code.
  const isRemoved = state.connection === "bad_key";
  const hasKey = state.hasKey && !isRemoved;
  // The server refuses to remove the owner's laptops from the app: only the Jetson does that.
  const isOwner = me?.isOwner === true;
  /** Greyed out for the owner, still focusable, with the reason read out. */
  const ownersOnly = (reasonId: string) =>
    isOwner ? { "aria-disabled": true, "aria-describedby": reasonId } : {};
  const dialog = useRef<HTMLDialogElement>(null);
  const [step, setStep] = useState<Step>("main");
  const [code, setCode] = useState<NewCode | null>(null);
  /** The other laptop that may be removed, once asked. */
  const [other, setOther] = useState<{ id: string; name: string } | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [isBusy, setIsBusy] = useState(false);
  const busy = useRef(false);
  const [checked, setChecked] = useState<Checked | null>(null);
  /** Where the focus goes once the step is on screen, by id. A new object each time. */
  const [focus, setFocus] = useState<{ to: string } | null>(null);

  useEffect(() => {
    if (!dialog.current!.open) dialog.current!.showModal();
  }, []);

  useEffect(() => {
    if (focus) document.getElementById(focus.to)?.focus();
  }, [focus]);

  // Once this laptop has left the team, what comes next is joining again.
  const wasJoined = useRef(hasKey);
  useEffect(() => {
    if (wasJoined.current && !hasKey) go("main", "settings-join");
    wasJoined.current = hasKey;
  }, [hasKey]);

  function go(to: Step, focusOn: string) {
    setStep(to);
    setProblem(null);
    setFocus({ to: focusOn });
  }

  /** One at a time: a press while it works does nothing. A sentence that comes back is shown. */
  async function once<T>(work: () => Promise<T | string>, then: (result: T) => void) {
    if (busy.current) return;
    busy.current = true;
    setIsBusy(true);
    const result = await work();
    busy.current = false;
    setIsBusy(false);
    if (typeof result === "string") return setProblem(result);
    setProblem(null);
    then(result);
  }
  /** For what returns the server's sentence or `null`. */
  const done = async (work: () => Promise<string | null>) => (await work()) ?? true;

  async function checkUpdates() {
    setChecked({ kind: "checking" });
    setChecked(await onCheckUpdates().catch((): Checked => ({ kind: "unreachable" })));
  }

  const said = problem !== null && (
    <p className="problem" role="alert">
      {problem}
    </p>
  );
  let middle;
  let buttons;
  if (step === "code" && code) {
    const normalized = normalizeCode(code.code) ?? code.code;
    middle = (
      <>
        <h3 id="settings-step" tabIndex={-1}>
          Code for your next laptop
        </h3>
        {/* Read one character at a time. */}
        <p className="code-shown" role="img" aria-label={spokenCode(normalized)}>
          {showCode(normalized)}
        </p>
        <p>Server address {shownAddress(url)}</p>
        <p>It works once, until {dayTime(Date.parse(code.expiresAt), Date.now())}.</p>
        <p>This code won't be shown again.</p>
        {said}
      </>
    );
    buttons = (
      <>
        <PendingButton
          type="button"
          pending={isBusy} reason="Cancelling…"
          onClick={() => void once(() => done(ask.onCancelMyCode), () => go("main", "settings-add"))}
        >
          Cancel this code
        </PendingButton>
        <button type="button" className="primary" onClick={() => go("main", "settings-add")}>
          Done
        </button>
      </>
    );
  } else if (step === "laptops" && me) {
    middle = (
      <>
        <h3 id="settings-step" tabIndex={-1}>
          My laptops
        </h3>
        <ul className="laptops">
          {(me.laptops ?? []).map(({ id, name, seenAt }) => (
            <li key={id}>
              <Icon name="laptop" size={18} />
              <span>
                {name}
                {id === me.laptopId && " (this laptop)"}, {seenText(seenAt, Date.now())}
              </span>
              {id !== me.laptopId && (
                <button
                  type="button"
                  id={`settings-remove-${id}`}
                  aria-label={`Remove ${name}`}
                  {...ownersOnly("settings-owner")}
                  onClick={() => {
                    if (isOwner) return;
                    setOther({ id, name });
                    go("removeOther", "settings-cancel"); // it can't be undone
                  }}
                >
                  Remove
                </button>
              )}
            </li>
          ))}
        </ul>
        {isOwner && (
          <p className="quiet" id="settings-owner">
            {OWNER_ON_JETSON}
          </p>
        )}
        {said}
      </>
    );
    buttons = (
      <button type="button" id="settings-done" className="primary" onClick={() => go("main", "settings-laptops")}>
        Done
      </button>
    );
  } else if (step === "removeOther" && other) {
    middle = (
      <>
        <p id="settings-step">Remove {other.name}? It will need a new code to join again.</p>
        {said}
      </>
    );
    buttons = (
      <>
        <button type="button" id="settings-cancel" onClick={() => go("laptops", `settings-remove-${other.id}`)}>
          Cancel
        </button>
        <PendingButton
          type="button"
          className="primary danger"
          pending={isBusy} reason="Removing…"
          onClick={() => void once(() => done(() => ask.onRemoveMyLaptop(other.id)), () => go("laptops", "settings-done"))}
        >
          Remove
        </PendingButton>
      </>
    );
  } else if (step === "remove") {
    middle = (
      <>
        <p id="settings-step" tabIndex={-1}>
          Remove this laptop from the team? Its unsent work stays on it. To use the team's server again, it needs a
          new code.
        </p>
        {said}
      </>
    );
    buttons = (
      <>
        <button type="button" onClick={() => go("main", "settings-remove")}>
          Cancel
        </button>
        <PendingButton
          type="button"
          className="primary danger"
          pending={isBusy} reason="Removing…"
          onClick={() => void once(() => done(ask.onRemoveThisLaptop), () => {})}
        >
          Remove this laptop
        </PendingButton>
      </>
    );
  } else {
    middle = (
      <>
        {hasKey ? (
          <>
            <p className="identity">
              <Icon name="person" size={20} />
              {me ? `Joined as ${me.name} · ${POSITION_WORDS[me.position]}, on ${me.laptopName}` : "Joined"}
            </p>
            <div className="actions">
              <PendingButton
                type="button"
                id="settings-add"
                pending={isBusy} reason="Making a code…"
                onClick={() =>
                  void once(ask.onMyCode, (made) => {
                    setCode(made);
                    go("code", "settings-step");
                  })
                }
              >
                <Icon name="plus" />Add another laptop of mine<Icon name="next" />
              </PendingButton>
              <button type="button" id="settings-laptops" onClick={() => go("laptops", "settings-step")}>
                <Icon name="laptop" />My laptops<Icon name="next" />
              </button>
              <button
                type="button"
                id="settings-remove"
                {...ownersOnly("settings-owner")}
                onClick={() => !isOwner && go("remove", "settings-step")}
              >
                <Icon name="trash" />Remove this laptop from the team<Icon name={isOwner ? "lock" : "next"} />
              </button>
            </div>
            {isOwner && (
              <p className="quiet" id="settings-owner">
                {OWNER_ON_JETSON}
              </p>
            )}
            {said}
          </>
        ) : (
          <>
            {isRemoved && <p>{REMOVED_HERE}</p>}
            <NameForm name={state.name ?? ""} onSave={ask.onSaveName} />
            <button type="button" id="settings-join" onClick={ask.onJoin}>
              <Icon name="key" />Join with a code
            </button>
          </>
        )}
        <div className="updates">
          <button type="button" onClick={() => void checkUpdates()}>
            <Icon name="refresh" />Check for updates
          </button>
          {/* Always there, so that screen readers read out what comes into it. */}
          <p role="status">
            {checked?.kind === "checking" && "Checking for updates…"}
            {checked?.kind === "newer" && <UpdateLine version={checked.version} onDownload={onDownload} />}
            {checked?.kind === "newest" && `FTC CAD ${checked.version} is the newest version.`}
            {checked?.kind === "unreachable" && "Can't check for updates right now. Check your internet."}
          </p>
        </div>
      </>
    );
    buttons = (
      <button type="button" onClick={() => dialog.current!.close()}>
        Close
      </button>
    );
  }

  return (
    <dialog className="dialog" ref={dialog} aria-labelledby="settings" onClose={onClose}>
      <h2 id="settings"><Icon name="settings" size={20} />Settings</h2>
      <div className="scroll">{middle}</div>
      <div className="buttons">{buttons}</div>
    </dialog>
  );
}

/** Until the laptop joins, the name can be changed. Then the team's name is the mentors' to change. */
function NameForm({ name: saved, onSave }: { name: string; onSave: (name: string) => Promise<string | null> }) {
  const field = useRef<HTMLInputElement>(null);
  const [name, setName] = useState(saved);
  const [problem, setProblem] = useState<string | null>(null);
  const [isSaved, setIsSaved] = useState(false);

  async function save(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault();
    const answer = await onSave(name);
    setProblem(answer);
    setIsSaved(answer === null);
    if (answer !== null) field.current?.focus();
  }

  return (
    <form
      className="name"
      onSubmit={save}
      onInput={() => {
        setProblem(null);
        setIsSaved(false);
      }}
    >
      <div className="line">
        <label>
          Your name
          <input
            ref={field}
            value={name}
            onChange={(event) => setName(event.target.value)}
            autoComplete="name"
            spellCheck={false}
            aria-invalid={problem !== null}
            aria-describedby={problem === null ? undefined : "name-problem"}
          />
        </label>
        <button type="submit">Save</button>
      </div>
      {problem !== null && (
        <p className="problem" id="name-problem" role="alert">
          {problem}
        </p>
      )}
      <p className="quiet" role="status">
        {isSaved && "Saved."}
      </p>
    </form>
  );
}
