import { type SubmitEvent, useEffect, useRef, useState } from "react";
import { laptopNameFor } from "../lib/team";
import { Icon, Mark, PlateSketch } from "./Icons";
import { PendingButton } from "./PendingButton";

interface Props {
  /** To start from: the name the server has for this laptop's person, or "". It may come later. */
  name: string;
  /** Returns what is wrong. src-tauri/src/settings.rs checks the name. */
  onSave: (name: string) => Promise<string | null>;
  onDone: () => void;
}

const NO_NAME = "Type your name first.";

/**
 * The first question, before anything else. It can't be closed without an answer, so its text is its
 * description: a screen reader says why.
 */
export function WelcomeDialog({ name: suggested, onSave, onDone }: Props) {
  const dialog = useRef<HTMLDialogElement>(null);
  const field = useRef<HTMLInputElement>(null);
  const [name, setName] = useState(suggested);
  const [isTyped, setIsTyped] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [isSaving, setIsSaving] = useState(false);
  const isDone = useRef(false);

  useEffect(() => {
    if (!dialog.current!.open) dialog.current!.showModal();
  }, []);

  // A name that the server tells later, as long as nothing was typed.
  useEffect(() => {
    if (!isTyped) setName(suggested);
  }, [suggested, isTyped]);

  async function save(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault();
    if (isSaving) return;
    if (!name.trim()) {
      setProblem(NO_NAME); // at once, as Rust would say the same
      field.current?.focus();
      return;
    }
    setIsSaving(true);
    const answer = await onSave(name);
    setIsSaving(false);
    setProblem(answer);
    if (answer !== null) return field.current?.focus();
    isDone.current = true;
    dialog.current?.close();
    onDone();
  }

  const shown = name.trim();
  return (
    <dialog
      className="dialog welcome"
      ref={dialog}
      aria-labelledby="welcome"
      aria-describedby="welcome-laptop welcome-next"
      onCancel={(event) => event.preventDefault()}
      // Chrome closes it at a second Escape without a press in between, so it opens again.
      onClose={() => {
        if (!isDone.current) dialog.current?.showModal();
      }}
    >
      <form onSubmit={save}>
        <h2 id="welcome"><Mark />Welcome to FTC CAD<PlateSketch /></h2>
        <div className="scroll">
          <label>
            What's your name?
            <input
              ref={field}
              value={name}
              onChange={(event) => {
                setName(event.target.value);
                setIsTyped(true);
                setProblem(null);
              }}
              autoFocus
              autoComplete="name"
              spellCheck={false}
              aria-invalid={problem !== null}
              aria-describedby={problem === null ? undefined : "welcome-problem"}
            />
          </label>
          {problem !== null && (
            <p className="problem" id="welcome-problem" role="alert">
              {problem}
            </p>
          )}
          <p id="welcome-laptop" className="first-line">
            {shown && `This laptop will be called "${laptopNameFor(shown)}".`}
          </p>
          <p id="welcome-next" className="quiet">Next, you'll join your team.</p>
        </div>
        <div className="buttons">
          <PendingButton type="submit" className="primary" pending={isSaving}>
            {isSaving ? "Saving…" : "Continue"}<Icon name="forward" />
          </PendingButton>
        </div>
      </form>
    </dialog>
  );
}
