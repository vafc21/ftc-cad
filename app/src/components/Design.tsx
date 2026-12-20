import { save } from "@tauri-apps/plugin-dialog";
import { memo, useCallback, useEffect, useRef, useState } from "react";
import { type EngineError, type Report, exportStep, runDesign, toEngineError } from "../lib/engine";
import { count, sides } from "../lib/format";
import { ModelView } from "../view/ModelView";
import { FailedIcon } from "./FailedIcon";
import { Icon, Mark } from "./Icons";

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
  /** Asks the assistant to fix an error of the design. Without it, there is nobody to ask. */
  onAskFix?: () => void;
}

/** The engine itself failed, so running the same design again can work. */
const ENGINE_FAILED = new Set(["crashed", "start", "internal"]);
/** The design was stopped by this laptop's limits: a faster try can work, or a smaller design. */
const TOO_MUCH: Record<string, string> = {
  timeout: "The design took too long for this laptop, so the 3D view can't show it.",
  memory: "The design took too much memory for this laptop, so the 3D view can't show it.",
};

/** Why the 3D view shows no new model. `isView`: the view itself refused it. */
type Problem = EngineError & { isView?: boolean };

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
  onAskFix,
  ...props
}: Props) {
  const [shown, setShown] = useState<Shown | null>(null);
  /** The model file that the 3D view shows. It can be an older one than that of `shown`. */
  const [inView, setInView] = useState<ArrayBuffer | null>(null);
  const [isRunning, setIsRunning] = useState(true);
  const [problem, setProblem] = useState<Problem | null>(null);
  const refused = useCallback((error: EngineError) => setProblem({ ...error, isView: true }), []);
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

  const cannotExport = !shown || exported?.step === "saving";
  return (
    <>
      <div className="export">
        <button
          type="button"
          className={isUnsaved ? undefined : "primary"}
          aria-disabled={cannotExport || undefined}
          aria-describedby={cannotExport ? (progress ? "design-progress" : "design-problem") : undefined}
          onClick={() => !cannotExport && shown && exportShown(shown)}
        >
          <Icon name="export" />Export STEP
        </button>
      </div>

      <main className="middle">
        {progress && <div className="progress" />}
        <ModelView
          glb={shown?.glb ?? null}
          onShown={setInView}
          onRefused={refused}
          hasHelp={hasViewHelp}
          onTurned={onViewTurned}
        />
        {progress && !shown && (
          <p className="starting" role="status" id="design-progress">
            <Mark />
            {progress}
          </p>
        )}
        {shown && inView === shown.glb && shown.report.parts.length > 0 && (
          <PartList name={name} report={shown.report} />
        )}
        {problem && !isRunning && (
          <DesignProblem
            problem={problem}
            isUnsaved={isUnsaved}
            still={inView && (inView === shown?.glb ? "the last version that worked" : "the model before it")}
            onTryAgain={run}
            onAskFix={onAskFix}
          />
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
            <Icon name="check" />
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
          <p className="state" role="status" id="design-progress">
            {progress}
          </p>
        )}
      </footer>
    </>
  );
});

interface ProblemProps {
  problem: Problem;
  isUnsaved: boolean;
  /** What the view still shows, if anything. */
  still: string | null;
  onTryAgain: () => void;
  onAskFix?: () => void;
}

/** In words for someone who never sees the code. The engine's own words are behind "details". */
function DesignProblem({ problem, isUnsaved, still, onTryAgain, onAskFix }: ProblemProps) {
  const tooMuch = TOO_MUCH[problem.kind];
  const isEngine = ENGINE_FAILED.has(problem.kind) || !!tooMuch;
  const isDesign = !isEngine && !problem.isView;
  const said = isUnsaved ? "The assistant's change has an error" : "This design has an error";
  return (
    <div className="message" role="alert" id="design-problem">
      <FailedIcon />
      <div className="said">
        <p>
          {isDesign ? `${said}, so the 3D view can't show it.` : (tooMuch ?? problem.message)}
          {still && <span className="quiet"> You still see {still}.</span>}
        </p>
        {isDesign && (
          <details className="quiet">
            <summary>details</summary>
            <p>
              {problem.message}
              {problem.line !== null && <span className="line"> Line {problem.line}</span>}
            </p>
          </details>
        )}
      </div>
      {isEngine && (
        <button type="button" onClick={onTryAgain}>
          Try again
        </button>
      )}
      {isDesign && onAskFix && (
        <button type="button" onClick={onAskFix}>
          {isUnsaved ? "Undo it and ask the assistant to fix it" : "Ask the assistant to fix it"}
        </button>
      )}
    </div>
  );
}

/** Without what Windows does not allow in the name of a file. */
function fileName(name: string): string {
  const allowed = name.replace(/[\\/:*?"<>|\p{Cc}]+/gu, " ").trim();
  const short = [...allowed].slice(0, 100).join("").replace(/[. ]+$/, "");
  return !short || /^(con|prn|aux|nul|com\d|lpt\d)(\.|$)/i.test(short) ? `Design ${short}`.trim() : short;
}

function CloseButton({ onClick }: { onClick: () => void }) {
  return (
    <button type="button" className="tool close" aria-label="Close" title="Close" onClick={onClick}>
      <Icon name="close" />
    </button>
  );
}

/** Only the parts actually shown. Native disclosure leaves the camera controls alone. */
function PartList({ name, report }: { name: string; report: Report }) {
  return (
    <details className="parts" open>
      <summary title={name}>
        <Icon name="layers" /><span>{name}</span><Icon name="down" size={14} />
      </summary>
      <ul tabIndex={0} aria-label={count(report.parts.length, "part")}>
        {report.parts.map((part, i) => (
          <li key={i} title={`${part.name} · ${sides(part.size)} mm`}>
            <Icon name="cube" size={15} />
            <span>{part.name}</span>
            <span className="dimensions">{sides(part.size)} mm</span>
          </li>
        ))}
      </ul>
    </details>
  );
}

function Numbers({ report }: { report: Report }) {
  return (
    <>
      <p><Icon name="ruler" />Size: {sides(report.total_size)} mm</p>
      <p><Icon name="layers" />{count(report.parts.length, "part")}</p>
      <p><Icon name="bore" />{count(report.holes.length, "hole")}</p>
    </>
  );
}
