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
  /** The user's name, which a join sends with the code. */
  name: string | null;
}

export const loadSettings = (): Promise<Settings> => invoke("load_settings");

/** Returns the address in full. Rejects with a sentence for the user. */
export const checkServer = (address: string): Promise<string> => invoke("check_server", { address });

/** Without a key, the saved one stays. Rejects with a sentence for the user. */
export const saveServer = (address: string, key: string): Promise<Settings> =>
  invoke("save_server", { address, key: key || null });

/** Rejects with a sentence for the user. */
export const saveName = (name: string): Promise<Settings> => invoke("save_name", { name });

/**
 * Makes this laptop's key for a join, or takes the one made for the same address and code before,
 * and lets the window send the join to the address. Gives only the key's SHA-256: the key stays in
 * Rust. Rejects with a sentence for the user.
 */
export const beginJoin = (address: string, code: string): Promise<{ url: string; keyHash: string }> =>
  invoke("begin_join", { address, code });

/**
 * After the server's yes to the join that `keyHash` (from `beginJoin`) is from: its key becomes this
 * laptop's key. A yes for another join changes nothing. Rejects with a sentence for the user.
 */
export const finishJoin = (address: string, keyHash: string): Promise<Settings> =>
  invoke("finish_join", { address, keyHash });

/**
 * After the server's definite no to the join that `keyHash` is from: its key will never be used, so
 * it is dropped. A no for another join drops nothing.
 */
export const cancelJoin = (keyHash: string): Promise<void> => invoke("cancel_join", { keyHash });

/** Forgets this laptop's key. The name and the address stay. */
export const forgetKey = (): Promise<Settings> => invoke("forget_key");

export const saveChoices = ({ lastProject, model, effort, knowsView = false }: Choices): Promise<void> =>
  invoke("save_choices", { choices: { lastProject, model, effort, knowsView } });
