import { useEffect, useRef, useState } from "react";
import type { EngineError } from "../lib/engine";
import { Viewer } from "./Viewer";

interface Props {
  glb: ArrayBuffer | null;
  /** The view now shows this file. */
  onShown: (glb: ArrayBuffer) => void;
  /** The view can't show the file. If it showed another one before, it still does. */
  onRefused: (error: EngineError) => void;
  /** Says how to use the mouse. */
  hasHelp?: boolean;
  /** The user turned the view. */
  onTurned?: () => void;
}

const HELP = "3D view. Arrow keys move, Shift and arrow keys turn, plus and minus zoom.";

export function ModelView({ glb, onShown, onRefused, hasHelp = false, onTurned }: Props) {
  const host = useRef<HTMLDivElement>(null);
  const [viewer, setViewer] = useState<Viewer | null>(null);
  const [problem, setProblem] = useState<"lost" | "none" | null>(null);

  useEffect(() => {
    // A canvas of its own for each viewer, because a viewer uses its canvas up.
    const canvas = document.createElement("canvas");
    canvas.tabIndex = 0;
    canvas.setAttribute("role", "application");
    canvas.setAttribute("aria-label", HELP);
    host.current!.prepend(canvas);
    let made: Viewer | null = null;
    try {
      made = new Viewer(canvas);
      made.onLost = (isLost) => setProblem(isLost ? "lost" : null);
    } catch (error) {
      console.error(error);
      setProblem("none");
    }
    setViewer(made);
    return () => {
      made?.dispose();
      canvas.remove();
    };
  }, []);

  useEffect(() => {
    if (viewer) viewer.onTurned = () => onTurned?.();
  }, [viewer, onTurned]);

  useEffect(() => {
    if (!viewer || !glb) return;
    let isCurrent = true;
    viewer.load(glb).then(
      () => isCurrent && onShown(glb),
      (error: EngineError) => isCurrent && onRefused(error),
    );
    return () => void (isCurrent = false);
  }, [viewer, glb, onShown, onRefused]);

  return (
    <div className="view" ref={host}>
      {glb && !problem && (
        <button type="button" className="fit" onClick={() => viewer?.fit()}>
          Fit
        </button>
      )}
      {glb && !problem && hasHelp && (
        <p className="view-help">Drag: turn · Right-drag or Shift+drag: move · Scroll: zoom</p>
      )}
      {problem && (
        <p className="view-note">
          {problem === "lost"
            ? "The 3D view stopped. If it doesn't come back in a few seconds, restart the app."
            : "This computer can't show 3D. Update its graphics driver, then restart the app."}
        </p>
      )}
    </div>
  );
}
