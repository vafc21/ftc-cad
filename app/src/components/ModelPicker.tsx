import { type KeyboardEvent, type RefObject, useEffect, useRef, useState } from "react";
import { flushSync } from "react-dom";
import { type ModelRow, modelTable } from "../lib/models";
import type { Effort } from "../lib/protocol";
import type { Model } from "../lib/serverClient";
import { CHANGE_SHARE, type ShareRow, type Usage, ftcCadRows, ftcCadSummary } from "../lib/usage";
import type { Workspace, WorkspaceState } from "../state/workspace";
import { UsageBar, usageClass } from "./UsageLine";
import { useMinutes } from "./useMinutes";
import { Icon } from "./Icons";

interface Props {
  state: Pick<WorkspaceState, "models" | "model" | "effort" | "usage">;
  workspace: Pick<Workspace, "choose" | "refreshUsage">;
  /** What the running job uses, as far as the app knows. */
  running?: { model?: string; effort?: Effort };
  /** The list opens above this block. */
  dock: RefObject<HTMLElement | null>;
  message: RefObject<HTMLElement | null>;
}

export const SPEEDS: Record<Effort, string> = { medium: "Quick", high: "Normal", max: "Best" };
const GAP = 8;
/** If there is less room above the block, the list may cover its upper part, but never the message. */
const MIN_HEIGHT = 240;

/** The user picks the model and the speed. The app never does, and recommends none. */
export function ModelPicker({ state, workspace, running, dock, message }: Props) {
  const { models, model, effort, usage } = state;
  const list = useRef<HTMLDivElement>(null);
  const [isOpen, setIsOpen] = useState(false);
  const picked = models.find(({ id }) => id === model);
  const isForNext = !!picked && !!running?.model && (running.model !== model || running.effort !== effort);

  useEffect(() => {
    if (!isOpen) return;
    // The block can grow or shrink under the open list, when a job ends for example.
    const place = () => placeAbove(list.current!, dock.current!, message.current!);
    const size = new ResizeObserver(place);
    size.observe(dock.current!);
    window.addEventListener("resize", place);
    return () => {
      size.disconnect();
      window.removeEventListener("resize", place);
    };
  }, [isOpen, dock, message]);

  /** Filled and in its place before it is seen. */
  function beforeToggle(willBeOpen: boolean) {
    flushSync(() => setIsOpen(willBeOpen));
    if (willBeOpen) placeAbove(list.current!, dock.current!, message.current!);
  }

  function opened() {
    void workspace.refreshUsage();
    const radios = [...list.current!.querySelectorAll<HTMLInputElement>("input[name=model]")];
    (radios.find(({ checked }) => checked) ?? radios[0])?.focus();
  }

  function close() {
    if (list.current!.matches(":popover-open")) list.current!.hidePopover();
    message.current!.focus();
  }

  function pick(id: string) {
    if (id !== model) workspace.choose({ model: id });
    close();
  }

  function pickWithEnter(event: KeyboardEvent) {
    if (event.key === "Escape") {
      event.preventDefault(); // closed here, so that the focus goes back to the message
      return close();
    }
    if (event.key !== "Enter") return;
    event.preventDefault();
    const { name, value } = event.target as HTMLInputElement;
    if (name === "model") pick(value);
    else close();
  }

  return (
    <>
      <button type="button" className="model" popoverTarget="models">
        <Icon name="cpu" />
        <span className="for-readers">Model and speed: </span>
        <span className="name">
          {isForNext && "Next: "}
          {picked?.label ?? "Pick a model"} <span className="quiet">{SPEEDS[effort]}</span>
        </span>
        <Icon name="down" size={14} />
      </button>
      <div
        className="models"
        id="models"
        popover="auto"
        role="dialog"
        aria-label="Model and speed"
        ref={list}
        onBeforeToggle={(event) => beforeToggle(event.newState === "open")}
        onToggle={(event) => event.newState === "open" && opened()}
        onKeyDown={pickWithEnter}
      >
        {isOpen && (
          <>
            <fieldset className="speed">
              <legend className="for-readers">Speed</legend>
              {Object.entries(SPEEDS).map(([value, label]) => (
                <label key={value}>
                  <input
                    type="radio"
                    className="for-readers"
                    name="speed"
                    value={value}
                    checked={value === effort}
                    onChange={() => workspace.choose({ effort: value as Effort })}
                  />
                  {label}
                </label>
              ))}
            </fieldset>
            <Summary usage={usage} models={models} />
            <Models models={models} model={model} effort={effort} workspace={workspace} onPick={pick} />
            {usage && usage.plans.length > 0 ? (
              <Plans usage={usage} models={models} />
            ) : (
              <p className="plans quiet">Left on your plans: usage not known</p>
            )}
          </>
        )}
      </div>
    </>
  );
}

