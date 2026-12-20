import { type SubmitEvent, useEffect, useRef, useState } from "react";
import { NOT_A_CODE, POSITION_WORDS, type Position, normalizeCode, readInvite } from "../lib/team";
import type { CodeCheck, JoinProblem, Joined } from "../state/workspace";
import { Icon } from "./Icons";
import { PendingButton } from "./PendingButton";

interface Props {
  /** To start from, as `shownAddress` writes it. */
  address: string;
  /** The name typed at the first start. */
  name: string | null;
  /** The name this laptop gets, or keeps on the server it joined before, as far as the app can tell. */
  laptopName: string;
  /** Until the laptop has joined, its name can be changed here. */
  canRename: boolean;
  /** Asks the server whose code it is, without using it up. */
  onCheck: (address: string, code: string) => Promise<CodeCheck>;
  /** The question to ask before joining there, or `null`. */
  onLeaves: (address: string) => Promise<string | null>;
  /**
   * `laptopName` only when the user changed it here; otherwise the workspace picks it, so that a name
   * from one server never goes to another one.
   */
  onJoin: (address: string, code: string, laptopName?: string) => Promise<Joined | JoinProblem>;
  /** After the join, with the sentence that says who joined, for the status line. */
  onJoined: (said: string) => void;
  onClose: () => void;
}

