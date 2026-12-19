/**
 * Checking for a newer FTC CAD (docs/superpowers/specs/2026-12-19-update-check-design.md).
 * src-tauri/src/updates.rs asks GitHub and compares the versions; the window itself has no way
 * to the internet.
 */
import { invoke } from "@tauri-apps/api/core";

/** `version`: the newer release's, or this app's own. */
export type UpdateCheck = { kind: "newer" | "newest"; version: string };

/** Rejects when GitHub can't be reached. */
export const checkForUpdates = (): Promise<UpdateCheck> => invoke("check_for_updates");

/** Rust builds the page's address from the version, so the window can't open any other page. */
export const openReleasePage = (version: string): Promise<void> => invoke("open_release_page", { version });

/** After the window shows, so that opening is never slower. */
export const AUTO_CHECK_MS = 3_000;

export interface UpdatesState {
  /** A newer version, shown in the top bar until the app closes. */
  newer: string | null;
}

/** The check once after opening, and the button's. At most one runs at a time. */
export class Updates {
  #state: UpdatesState = { newer: null };
  #listeners = new Set<() => void>();
  #rust: () => Promise<UpdateCheck>;
  #running: Promise<UpdateCheck> | null = null;
  #timer: ReturnType<typeof setTimeout> | undefined;
  #hasChecked = false;

  constructor(rust: () => Promise<UpdateCheck> = checkForUpdates) {
    this.#rust = rust;
  }

  subscribe = (listener: () => void): (() => void) => {
    this.#listeners.add(listener);
    return () => this.#listeners.delete(listener);
  };

  getState = (): UpdatesState => this.#state;

  /** Schedules the automatic check, once in the app's life. It says nothing when it fails. */
  start(): void {
    if (this.#hasChecked || this.#timer !== undefined) return;
    this.#timer = setTimeout(() => {
      this.#timer = undefined;
      this.#hasChecked = true;
      this.check().catch(() => {});
    }, AUTO_CHECK_MS);
  }

  stop(): void {
    clearTimeout(this.#timer);
    this.#timer = undefined;
  }

  /** Rejects when GitHub can't be reached. */
  check(): Promise<UpdateCheck> {
    this.#running ??= this.#rust()
      .then((check) => {
        if (check.kind === "newer") this.#set({ newer: check.version });
        return check;
      })
      .finally(() => (this.#running = null));
    return this.#running;
  }

  #set(state: UpdatesState): void {
    this.#state = state;
    for (const listener of this.#listeners) listener();
  }
}