/**
 * Over the panel, which leaves the top bar free. If there is too little room, it scrolls inside: then
 * it is "cramped", which fades the bottom edge. What is left stays at the top.
 */
function placeAbove(list: HTMLElement, dock: HTMLElement, message: HTMLElement): void {
  const { top, right } = dock.getBoundingClientRect();
  const panel = dock.closest(".assistant")?.getBoundingClientRect().top ?? 0;
  const isLow = top - panel - 2 * GAP < MIN_HEIGHT;
  const bottom = isLow ? message.getBoundingClientRect().top : top - GAP;
  list.style.bottom = `${innerHeight - bottom}px`;
  list.style.right = `${innerWidth - right}px`;
  list.style.maxHeight = `${bottom - panel - GAP}px`;
  list.classList.remove("cramped");
  list.classList.toggle("cramped", list.scrollHeight > list.clientHeight + 1);
}

/** Read out in full below, so only for the eye. */
function Summary({ usage, models }: { usage: Usage | null; models: Model[] }) {
  const now = useMinutes(usage);
  const summary = ftcCadSummary(usage, models, now);
  if (!summary) return null;
  const { entries, age, isOld } = summary;
  return (
    <p className={isOld ? "summary small old" : "summary small"} aria-hidden="true">
      Left for FTC CAD:{" "}
      {entries.map(({ name, amount }, i) => (
        <span key={name}>
          {i > 0 && " · "}
          {name} <b>{amount}</b>
        </span>
      ))}
      {age && ` · ${age}`}
    </p>
  );
}

interface ModelsProps {
  models: Model[];
  model: string | null;
  effort: Effort;
  workspace: Props["workspace"];
  onPick: (id: string) => void;
}

function Models({ models, model, effort, workspace, onPick }: ModelsProps) {
  if (models.length === 0) return <p className="quiet">The list of models has not arrived yet.</p>;
  const { hasRanks, rows, note } = modelTable(models, effort);
  return (
    <>
      <fieldset className={hasRanks ? "table" : "table plain"}>
        <legend className="for-readers">Model</legend>
        {hasRanks && (
          <div className="heads" aria-hidden="true">
            <i>Rank</i>
            <i>Model</i>
            <i>Score</i>
          </div>
        )}
        {rows.map((row) => (
          <label
            className="row"
            key={row.model.id}
            onClick={(event) => {
              // A click on the row ends the search. The arrow keys click too, but on the button inside.
              if (event.target instanceof HTMLInputElement) return;
              event.preventDefault();
              onPick(row.model.id);
            }}
          >
            <input
              type="radio"
              className="for-readers"
              name="model"
              value={row.model.id}
              checked={row.model.id === model}
              aria-label={hasRanks ? spoken(row) : row.model.label}
              onChange={() => workspace.choose({ model: row.model.id })}
            />
            {hasRanks && <span className={row.score ? "rank" : "rank none"}>{row.rank}</span>}
            <span className="name">{row.model.label}{row.model.id === model && <Icon name="check" size={14} />}</span>
            {hasRanks && <span className={row.score ? "score" : "score none"}>{row.score ?? "not scored yet"}</span>}
          </label>
        ))}
      </fieldset>
      {note && <p className="small">{note}</p>}
    </>
  );
}

function spoken({ model, rank, score }: ModelRow): string {
  if (score) return `${model.label}, rank ${rank}, score ${score.replace("≈", "about")}`;
  return `${model.label},${rank === "New" ? " new," : ""} not scored yet`;
}

function Plans({ usage, models }: { usage: Usage; models: Model[] }) {
  const now = useMinutes(usage);
  const { title, rows, plans, checked } = ftcCadRows(usage, models, now);
  return (
    <div className="plans">
      <p>{title}</p>
      {rows.map((row, i) => (
        <Row key={i} row={row} />
      ))}
      {plans && <p className="small">{plans}</p>}
      {(checked || plans) && (
        <p className="small">
          {checked}
          {/* Only an older server has no shares, and nothing to change. */}
          {plans && (
            <>
              {checked && " "}
              <span className="command" tabIndex={0} title={CHANGE_SHARE.command}>
                {CHANGE_SHARE.text}
              </span>
            </>
          )}
        </p>
      )}
    </div>
  );
}

/** Two lines: the label, the bar and the amount, then the detail. At the share, one line in words. */
function Row({ row }: { row: ShareRow }) {
  if (row.text) return <p className={`${usageClass(row)} line${row.isUsedUp ? " used-up" : ""}`}>{row.text}</p>;
  return (
    <p className={usageClass(row)}>
      <span className="name">{row.label}</span>
      <UsageBar left={row.left} />
      {row.amount !== null && <b>{row.amount}</b>}
      {row.detail && <span className={row.amount === null ? "wide" : "detail"}>{row.detail}</span>}
    </p>
  );
}
