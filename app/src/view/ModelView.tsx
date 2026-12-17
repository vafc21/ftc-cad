import { useEffect, useRef, useState } from "react";
import { Viewer } from "./Viewer";

interface Props {
  glb: ArrayBuffer | null;
  /** The model file is broken. The view keeps the model before it. */
  onBroken: () => void;
}

const HELP = "3D view. Arrow keys move, Shift and arrow keys turn, plus and minus zoom.";

export function ModelView({ glb, onBroken }: Props) {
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
    if (!viewer || !glb) return;
    let isCurrent = true;
    viewer.load(glb).catch((error: unknown) => {
      console.error(error);
      if (isCurrent) onBroken();
    });
    return () => void (isCurrent = false);
  }, [viewer, glb, onBroken]);

  return (
    <div className="view" ref={host}>
      {glb && !problem && (
        <button type="button" className="fit" onClick={() => viewer?.fit()}>
          Fit
        </button>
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
