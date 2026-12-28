import { save } from "@tauri-apps/plugin-dialog";
import { memo, useEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
import { isMesh, leftOutWhy } from "../lib/cadFiles";
import { type ExportState, toEngineError } from "../lib/engine";
import { count, fileName, sides } from "../lib/format";
import { MAX_ITEMS, type RobotItem, UNREADABLE, itemName } from "../lib/robot";
import { type ExportItem, STAGE_WORDS, type Stage, exportRobot } from "../lib/robotFiles";
import type { ProjectInfo } from "../lib/serverClient";
import type { PartsLibrary as Library } from "../state/parts";
import type { RobotEditor, RobotState } from "../state/robot";
import { ModelView } from "../view/ModelView";
import type { Shown, ViewItem } from "../view/Viewer";
import { AddSubsystem } from "./AddSubsystem";
import { ExportDialog } from "./ExportDialog";
import { FailedIcon } from "./FailedIcon";
import { Icon } from "./Icons";
import { IMPORT_STAGE_ID, ImportProgress, chooseCadFiles } from "./ImportProgress";
import { OnTheWay, PartsLibrary, PartsSaid, isWherePlaced, useParts } from "./PartsLibrary";
import { AT_FIRST_FIELD, AtPanel, CloseButton, RobotItems, WHY_ID, greyed, itemButtonId, percent } from "./RobotItems";

interface Props {
  /** Of the robot project. Another one needs another React `key` too. */
  id: string;
  name: string;
  editor: RobotEditor;
  /** The team's projects: subsystems to add, and their current names and newest versions. */
  projects: ProjectInfo[];
  /** Why this person may not change the robot (Import, Add, move, remove, Keep), or `null`. */
  whyNotChange: string | null;
  /** The 3D view says how to use the mouse. */
  hasViewHelp: boolean;
  /** The user turned the 3D view. */
  onViewTurned: () => void;
  /** The newest kept version was opened after a conflict, so the project no longer offers it. */
  onGotLatest?: () => void;
  /**
   * This project's export, kept outside, so that a whole-robot export goes on being told after another
   * project was opened and this one again. `onExported` gets the change to make to it.
   */
  exported?: RobotExport | null;
  onExported?: (id: string, change: (now: RobotExport | null) => RobotExport | null) => void;
  /** This robot's goBILDA and REV parts (state/parts.ts), and why the server can't be asked for them now. */
  parts?: Library;
  whyOffline?: string | null;
}

/** An export of the robot, with the stage the engine is at. */
export type RobotExport = ExportState & { stage?: Stage };

const KEEPING_ID = "robot-keeping";
const UNREADABLE_ID = "robot-unreadable";
const EXPORTING_ID = "robot-exporting";
const WHY_NOT_EXPORT_ID = "robot-why-not-export";

/** The editor tells its own failures; anything else is a fault of the app. */
const report = (error: unknown) => console.error(error);

/** The files of the robot that are meshes, with why each can't go into a STEP file (`null`: it can). */
const meshesOf = (items: RobotItem[], views: RobotState["views"]) =>
  items.flatMap(({ id, name }) => {
    const view = views[id];
    return view?.step === "shown" && view.report && isMesh(view.report) ? [{ id, name, why: leftOutWhy(view.report) }] : [];
  });

const NO_BODIES = "There is nothing to export: these meshes can't go into a STEP file.";

/**
 * What Rust exports: only the subsystems, unless `whole`; by their projects' current names. The meshes that can't go
 * into a STEP file are left out, which the export dialog has said.
 */
const exportItems = (items: RobotItem[], projects: ProjectInfo[], whole: boolean, leftOut: Set<string>) =>
  items.flatMap((item): ExportItem[] => {
    const { at, turn } = item;
    if (item.kind === "subsystem") {
      return [{ kind: "subsystem", projectId: item.project, version: item.version, name: itemName(item, projects), at, turn }];
    }
    return whole && !leftOut.has(item.id) ? [{ kind: "file", sha256: item.file, name: item.name, at, turn }] : [];
  });

/** Every item of a robot project at its place in one 3D view, the list of items, and their place in numbers. */
export const RobotDesign = memo(function RobotDesign({
  id,
  name,
  editor,
  projects,
  whyNotChange: why,
  hasViewHelp,
  onViewTurned,
  onGotLatest,
  exported: keptExport,
  onExported,
  parts,
  whyOffline = null,
}: Props) {
  const state = useSyncExternalStore(editor.subscribe, editor.getState);
  const { doc, views, picked, keeping, notice, canKeep, importing } = state;
  const [shown, setShown] = useState<Shown | null>(null);
  /** The notice that was closed; a new one shows again. */
  const [closed, setClosed] = useState<RobotState["notice"]>(null);
  const exportButton = useRef<HTMLButtonElement>(null);
  const [isAskingExport, setIsAskingExport] = useState(false);
  const [ownExport, setOwnExport] = useState<RobotExport | null>(null);
  const exported = onExported ? (keptExport ?? null) : ownExport;

  const partsState = useParts(parts);
  const placed = partsState?.placed ?? null;
  const [isPartsOpen, setIsPartsOpen] = useState(false);
  const partsButton = useRef<HTMLButtonElement>(null);

  /** The same array while nothing in it changes, so the view only moves what moved. */
  const items = useMemo(
    () =>
      doc.items.flatMap((item): ViewItem[] => {
        const view = views[item.id];
        return view?.step === "shown" ? [{ key: item.id, glb: view.glb, isFile: view.isFile, at: item.at, turn: item.turn }] : [];
      }),
    [doc, views],
  );

  const mayChange = why === null;
  const isImporting = importing !== null;
  const cannotImport = !mayChange || isImporting;
  const importButton = useRef<HTMLButtonElement>(null);
  const isChanged = editor.isChanged();
  const isKeeping = keeping !== null;
  const keepingWords =
    keeping?.step === "sending"
      ? `Sending ${keeping.name} to the server: ${percent(keeping.done, keeping.total)} %`
      : keeping
        ? "Keeping"
        : null;
  const cannotKeep = !mayChange || isKeeping || !canKeep;
  const whyNotKeep = !mayChange ? WHY_ID : !canKeep ? UNREADABLE_ID : isKeeping ? KEEPING_ID : null;
  // A big model is read by the 3D view after its item is ready, which takes seconds.
  const isPlacing = items.some(({ key }) => !shown || !(key in shown.boxes || key in shown.refused));
  const isExporting = exported?.step === "saving";
  const exportingWords = isExporting ? STAGE_WORDS[exported.stage ?? "write"] : null;
  const meshes = meshesOf(doc.items, views);
  const leftOut = meshes.flatMap(({ why, ...mesh }) => (why === null ? [] : [{ ...mesh, why }]));
  // Rust exports what showing each item made: its converted file, or its placed subsystem.
  const whyNotExport =
    doc.items.length === 0
      ? isImporting && why !== null
        ? why // a new robot whose file is still opening: one reason for everything
        : "There is nothing to export."
      : doc.items.some((item) => views[item.id]?.step !== "shown")
        ? "Wait until every part of the robot is shown, then export again."
        : leftOut.length === doc.items.length
          ? NO_BODIES
          : null;
  const cannotExport = isExporting || whyNotExport !== null;
  const isWorking =
    isKeeping || isExporting || isPlacing || isImporting || partsState?.jobs.some(({ step }) => !["failed", "choosing"].includes(step.at)) || Object.values(views).some(({ step }) => step !== "shown" && step !== "failed");
  /** Said in the toolbar, as it greys out Keep, for as long as it does: the notice can be closed. */
  const tellsUnreadable = !canKeep && mayChange;
  const pickedItem = doc.items.find(({ id }) => id === picked);
  const pickedView = pickedItem && views[pickedItem.id];
  const shownNotice = notice !== closed && !(tellsUnreadable && notice?.text === UNREADABLE) ? notice : null;

  // When the import ends or is cancelled, its Cancel goes away: the focus goes back to Import.
  const wasImporting = useRef(isImporting);
  useEffect(() => {
    if (wasImporting.current && !isImporting && document.activeElement === document.body) importButton.current?.focus();
    wasImporting.current = isImporting;
  }, [isImporting]);

  /** While the file dialog is open, Import opens no second one. */
  const isChoosing = useRef(false);
  async function importFiles() {
    if (cannotImport || isChoosing.current) return;
    isChoosing.current = true;
    const paths = await chooseCadFiles("Import CAD files").catch(report);
    isChoosing.current = false;
    if (paths?.length) await editor.importFiles(paths).catch(report);
  }

  async function getLatest() {
    await editor.getLatest().catch(report);
    onGotLatest?.();
  }

  // A part that came while the library was closed: its place can be typed at once, unless the user is elsewhere by now.
  const lastPlaced = useRef(placed?.id);
  useEffect(() => {
    const isNew = placed !== null && placed.id !== lastPlaced.current;
    lastPlaced.current = placed?.id;
    const isFree = document.activeElement === document.body || document.activeElement === partsButton.current;
    if (isNew && !isPartsOpen && isFree && placed.id === editor.getState().picked) focusAt();
  }, [placed]);

  function closeParts() {
    setIsPartsOpen(false);
    if (isWherePlaced(placed, doc.items) && placed.id === picked) focusAt();
    else partsButton.current?.focus();
  }

  /** At gets the focus when an item is picked, so its numbers are one key away. */
  function pick(id: string | null) {
    editor.pick(id);
    if (id !== null) focusAt();
  }

  function focusAt() {
    requestAnimationFrame(() => {
      const first = document.getElementById(AT_FIRST_FIELD) as HTMLInputElement | null;
      first?.focus();
      first?.select(); // as Tab would: a number typed now replaces it
    });
  }

  /** From the export as it is then: it may end after another project was opened. */
  function setExported(change: RobotExport | null | ((now: RobotExport | null) => RobotExport | null)) {
    const update = typeof change === "function" ? change : () => change;
    if (onExported) onExported(id, update);
    else setOwnExport(update);
  }

  function closeExport() {
    setIsAskingExport(false);
    exportButton.current?.focus();
  }

  /** The robot as it is on screen, with the change that isn't kept yet, and the subsystems' current names. */
  async function exportAs(whole: boolean) {
    closeExport();
    setExported({ step: "saving" });
    try {
      const path = await save({
        title: "Export STEP",
        defaultPath: `${fileName(name)}.step`,
        filters: [{ name: "STEP file", extensions: ["step", "stp"] }],
      });
      if (path === null) return setExported(null);
      const isUnsaved = editor.isChanged();
      const { doc, views } = editor.getState();
      const without = new Set(meshesOf(doc.items, views).flatMap(({ id, why }) => (why === null ? [] : [id])));
      const items = exportItems(doc.items, projects, whole, without);
      await exportRobot(id, name, items, whole, path, (stage) =>
        setExported((now) => (now?.step === "saving" ? { step: "saving", stage } : now)),
      );
      setExported({ step: "saved", path, isUnsaved });
    } catch (thrown) {
      const error = toEngineError(thrown);
      // Nothing says "Stopped.": a cancelled export just ends.
      setExported(error.kind === "cancelled" ? null : { step: "failed", error });
    }
  }

  /** The focus goes back to the item in the list. */
  function closeAt(id: string) {
    document.getElementById(itemButtonId(id))?.focus();
    editor.pick(null);
  }

  return (
    <>
      <div className="export">
        <button
          type="button"
          ref={exportButton}
          className={isChanged ? undefined : "primary"}
          {...greyed(cannotExport, isExporting ? EXPORTING_ID : whyNotExport === why ? WHY_ID : WHY_NOT_EXPORT_ID)}
          onClick={() => !cannotExport && setIsAskingExport(true)}
        >
          <Icon name="export" />Export STEP
        </button>
      </div>
      {isAskingExport && (
        <ExportDialog
          hasSubsystems={doc.items.some(({ kind }) => kind === "subsystem")}
          leftOut={leftOut}
          faceted={meshes.filter(({ why }) => why === null)}
          onExport={(whole) => void exportAs(whole)}
          onClose={closeExport}
        />
      )}

      <main className="middle robot">
        {isWorking && <div className="progress" />}
        <div className="robot-bar">
          <button type="button" ref={importButton} {...greyed(cannotImport, mayChange ? IMPORT_STAGE_ID : WHY_ID)}
            onClick={() => void importFiles()}>
            <Icon name="import" />Import
          </button>
          <AddSubsystem projects={projects} why={why} onAdd={(project) => void editor.addSubsystem(project).catch(report)} />
          {parts && (
            <button type="button" ref={partsButton} aria-haspopup="dialog" aria-expanded={isPartsOpen} {...greyed(!mayChange, WHY_ID)}
              onClick={() => mayChange && (isPartsOpen ? closeParts() : setIsPartsOpen(true))}>
              <Icon name="plus" />Add a part
            </button>
          )}
          {why !== null && (
            <p className="why" id={WHY_ID}>
              {why}
            </p>
          )}
          {whyNotExport && whyNotExport !== why && !isExporting && (
            <p className="why" id={WHY_NOT_EXPORT_ID}>
              {whyNotExport}
            </p>
          )}
          {tellsUnreadable && (
            <p className="why problem" id={UNREADABLE_ID} role="alert">
              {UNREADABLE}
            </p>
          )}
          {(isChanged || !mayChange || isKeeping) && (
            <span className="keep-undo">
              <button type="button" {...greyed(!mayChange || isKeeping, !mayChange ? WHY_ID : KEEPING_ID)}
                onClick={() => mayChange && !isKeeping && editor.undo()}>
                <Icon name="undo" />Undo
              </button>
              <button type="button" className="primary" {...greyed(cannotKeep, whyNotKeep)}
                onClick={() => !cannotKeep && void editor.keep().catch(report)}>
                <Icon name="check" />Keep
              </button>
            </span>
          )}
        </div>

        <div className="robot-view">
          <ModelView items={items} onPlaced={setShown} reveal={placed?.id} hasHelp={hasViewHelp} onTurned={onViewTurned} />
          {doc.items.length > 0 && (
            <RobotItems
              name={name}
              items={doc.items}
              views={views}
              refused={shown?.refused ?? {}}
              projects={projects}
              picked={picked}
              why={why}
              onPick={pick}
              onRetry={(id) => editor.retry(id)}
              onUseNewer={(id, latest) => editor.useNewer(id, latest)}
            />
          )}
          {pickedItem && (
            <AtPanel
              key={pickedItem.id}
              item={pickedItem}
              projects={projects}
              why={why}
              file={pickedView?.step === "shown" ? pickedView.report : undefined}
              onReadIn={(unit) => void editor.readIn(pickedItem.id, unit).catch(report)}
              onMove={(at, turn) => editor.move(pickedItem.id, at, turn)}
              onRemove={() => editor.remove(pickedItem.id)}
              onClose={() => closeAt(pickedItem.id)}
            />
          )}
        </div>

        <ImportProgress importing={importing} onCancel={() => editor.cancelImport()} />
        {parts && !isPartsOpen && <OnTheWay library={parts} items={doc.items} picked={picked} />}
        {parts && <PartsSaid library={parts} items={doc.items} picked={picked} />}
        {shownNotice && (
          <div className="message" role={shownNotice.isProblem ? "alert" : "status"}>
            {shownNotice.isProblem ? <FailedIcon /> : <Icon name="check" />}
            <p>{shownNotice.text}</p>
            {shownNotice.canGetLatest && (
              <button type="button" onClick={() => void getLatest()}>
                Get latest
              </button>
            )}
            {shownNotice.readIn && mayChange && (
              <button type="button" className="read-in" onClick={() => void editor.readIn(shownNotice.readIn!.id, shownNotice.readIn!.unit).catch(report)}>
                {shownNotice.readIn.label}
              </button>
            )}
            <CloseButton onClick={() => setClosed(shownNotice)} />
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
            <Icon name="check" />
            <p>
              Saved to {exported.path}
              {exported.isUnsaved && " (with the change that isn't kept yet)"}
            </p>
            <CloseButton onClick={() => setExported(null)} />
          </div>
        )}
      </main>
      {parts && isPartsOpen && (
        <PartsLibrary library={parts} why={why} whyOffline={whyOffline} isFull={doc.items.length >= MAX_ITEMS} items={doc.items}
          picked={picked} onClose={closeParts} />
      )}

      <footer className="bottom">
        {shown?.box && (
          <p>
            <Icon name="ruler" />Size: {sides(shown.box.max.clone().sub(shown.box.min).toArray())} mm
          </p>
        )}
        <p><Icon name="layers" />{count(doc.items.length, "item")}</p>
        {keepingWords && (
          <p className="state" role="status" id={KEEPING_ID}>
            {keepingWords}
          </p>
        )}
        {exportingWords && (
          <p className="state" role="status" id={EXPORTING_ID}>
            {exportingWords}
          </p>
        )}
      </footer>
    </>
  );
});
