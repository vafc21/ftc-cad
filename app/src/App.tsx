import { save } from "@tauri-apps/plugin-dialog";
import { useCallback, useEffect, useRef, useState } from "react";
import "./App.css";
import { type EngineError, type Report, exportStep, runDesign, toEngineError } from "./lib/engine";
import plate from "./lib/plate.py?raw";
import { ModelView } from "./view/ModelView";

interface Project {
  id: string;
  name: string;
  source: string;
}

/** Without a server there is one project, which shows a plate. */
const LOCAL_PROJECT: Project = { id: "local", name: "Plate", source: plate };

/** The last design that worked. It stays on screen when a later one fails. */
interface Shown {
  source: string;
  report: Report;
  glb: ArrayBuffer;
}

type ExportState = { step: "saving" } | { step: "saved"; path: string } | { step: "failed"; error: EngineError };

/** Runs the project's design whenever it changes. Another project needs another React `key`. */
export function App({ project = LOCAL_PROJECT }: { project?: Project }) {
  const { id, name, source } = project;
  const [shown, setShown] = useState<Shown | null>(null);
  /** The model file that the 3D view shows. It can be an older one than that of `shown`. */
  const [inView, setInView] = useState<ArrayBuffer | null>(null);
  const [isRunning, setIsRunning] = useState(true);
  const [problem, setProblem] = useState<EngineError | null>(null);
  const [exported, setExported] = useState<ExportState | null>(null);
  const lastRun = useRef(0);

  const run = useCallback(async () => {
    const thisRun = ++lastRun.current;
    setIsRunning(true);
    try {
      const result = await runDesign(id, source);
      if (thisRun !== lastRun.current) return;
      setShown({ source, ...result });
      setProblem(null);
    } catch (error) {
      if (thisRun !== lastRun.current) return;
      setProblem(toEngineError(error));
    }
    setIsRunning(false);
  }, [id, source]);

  useEffect(() => {
    void run();
    return () => void lastRun.current++;
  }, [run]);

  async function exportShown(design: Shown) {
    setExported({ step: "saving" });
    try {
      const path = await save({
        title: "Export STEP",
        defaultPath: `${name}.step`,
        filters: [{ name: "STEP file", extensions: ["step", "stp"] }],
      });
      if (path === null) return setExported(null);
      await exportStep(id, design.source, path);
      setExported({ step: "saved", path });
    } catch (error) {
      setExported({ step: "failed", error: toEngineError(error) });
    }
  }

  const progress = isRunning
    ? shown
      ? "Running the design"
      : "Starting the CAD engine"
    : exported?.step === "saving"
      ? "Saving the STEP file"
      : null;

  return (
    <div className="app">
      <header className="top">
        <h1>{name}</h1>
        <button
          type="button"
          className="primary"
          disabled={!shown || exported?.step === "saving"}
          onClick={() => shown && exportShown(shown)}
        >
          Export STEP
        </button>
      </header>

      <main className="middle">
        {progress && <div className="progress" />}
        <ModelView glb={shown?.glb ?? null} onShown={setInView} onRefused={setProblem} />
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
            <p>Saved to {exported.path}</p>
            <CloseButton onClick={() => setExported(null)} />
          </div>
        )}
      </main>

      <aside className="assistant" aria-labelledby="assistant">
        <h2 id="assistant">Assistant</h2>
        <p className="quiet">The assistant needs the server, which isn't connected yet.</p>
      </aside>

      <footer className="bottom">
        {shown && <Numbers report={shown.report} />}
        {progress && shown && (
          <p className="state" role="status">
            {progress}
          </p>
        )}
      </footer>
    </div>
  );
}

function CloseButton({ onClick }: { onClick: () => void }) {
  return (
    <button type="button" onClick={onClick}>
      Close
    </button>
  );
}

function FailedIcon() {
  return (
    <svg className="failed" viewBox="0 0 16 16" width="16" height="16" aria-hidden="true">
      <path d="M8 1 15.5 14.5H.5Z" />
      <path className="mark" d="M8 5.5v4.2M8 11.6v1.2" />
    </svg>
  );
}

const millimetres = new Intl.NumberFormat("en", { maximumFractionDigits: 2, useGrouping: false });

function Numbers({ report }: { report: Report }) {
  return (
    <>
      <p>Size: {report.total_size.map((size) => millimetres.format(size)).join(" x ")} mm</p>
      <p>{count(report.parts.length, "part")}</p>
      <p>{count(report.holes.length, "hole")}</p>
    </>
  );
}

const count = (number: number, thing: string) => `${number} ${thing}${number === 1 ? "" : "s"}`;
