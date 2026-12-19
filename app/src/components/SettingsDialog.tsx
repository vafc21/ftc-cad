import { type SubmitEvent, useEffect, useRef, useState } from "react";
import type { UpdateCheck } from "../lib/updates";
import type { NotSaved, WorkspaceState } from "../state/workspace";
import { UpdateLine } from "./UpdateLine";

interface Props {
  settings: Pick<WorkspaceState, "url" | "hasKey" | "keepsKey" | "connection">;
  /** Returns what is wrong, or what has to be confirmed. Checks the key with the server first. */
  onSave: (address: string, key: string, isSure: boolean) => Promise<NotSaved | null>;
  onClose: () => void;
  /** Rejects when GitHub can't be reached. */
  onCheckUpdates: () => Promise<UpdateCheck>;
  /** Opens the release page of that version. */
  onDownload: (version: string) => void;
}

type Checked = UpdateCheck | { kind: "checking" } | { kind: "unreachable" };

/** Asks for the server's address and the key. src-tauri/src/settings.rs checks them. */
export function SettingsDialog({
  settings: { url, hasKey, keepsKey, connection },
  onSave,
  onClose,
  onCheckUpdates,
  onDownload,
}: Props) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [answer, setAnswer] = useState<NotSaved | null>(null);
  const [isSaving, setIsSaving] = useState(false);
  const [checked, setChecked] = useState<Checked | null>(null);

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

  async function checkUpdates() {
    setChecked({ kind: "checking" });
    setChecked(await onCheckUpdates().catch((): Checked => ({ kind: "unreachable" })));
  }

  const { problem, field, question } = answer ?? {};
  /** Under its own field, which is marked. */
  const problemOf = (name: NotSaved["field"]) => ({
    "aria-invalid": problem !== undefined && field === name,
    "aria-describedby": `${name}-help${problem !== undefined && field === name ? ` ${name}-problem` : ""}`,
  });
  const Problem = ({ name }: { name: NotSaved["field"] }) =>
    problem !== undefined && field === name ? (
      <p className="problem" id={`${name}-problem`} role="alert">
        {problem}
      </p>
    ) : null;

  return (
    <dialog className="settings" ref={dialog} aria-labelledby="settings" onClose={onClose}>
      {/* What was asked is about what was entered then. */}
      <form onSubmit={save} onInput={() => setAnswer(null)}>
        <h2 id="settings">Settings</h2>
        <label>
          Server address
          <input
            name="address"
            defaultValue={url ?? ""}
            autoFocus
            spellCheck={false}
            {...problemOf("address")}
          />
        </label>
        <Problem name="address" />
        <p className="quiet" id="address-help">
          The server's address in Tailscale.
        </p>
        <label>
          This laptop's key
          <input name="key" type="password" autoComplete="off" {...problemOf("key")} />
        </label>
        <Problem name="key" />
        <p className="quiet" id="key-help">
          {hasKey && connection === "bad_key" ? (
            "The saved key no longer works. Enter a new one."
          ) : hasKey ? (
            "Leave this empty to keep the saved one."
          ) : (
            <>
              To get one, run this on the server: <code>ftccad-server add-laptop NAME</code>
            </>
          )}
        </p>
        {!keepsKey && <p className="quiet">This computer forgets the key when the app closes.</p>}
        {(question !== undefined || (problem !== undefined && field === undefined)) && (
          <p className={question === undefined ? "problem" : undefined} role="alert">
            {question ?? problem}
          </p>
        )}
        <div className="buttons">
          <button type="button" onClick={() => dialog.current!.close()}>
            Cancel
          </button>
          <button type="submit" className="primary" disabled={isSaving}>
            {isSaving ? "Checking…" : question ? "Save anyway" : "Save"}
          </button>
        </div>
      </form>
      <div className="updates">
        <button type="button" onClick={() => void checkUpdates()}>
          Check for updates
        </button>
        {/* Always there, so that screen readers read out what comes into it. */}
        <p role="status">
          {checked?.kind === "checking" && "Checking for updates…"}
          {checked?.kind === "newer" && <UpdateLine version={checked.version} onDownload={onDownload} />}
          {checked?.kind === "newest" && `FTC CAD ${checked.version} is the newest version.`}
          {checked?.kind === "unreachable" && "Can't check for updates right now. Check your internet."}
        </p>
      </div>
    </dialog>
  );
}
