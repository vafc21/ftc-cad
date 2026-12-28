/**
 * Files dragged onto the window. Tauri tells of them itself, with their paths: a page's own drop events have no
 * paths, and Windows doesn't send them while Tauri listens. capabilities/main.json allows the listening.
 */
import { getCurrentWebview } from "@tauri-apps/api/webview";

export type FileDrag =
  /** Over the window, at a place in CSS pixels. */
  | { type: "over"; paths: string[]; x: number; y: number }
  | { type: "drop"; paths: string[]; x: number; y: number }
  | { type: "leave" };

/** Calls `hear` until the returned function is called. A drag of something else than files is never told. */
export function onFileDrags(hear: (drag: FileDrag) => void): () => void {
  let paths: string[] = []; // told only as the drag enters and as it is dropped
  let isOver = false;
  let isStopped = false;
  let stop: (() => void) | null = null;
  const listen = async () => {
    const unlisten = await getCurrentWebview().onDragDropEvent(({ payload }) => {
      if (isStopped) return;
      if (payload.type === "leave") {
        if (isOver) hear({ type: "leave" });
        isOver = false;
        return;
      }
      if (payload.type !== "over") paths = payload.paths;
      if (paths.length === 0) return;
      // In the screen's own pixels.
      const [x, y] = [payload.position.x / devicePixelRatio, payload.position.y / devicePixelRatio];
      isOver = payload.type !== "drop";
      hear({ type: isOver ? "over" : "drop", paths, x, y });
      if (!isOver) paths = [];
    });
    if (isStopped) unlisten();
    else stop = unlisten;
  };
  // Outside of the app, as in a browser, there are no drops with paths: files are picked with the button.
  listen().catch(() => {});
  return () => {
    isStopped = true;
    stop?.();
  };
}
