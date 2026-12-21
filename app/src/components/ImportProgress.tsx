import { open } from "@tauri-apps/plugin-dialog";
import { STAGE_WORDS } from "../lib/robotFiles";
import type { RobotState } from "../state/robot";
import { clock, useNow } from "./RobotItems";

/** The stage of the import, which greyed Import points to. */
export const IMPORT_STAGE_ID = "import-stage";

/** The STEP file to import, from the system's open dialog, or `null` when it was closed without one. */
export async function chooseStepFile(): Promise<string | null> {
  const path = await open({
    title: "Import a STEP file",
    multiple: false,
    directory: false,
    filters: [{ name: "STEP file", extensions: ["step", "stp"] }],
  });
  return typeof path === "string" ? path : null;
}

interface Props {
  /** `null` while nothing is imported: the status is there already, so its first stage is said too. */
  importing: RobotState["importing"];
  onCancel: () => void;
}

/**
 * Under the 3D view while a STEP file is copied and opened, where the item list and At can't be: the stage,
 * the time so far, and that it takes minutes. Only the stage is a status, so a screen reader says each new
 * stage but not each second.
 */
export function ImportProgress({ importing, onCancel }: Props) {
  const now = useNow(importing !== null);
  return (
    <div className={importing ? "message importing" : "importing"}>
      <p>
        <span role="status" id={IMPORT_STAGE_ID}>
          {importing && STAGE_WORDS[importing.stage]}
        </span>
        {importing && ` · ${clock(now - importing.since)}`}
      </p>
      {importing && (
        <>
          <p className="quiet">The first open of a big file takes a few minutes.</p>
          <button type="button" onClick={onCancel}>
            Cancel
          </button>
        </>
      )}
    </div>
  );
}
