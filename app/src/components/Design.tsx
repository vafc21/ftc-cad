import { save } from "@tauri-apps/plugin-dialog";
import { memo, useCallback, useEffect, useRef, useState } from "react";
import { type EngineError, type Report, exportStep, runDesign, toEngineError } from "../lib/engine";
import { count, sides } from "../lib/format";
import { ModelView } from "../view/ModelView";
import { FailedIcon } from "./FailedIcon";

interface Props {
  /** Of the project. Another one needs another React `key` too. */
  id: string;
  name: string;
  source: string;
  /** Is told what the engine measured of the design. */
  onMeasured?: (id: string, source: string, report: Report) => void;
  /** Is told whether the 3D view shows the design. */
  onView?: (view: View) => void;
  /** The export, kept outside, so that its end is told also after a change of the project. */
  exported?: ExportState | null;
  onExported?: (state: ExportState | null) => void;
  /** The 3D view says how to use the mouse. */
  hasViewHelp?: boolean;
  /** The user turned the 3D view. */
  onViewTurned?: () => void;
  /** The design is a change that isn't kept yet. */
  isUnsaved?: boolean;
}

export interface View {
  id: string;
  source: string;
  step: "drawing" | "shown" | "failed";
}

/** The last design that worked. It stays on screen when a later one fails. */
interface Shown {
  source: string;
  report: Report;
  glb: ArrayBuffer;
}

export type ExportState =
  | { step: "saving" }
  /** `isUnsaved`: it holds a change that wasn't kept when it was exported. */
  | { step: "saved"; path: string; isUnsaved?: boolean }
  | { step: "failed"; error: EngineError };

/** The 3D view, its numbers and the export. Runs the project's design whenever it changes. */
export const Design = memo(function Design({
  id,
  name,
  source,
  onMeasured,
  onView,
  hasViewHelp,
  onViewTurned,
  isUnsaved = false,
  ...props
}: Props) {
  const [shown, setShown] = useState<Shown | null>(null);
  /** The model file that the 3D view shows. It can be an older one than that of `shown`. */
  const [inView, setInView] = useState<ArrayBuffer | null>(null);
  const [isRunning, setIsRunning] = useState(true);
  const [problem, setProblem] = useState<EngineError | null>(null);
  const [ownExport, setOwnExport] = useState<ExportState | null>(null);
  const exported = props.onExported ? (props.exported ?? null) : ownExport;
  const setExported = props.onExported ?? setOwnExport;
  const lastRun = useRef(0);

  const run = useCallback(async () => {
    const thisRun = ++lastRun.current;
    setIsRunning(true);
    try {
      const result = await runDesign(id, source);
      if (thisRun !== lastRun.current) return;
      setShown({ source, ...result });
      onMeasured?.(id, source, result.report);
      setProblem(null);
    } catch (error) {
      if (thisRun !== lastRun.current) return;
      setProblem(toEngineError(error));
    }
    setIsRunning(false);
  }, [id, source, onMeasured]);

  useEffect(() => {
    void run();
    return () => void lastRun.current++;
  }, [run]);

  async function exportShown(design: Shown) {
    setExported({ step: "saving" });
    try {
      const path = await save({
        title: "Export STEP",
        defaultPath: `${fileName(name)}.step`,
        filters: [{ name: "STEP file", extensions: ["step", "stp"] }],
      });
      if (path === null) return setExported(null);
      await exportStep(id, design.source, path);
      setExported({ step: "saved", path, isUnsaved });
    } catch (error) {
      setExported({ step: "failed", error: toEngineError(error) });
    }
  }

  const step = isRunning ? "drawing" : problem ? "failed" : inView && inView === shown?.glb ? "shown" : "drawing";
  useEffect(() => onView?.({ id, source, step }), [id, source, step, onView]);

  const progress = isRunning
    ? shown
      ? "Running the design"
      : "Starting the CAD engine"
    : exported?.step === "saving"
      ? "Saving the STEP file"
      : null;

  return (
    <>
      <div className="export">
        <button
          type="button"
          disabled={!shown || exported?.step === "saving"}
          onClick={() => shown && exportShown(shown)}
        >
          Export STEP
        </button>
      </div>

      <main className="middle">
        {progress && <div className="progress" />}
        <ModelView
          glb={shown?.glb ?? null}
          onShown={setInView}
          onRefused={setProblem}
          hasHelp={hasViewHelp}
          onTurned={onViewTurned}
        />
        {progress && !shown && (
          <p className="starting" role="status">
            {progress}
          </p>
        )}
        {problem && !isRunning && (
          <div className="message" role="alert">
            <FailedIcon />
            <p>
              {problem.message}
              {inView && (
                <span className="quiet">
                  {inView === shown?.glb
                    ? " You still see the last version that worked."
                    : " You still see the model before it."}
                </span>
              )}
            </p>
            {problem.line !== null && <span className="line">Line {problem.line}</span>}
            <button type="button" onClick={run}>
              Try again
            </button>
          </div>
        )}
        {exported?.step === "failed" && (
          <div className="message" role="alert">
            <FailedIcon />
            <p>{exported.error.message}</p>
            <CloseButton onClick={() => setExported(null)} />
          </div>
        )}
        {exported?.step === "saved" && (
          <div className="message" role="status">
            <p>
              Saved to {exported.path}
              {exported.isUnsaved && " (with the change that isn't kept yet)"}
            </p>
            <CloseButton onClick={() => setExported(null)} />
          </div>
        )}
      </main>

      <footer className="bottom">
        {shown && <Numbers report={shown.report} />}
        {progress && shown && (
          <p className="state" role="status">
            {progress}
          </p>
        )}
      </footer>
    </>
  );
});

/** Without what Windows does not allow in the name of a file. */
function fileName(name: string): string {
  const allowed = name.replace(/[\\/:*?"<>|\p{Cc}]+/gu, " ").trim();
  const short = [...allowed].slice(0, 100).join("").replace(/[. ]+$/, "");
  return !short || /^(con|prn|aux|nul|com\d|lpt\d)(\.|$)/i.test(short) ? `Design ${short}`.trim() : short;
}

function CloseButton({ onClick }: { onClick: () => void }) {
  return (
    <button type="button" onClick={onClick}>
      Close
    </button>
  );
}

function Numbers({ report }: { report: Report }) {
  return (
    <>
      <p>Size: {sides(report.total_size)} mm</p>
      <p>{count(report.parts.length, "part")}</p>
      <p>{count(report.holes.length, "hole")}</p>
    </>
  );
}