/** "100.104.22.23" for "http://100.104.22.23:8787", as a mentor gives it; other ports stay. */
export function shownAddress(url: string | null | undefined): string {
  if (!url) return "";
  return url.replace(/^http:\/\//, "").replace(/:8787$/, "");
}

type Field = "address" | "code" | "laptop" | "join" | "back";

/** The words of a name, in small letters: "Sam Lee" and "sam l." share "sam". */
const words = (name: string) => new Set(name.toLocaleLowerCase().split(/[^\p{L}\p{N}]+/u).filter(Boolean));

/** Whether the name typed at the start may well be this code's person: they share a word. */
export function mayBeThem(typed: string, invited: string): boolean {
  const invitedWords = words(invited);
  return [...words(typed)].some((word) => invitedWords.has(word));
}

/**
 * Joining with a code, in two steps: the code is checked first, and the person says whether it is
 * theirs. No key is ever typed: Rust makes it.
 */
export function JoinDialog(props: Props) {
  const { name, canRename, onCheck, onLeaves, onJoin, onJoined, onClose } = props;
  const dialog = useRef<HTMLDialogElement>(null);
  const fields = {
    address: useRef<HTMLInputElement>(null),
    code: useRef<HTMLInputElement>(null),
    laptop: useRef<HTMLInputElement>(null),
    join: useRef<HTMLButtonElement>(null),
    back: useRef<HTMLButtonElement>(null),
  };
  const [address, setAddress] = useState(props.address);
  const [code, setCode] = useState("");
  const [laptopName, setLaptopName] = useState(props.laptopName);
  const [isRenaming, setIsRenaming] = useState(false);
  const [who, setWho] = useState<{ name: string; position: Position } | null>(null);
  const [problem, setProblem] = useState<JoinProblem | null>(null);
  const [question, setQuestion] = useState<string | null>(null);
  /** The question was answered with "Join anyway". */
  const [isSure, setIsSure] = useState(false);
  const [isBusy, setIsBusy] = useState(false);
  const busy = useRef(false);
  /** A new object each time, so that the same field gets the focus again. */
  const [focus, setFocus] = useState<{ to: Field } | null>(null);

  useEffect(() => {
    if (!dialog.current!.open) dialog.current!.showModal();
  }, []);

  useEffect(() => {
    if (focus) fields[focus.to].current?.focus();
  }, [focus]); // the fields are the same elements each time

  /** One at a time: a second press while the first is out does nothing. */
  async function once(work: () => Promise<void>) {
    if (busy.current) return;
    busy.current = true;
    setIsBusy(true);
    try {
      await work();
    } finally {
      busy.current = false;
      setIsBusy(false);
    }
  }

  /**
   * A whole invite message pasted into either field fills both: the code as the server writes it, and
   * the address. Anything else stays as typed; the workspace reads it the same way when it is sent.
   */
  function typed(field: "address" | "code", value: string) {
    const invite = readInvite(value);
    if (invite.code === null) return (field === "address" ? setAddress : setCode)(value);
    setCode(invite.code);
    if (invite.address !== null) setAddress(invite.address);
    else if (field === "address") setAddress(value);
  }

  function show(found: JoinProblem) {
    setProblem(found);
    if (found.field) {
      setWho(null);
      setFocus({ to: found.field });
    }
  }

  function check(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault();
    void once(async () => {
      if (normalizeCode(code) === null) return show({ problem: NOT_A_CODE, field: "code" });
      const answer = await onCheck(address, code);
      if ("problem" in answer) return show(answer);
      setProblem(null);
      setQuestion(null);
      setIsSure(false);
      setWho(answer);
      // Enter joins. For someone else's code, Enter goes back instead.
      setFocus({ to: name !== null && !mayBeThem(name, answer.name) ? "back" : "join" });
    });
  }

  function join(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault();
    void once(async () => {
      if (question !== null) {
        setQuestion(null);
        setIsSure(true);
      } else if (!isSure) {
        const asked = await onLeaves(address);
        if (asked !== null) return setQuestion(asked);
      }
      const answer = await onJoin(address, code, isRenaming ? laptopName.trim() : undefined);
      if ("problem" in answer) return show(answer);
      dialog.current?.close();
      // As the server answered: it may have named the laptop otherwise, as "Sam's laptop 2".
      onJoined(`You joined as ${answer.name}, ${POSITION_WORDS[answer.position]}, on ${answer.laptopName}.`);
    });
  }

  function back() {
    setWho(null);
    setProblem(null);
    setQuestion(null);
    setIsSure(false);
    setFocus({ to: "code" });
  }

  /** Under its own field, which is marked. */
  const marked = (field: "address" | "code") => {
    const isWrong = problem?.field === field;
    return {
      "aria-invalid": isWrong,
      "aria-describedby": `join-${field}-help${isWrong ? ` join-${field}-problem` : ""}`,
    };
  };
  const Problem = ({ field }: { field: "address" | "code" }) =>
    problem?.field === field ? (
      <p className="problem" id={`join-${field}-problem`} role="alert">
        {problem.problem}
      </p>
    ) : null;
  const said = question ?? (problem && !problem.field ? problem.problem : null);
  /** The code is for someone whose name shares no word with the one typed at the start. */
  const isSomeoneElse = who !== null && name !== null && !mayBeThem(name, who.name);

  return (
    <dialog className="dialog" ref={dialog} aria-labelledby="join" onClose={onClose}>
      <form onSubmit={who ? join : check} onInput={() => setProblem(null)} noValidate>
        <h2 id="join"><Icon name="team" size={21} />Join your team</h2>
        <div className="scroll">
          {who ? (
            <div className="who" id="join-who">
              <p>This code is for:</p>
              <p className="person">
                <Icon name="person" size={19} />
                {who.name} · {POSITION_WORDS[who.position]}
              </p>
              {isSomeoneElse ? (
                <p className="question">This code is for {who.name}. Is that you?</p>
              ) : (
                name !== null &&
                name !== who.name && (
                  <p>
                    You typed "{name}" at the start. The team will call you {who.name}.
                  </p>
                )
              )}
              <p>Not you? Don't join. Ask the mentor.</p>
            </div>
          ) : (
            <>
              <label>
                Server address
                <input
                  ref={fields.address}
                  className="address-field"
                  value={address}
                  onChange={(event) => typed("address", event.target.value)}
                  autoFocus
                  autoComplete="off"
                  spellCheck={false}
                  {...marked("address")}
                />
              </label>
              <Problem field="address" />
              <p className="quiet help" id="join-address-help">
                The address a mentor gave you.
              </p>
              <label>
                Code
                <input
                  ref={fields.code}
                  className="code-field"
                  value={code}
                  onChange={(event) => typed("code", event.target.value)}
                  autoComplete="off"
                  autoCapitalize="characters"
                  spellCheck={false}
                  {...marked("code")}
                />
              </label>
              <Problem field="code" />
              <p className="quiet help" id="join-code-help">
                12 letters and numbers.
              </p>
              {isRenaming ? (
                <label>
                  Laptop name
                  <input
                    ref={fields.laptop}
                    value={laptopName}
                    onChange={(event) => setLaptopName(event.target.value)}
                    autoComplete="off"
                    spellCheck={false}
                    maxLength={40}
                  />
                </label>
              ) : (
                <p className="laptop-name">
                  <Icon name="laptop" size={18} />
                  <span>Laptop name: {laptopName}</span>
                  {canRename && (
                    <button
                      type="button"
                      onClick={() => {
                        setIsRenaming(true);
                        setFocus({ to: "laptop" });
                      }}
                    >
                      Change
                    </button>
                  )}
                </p>
              )}
            </>
          )}
          {said !== null && (
            <p className={question === null ? "problem" : "question"} role="alert">
              {said}
            </p>
          )}
        </div>
        <div className="buttons">
          {who ? (
            <>
              <button
                type="button"
                ref={fields.back}
                className={isSomeoneElse ? "primary" : undefined}
                aria-describedby={isSomeoneElse ? "join-who" : undefined}
                onClick={back}
              >
                Back
              </button>
              <PendingButton
                type="submit"
                ref={fields.join}
                className={isSomeoneElse ? undefined : "primary"}
                aria-describedby="join-who"
                pending={isBusy}
              >
                {isBusy ? "Joining…" : question === null ? "Join" : "Join anyway"}
              </PendingButton>
            </>
          ) : (
            <>
              <button type="button" onClick={() => dialog.current!.close()}>
                Not now
              </button>
              <PendingButton type="submit" className="primary" pending={isBusy}>
                {isBusy ? "Checking…" : "Check the code"}<Icon name="forward" />
              </PendingButton>
            </>
          )}
        </div>
      </form>
    </dialog>
  );
}
