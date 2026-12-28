/** Opening a part's page on its vendor's site. The window itself has no way to the internet. */
import { invoke } from "@tauri-apps/api/core";

/** In the browser. src-tauri/src/parts.rs opens https pages on goBILDA's and REV's own sites only. */
export function openPartPage(url: string): void {
  // If the page can't be opened, nothing appears and the press does nothing.
  invoke("open_part_page", { url }).catch((error: unknown) => console.error(error));
}
