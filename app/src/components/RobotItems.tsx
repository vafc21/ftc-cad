import { useEffect, useRef, useState } from "react";
import type { EngineError } from "../lib/engine";
import { isMesh, unitsOf } from "../lib/cadFiles";
import { count, digits, sides } from "../lib/format";
import { LIMIT_DEG, LIMIT_MM, type RobotItem, type Vec3, itemName } from "../lib/robot";
import { type FileReport, STAGE_WORDS, type Unit } from "../lib/robotFiles";
import type { ProjectInfo } from "../lib/serverClient";
import type { ItemView } from "../state/robot";
import { Icon } from "./Icons";

/** The reason that greys out every control that changes the robot, said once in the robot's toolbar. */
export const WHY_ID = "robot-why";

/** The id of an item's button in the list, where the focus goes back to when At closes. */
export const itemButtonId = (id: string) => `item-${id}`;

/** At's first field, where the focus goes when an item is picked. */
export const AT_FIRST_FIELD = "at-0";

/** Greyed out, but focusable, with the reason. */
export const greyed = (isGreyed: boolean, reason: string | null) =>
  isGreyed ? { "aria-disabled": true as const, "aria-describedby": reason ?? undefined } : {};

/** Such as "0:05" or "2:14". */
export function clock(ms: number): string {
  const seconds = Math.max(0, Math.floor(ms / 1000));
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
}

/** Such as 45 for 45 %, 0 while the size isn't known yet. */
export const percent = (done: number, total: number) => (total > 0 ? Math.min(100, Math.floor((done * 100) / total)) : 0);

/** "Intake v7" for a subsystem, by the project's current name; the file's name for a file. */
const labelOf = (item: RobotItem, projects: ProjectInfo[]) =>
  item.kind === "subsystem" ? `${itemName(item, projects)} v${item.version}` : item.name;

/** This computer's time, again each second while `isTicking`. */
export function useNow(isTicking: boolean): number {
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    if (!isTicking) return;
    setNow(Date.now());
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [isTicking]);
  return now;
}

interface ItemsProps {
  /** The robot project's name. */
  name: string;
  items: RobotItem[];
  views: Record<string, ItemView>;
  /** Why the 3D view can't show an item, by its id. */
  refused: Record<string, EngineError>;
  projects: ProjectInfo[];
  picked: string | null;
  /** Why this person may not change the robot, or `null`. */
  why: string | null;
  onPick: (id: string | null) => void;
  onRetry: (id: string) => void;
  onUseNewer: (id: string, latest: number) => void;
}

/** Each item of the robot over the 3D view, with its size, or what is being done to show it. */
export function RobotItems({ name, items, views, refused, projects, picked, why, onPick, onRetry, onUseNewer }: ItemsProps) {
  const now = useNow(items.some(({ id }) => views[id]?.step === "converting"));
  return (
    <details className="parts items" open>
      <summary title={name}>
        <Icon name="layers" /><span>{name}</span><Icon name="down" size={14} />
      </summary>
      <ul aria-label={count(items.length, "item")}>
        {items.map((item) => {
          const label = labelOf(item, projects);
          const view = views[item.id];
          const size = view?.step === "shown" ? view.size : null;
          const latest = item.kind === "subsystem" ? projects.find(({ id }) => id === item.project)?.latest : undefined;
          const problem = view?.step === "failed" ? view.error : view?.step === "shown" ? refused[item.id] : undefined;
          const working = view && workWords(view, item, label, now);
          return (
            <li key={item.id}>
              <button
                type="button"
                id={itemButtonId(item.id)}
                className="item"
                aria-pressed={item.id === picked}
                title={size ? `${label} · ${sides(size)} mm` : label}
                onClick={() => onPick(item.id === picked ? null : item.id)}
              >
                <Icon name={item.kind === "file" ? "cube" : "layers"} size={15} />
                <span className="name">{label}</span>
                {size && (
                  <span className="dimensions">
                    <span className="for-readers"> · </span>
                    {sides(size)} mm
                    {view?.step === "shown" && view.report && isMesh(view.report) && <span className="mesh"> · mesh</span>}
                  </span>
                )}
              </button>
              {working && <p className="item-state">{working}</p>}
              {problem && (
                <div className="item-state failed">
                  <Icon name="alert" size={14} />
                  <p>{problem.message}</p>
                  {view?.step === "failed" && (
                    <button type="button" onClick={() => onRetry(item.id)}>
                      Try again
                    </button>
                  )}
                </div>
              )}
              {item.kind === "subsystem" && latest !== undefined && latest > item.version && (
                <div className="item-state">
                  <p>{itemName(item, projects)} has a newer kept version</p>
                  <button type="button" {...greyed(why !== null, WHY_ID)} onClick={() => why === null && onUseNewer(item.id, latest)}>
                    Use it
                  </button>
                </div>
              )}
            </li>
          );
        })}
      </ul>
    </details>
  );
}

/** What is being done to show the item, in words. `null` once it is shown or failed. */
function workWords(view: ItemView, item: RobotItem, label: string, now: number): string | null {
  switch (view.step) {
    case "getting":
      return `Getting ${item.name} from the server: ${percent(view.done, view.total)} %`;
    case "converting":
      return `${STAGE_WORDS[view.stage]} · ${clock(now - view.since)}`;
    case "making":
      return `Making ${label}`;
    default:
      return null;
  }
}

