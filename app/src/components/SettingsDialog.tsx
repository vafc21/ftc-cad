import { type SubmitEvent, useEffect, useRef, useState } from "react";
import type { NotSaved, WorkspaceState } from "../state/workspace";

interface Props {
  settings: Pick<WorkspaceState, "url" | "hasKey" | "keepsKey">;
  /** Returns what is wrong, or what has to be confirmed. */
  onSave: (address: string, key: string, isSure: boolean) => Promise<NotSaved | null>;
  onClose: () => void;
}

/** Asks for the server's address and the key. src-tauri/src/settings.rs checks them. */
export function SettingsDialog({ settings: { url, hasKey, keepsKey }, onSave, onClose }: Props) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [answer, setAnswer] = useState<NotSaved | null>(null);
  const [isSaving, setIsSaving] = useState(false);

  useEffect(() => {
    if (!dialog.current!.open) dialog.current!.showModal();
  }, []);

  async function save(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault();
    // Read only now, so that the key is in no state of the screen.
    const fields = new FormData(event.currentTarget);
    setIsSaving(true);
    const isSure = answer?.question !== undefined;
    const problem = await onSave(String(fields.get("address")), String(fields.get("key")), isSure);
    setIsSaving(false);
    setAnswer(problem);
    if (problem === null) dialog.current?.close();
  }

  return (
    <dialog className="settings" ref={dialog} aria-labelledby="settings" onClose={onClose}>
      {/* What was asked is about what was entered then. */}
      <form onSubmit={save} onInput={() => setAnswer(null)}>
        <h2 id="settings">Settings</h2>
        <label>
          Server address
          <input name="address" defaultValue={url ?? ""} placeholder="100.101.102.103" autoFocus spellCheck={false} />
        </label>
        <p className="quiet">The server's address in Tailscale.</p>
        <label>
          This laptop's key
          <input name="key" type="password" autoComplete="off" />
        </label>
        <p className="quiet">
          {hasKey ? (
            "Leave this empty to keep the saved one."
          ) : (
            <>
              To get one, run this on the server: <code>ftccad-server add-laptop NAME</code>
            </>
          )}
        </p>
        {!keepsKey && <p className="quiet">This computer forgets the key when the app closes.</p>}
        {answer && (
          <p className={answer.problem && "problem"} role="alert">
            {answer.problem ?? answer.question}
          </p>
        )}
        <div className="buttons">
          <button type="button" onClick={() => dialog.current!.close()}>
            Cancel
          </button>
          <button type="submit" className="primary" disabled={isSaving}>
            {answer?.question ? "Save anyway" : "Save"}
          </button>
        </div>
      </form>
    </dialog>
  );
}
