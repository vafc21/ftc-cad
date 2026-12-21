import { memo, useEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
import { count, sides } from "../lib/format";
import { UNREADABLE } from "../lib/robot";
import type { ProjectInfo } from "../lib/serverClient";
import type { RobotEditor, RobotState } from "../state/robot";
import { ModelView } from "../view/ModelView";
import type { Shown, ViewItem } from "../view/Viewer";
import { AddSubsystem } from "./AddSubsystem";
import { FailedIcon } from "./FailedIcon";
import { Icon } from "./Icons";
import { IMPORT_STAGE_ID, ImportProgress, chooseStepFile } from "./ImportProgress";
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
}

const KEEPING_ID = "robot-keeping";
const UNREADABLE_ID = "robot-unreadable";

/** The editor tells its own failures; anything else is a fault of the app. */
const report = (error: unknown) => console.error(error);

/** Every item of a robot project at its place in one 3D view, the list of items, and their place in numbers. */
export const RobotDesign = memo(function RobotDesign({
  name,
  editor,
  projects,
  whyNotChange: why,
  hasViewHelp,
  onViewTurned,
  onGotLatest,
}: Props) {
  const state = useSyncExternalStore(editor.subscribe, editor.getState);
  const { doc, views, picked, keeping, notice, canKeep, importing } = state;
  const [shown, setShown] = useState<Shown | null>(null);
  /** The notice that was closed; a new one shows again. */
  const [closed, setClosed] = useState<RobotState["notice"]>(null);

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
  const isWorking = isKeeping || isPlacing || isImporting || Object.values(views).some(({ step }) => step !== "shown" && step !== "failed");
  /** Said in the toolbar, as it greys out Keep, for as long as it does: the notice can be closed. */
  const tellsUnreadable = !canKeep && mayChange;
  const pickedItem = doc.items.find(({ id }) => id === picked);
  const shownNotice = notice !== closed && !(tellsUnreadable && notice?.text === UNREADABLE) ? notice : null;

  // When the import ends or is cancelled, its Cancel goes away: the focus goes back to Import.
  const wasImporting = useRef(isImporting);
  useEffect(() => {
    if (wasImporting.current && !isImporting && document.activeElement === document.body) importButton.current?.focus();
    wasImporting.current = isImporting;
  }, [isImporting]);

  /** While the file dialog is open, Import opens no second one. */
  const isChoosing = useRef(false);
  async function importStep() {
    if (cannotImport || isChoosing.current) return;
    isChoosing.current = true;
    const path = await chooseStepFile().catch(report);
    isChoosing.current = false;
    if (path) await editor.importFile(path).catch(report);
  }

  async function getLatest() {
    await editor.getLatest().catch(report);
    onGotLatest?.();
  }

  /** At gets the focus when an item is picked, so its numbers are one key away. */
  function pick(id: string | null) {
    editor.pick(id);
    if (id === null) return;
    requestAnimationFrame(() => {
      const first = document.getElementById(AT_FIRST_FIELD) as HTMLInputElement | null;
      first?.focus();
      first?.select(); // as Tab would: a number typed now replaces it
    });
  }

  /** The focus goes back to the item in the list. */
  function closeAt(id: string) {
    document.getElementById(itemButtonId(id))?.focus();
    editor.pick(null);
  }

  return (
    <>
      <div className="export">
        <button type="button" className={isChanged ? undefined : "primary"}>
          <Icon name="export" />Export STEP
        </button>
      </div>

      <main className="middle robot">
        {isWorking && <div className="progress" />}
        <div className="robot-bar">
          <button type="button" ref={importButton} {...greyed(cannotImport, mayChange ? IMPORT_STAGE_ID : WHY_ID)}
            onClick={() => void importStep()}>
            <Icon name="import" />Import
          </button>
          <AddSubsystem projects={projects} why={why} onAdd={(project) => void editor.addSubsystem(project).catch(report)} />
          {why !== null && (
            <p className="why" id={WHY_ID}>
              {why}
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
          <ModelView items={items} onPlaced={setShown} hasHelp={hasViewHelp} onTurned={onViewTurned} />
          {importing && <ImportProgress importing={importing} onCancel={() => editor.cancelImport()} />}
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
              onMove={(at, turn) => editor.move(pickedItem.id, at, turn)}
              onRemove={() => editor.remove(pickedItem.id)}
              onClose={() => closeAt(pickedItem.id)}
            />
          )}
        </div>

        {shownNotice && (
          <div className="message" role={shownNotice.isProblem ? "alert" : "status"}>
            {shownNotice.isProblem ? <FailedIcon /> : <Icon name="check" />}
            <p>{shownNotice.text}</p>
            {shownNotice.canGetLatest && (
              <button type="button" onClick={() => void getLatest()}>
                Get latest
              </button>
            )}
            <CloseButton onClick={() => setClosed(shownNotice)} />
          </div>
        )}
      </main>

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
      </footer>
    </>
  );
});
