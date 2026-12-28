import { open } from "@tauri-apps/plugin-dialog";
import { CAD_ENDINGS } from "../lib/cadFiles";
import { STAGE_WORDS } from "../lib/robotFiles";
import type { RobotState } from "../state/robot";
import { clock, useNow } from "./RobotItems";

/** The stage of the import, which greyed Import points to. */
export const IMPORT_STAGE_ID = "import-stage";

/** The CAD files to open, from the system's open dialog; none when it was closed without one. */
export async function chooseCadFiles(title: string): Promise<string[]> {
  const paths = await open({
    title,
    multiple: true,
    directory: false,
    // Another program's own file can be picked too: the app then says how to make a STEP file of it.
    filters: [{ name: "CAD files", extensions: CAD_ENDINGS }, { name: "All files", extensions: ["*"] }],
  });
  return paths ?? [];
}

interface Props {
  /** `null` while nothing is imported: the status is there already, so its first stage is said too. */
  importing: RobotState["importing"];
  onCancel: () => void;
}

/**
 * Under the 3D view while CAD files are copied and opened, where the item list and At can't be: the stage,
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
          {importing?.nth !== undefined && `: ${importing.name}, ${importing.nth} of ${importing.of}`}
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