const FIELDS = [
  { label: "X", unit: "mm", limit: LIMIT_MM },
  { label: "Y", unit: "mm", limit: LIMIT_MM },
  { label: "Z", unit: "mm", limit: LIMIT_MM },
  { label: "Turn X", unit: "°", limit: LIMIT_DEG },
  { label: "Turn Y", unit: "°", limit: LIMIT_DEG },
  { label: "Turn Z", unit: "°", limit: LIMIT_DEG },
];

/** A number as people type it: "25", "-15.5", ".5", "+3". */
const NUMBER = /^[-+]?(\d+(\.\d*)?|\.\d+)$/;

interface AtProps {
  item: RobotItem;
  /** As the list shows it. */
  projects: ProjectInfo[];
  /** Why this person may not move or remove it, or `null`. */
  why: string | null;
  /** What the engine measured of a file, once it is shown. */
  file?: FileReport;
  onMove: (at: Vec3, turn: Vec3) => void;
  /** Reads the file in other units; `null`: as when it was imported. */
  onReadIn?: (unit: Unit | null) => void;
  onRemove: () => void;
  onClose: () => void;
}

/**
 * Where the picked item is: X, Y, Z in mm and a turn about each axis in degrees. A number is taken with
 * Enter or on leaving its field; Escape closes the panel and forgets what wasn't taken.
 */
export function AtPanel({ item, projects, why, file, onMove, onReadIn, onRemove, onClose }: AtProps) {
  const units = file ? unitsOf(file) : null;
  const values = [...item.at, ...item.turn];
  const [texts, setTexts] = useState(() => values.map(digits));
  const [problems, setProblems] = useState<(string | null)[]>(() => values.map(() => null));
  /** The values the fields were last given, so that only a field whose value changed is given it again. */
  const given = useRef(values);
  /** Escape closes without taking what was typed, also as the field loses the focus. */
  const isClosing = useRef(false);
  const key = values.join(" ");
  useEffect(() => {
    const before = given.current;
    given.current = values;
    setTexts((now) => now.map((text, i) => (values[i] !== before[i] ? digits(values[i]) : text)));
    setProblems((now) => now.map((problem, i) => (values[i] !== before[i] ? null : problem)));
  }, [key]); // `key` holds the values

  const setProblem = (i: number, problem: string | null) =>
    setProblems((now) => now.map((old, j) => (j === i ? problem : old)));

  function take(i: number) {
    if (why !== null) return;
    const { limit } = FIELDS[i];
    const typed = texts[i].trim().replace(/^−/, "-");
    if (!NUMBER.test(typed)) return setProblem(i, "Type a number.");
    const value = Number(typed);
    if (Math.abs(value) > limit) return setProblem(i, `Use a number from -${limit} to ${limit}.`);
    setProblem(i, null);
    if (value === values[i]) return;
    const next = values.map((old, j) => (j === i ? value : old));
    onMove(next.slice(0, 3) as Vec3, next.slice(3) as Vec3);
  }

  return (
    <section
      className="at"
      aria-labelledby="at-title"
      onKeyDown={(event) => {
        if (event.key !== "Escape") return;
        event.preventDefault();
        isClosing.current = true;
        onClose();
      }}
    >
      <div className="head">
        <h2 id="at-title">At</h2>
        <CloseButton onClick={onClose} />
      </div>
      <p className="quiet picked-name" title={labelOf(item, projects)}>
        {labelOf(item, projects)}
      </p>
      <div className="fields">
        {FIELDS.map(({ label, unit }, i) => {
          const id = `at-${i}`;
          return (
            <div className="field" key={label}>
              <label htmlFor={id}>{label}</label>
              <span className="number">
                <input
                  id={id}
                  inputMode="decimal"
                  autoComplete="off"
                  spellCheck={false}
                  value={texts[i]}
                  readOnly={why !== null}
                  aria-disabled={why !== null || undefined}
                  aria-invalid={problems[i] !== null || undefined}
                  aria-describedby={problems[i] !== null ? `${id}-problem` : why !== null ? WHY_ID : undefined}
                  onChange={(event) => setTexts((now) => now.map((text, j) => (j === i ? event.target.value : text)))}
                  onKeyDown={(event) => event.key === "Enter" && take(i)}
                  onBlur={() => !isClosing.current && texts[i] !== digits(values[i]) && take(i)}
                />
                <span className="unit">{unit}</span>
              </span>
            </div>
          );
        })}
      </div>
      {problems.map(
        (problem, i) =>
          problem !== null && (
            <p className="problem" id={`at-${i}-problem`} key={i}>
              {problem}
            </p>
          ),
      )}
      {units && (
        <div className="units">
          <p className="quiet">{units.said}</p>
          {units.other && (
            <button type="button" {...greyed(why !== null, WHY_ID)} onClick={() => why === null && onReadIn?.(units.other!.unit)}>
              {units.other.label}
            </button>
          )}
        </div>
      )}
      <button type="button" className="remove" {...greyed(why !== null, WHY_ID)} onClick={() => why === null && onRemove()}>
        <Icon name="trash" />Remove from the robot
      </button>
    </section>
  );
}

export function CloseButton({ onClick }: { onClick: () => void }) {
  return (
    <button type="button" className="tool close" aria-label="Close" title="Close" onClick={onClick}>
      <Icon name="close" />
    </button>
  );
}
