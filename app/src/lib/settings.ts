/** What the app remembers. src-tauri/src/settings.rs checks and stores it. */
import { invoke } from "@tauri-apps/api/core";

export interface Choices {
  lastProject: string | null;
  model: string | null;
  effort: string | null;
  /** The user has turned the 3D view, so it no longer says how. */
  knowsView?: boolean;
}

export interface Settings extends Choices {
  url: string | null;
  key: string | null;
  /** Whether the key is still there after a restart of the app. */
  keepsKey: boolean;
  /** Why a saved key can't be used. */
  keyProblem: string | null;
}

export const loadSettings = (): Promise<Settings> => invoke("load_settings");

/** Returns the address in full. Rejects with a sentence for the user. */
export const checkServer = (address: string): Promise<string> => invoke("check_server", { address });

/** Without a key, the saved one stays. Rejects with a sentence for the user. */
export const saveServer = (address: string, key: string): Promise<Settings> =>
  invoke("save_server", { address, key: key || null });

export const saveChoices = ({ lastProject, model, effort, knowsView = false }: Choices): Promise<void> =>
  invoke("save_choices", { choices: { lastProject, model, effort, knowsView } });
