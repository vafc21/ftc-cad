import { type KeyboardEvent, useEffect, useId, useLayoutEffect, useRef, useState, useSyncExternalStore } from "react";
import { openPartPage } from "../lib/partPage";
import { type Asked, type Part, VENDORS, VENDOR_LABELS, asked, countLine, fileSize, isAsked, pageOf } from "../lib/parts";
import type { RobotItem } from "../lib/robot";
import { count } from "../lib/format";
import {
  type PartJob,
  type PartsLibrary as Library,
  type PartsState,
  type PlacedPart,
  ROBOT_FULL,
  partWords,
} from "../state/parts";
import { Icon } from "./Icons";
import { CloseButton, WHY_ID, clock, greyed, useNow } from "./RobotItems";

const FULL_ID = "parts-full";
const OTHER_SHOP = "Only goBILDA and REV links work here. For another shop, save its STEP file and use Import.";
const NOT_LISTED = "The list doesn't show this part.";

const NOTHING = () => () => {};
/** The library's state, or `null` without a library. */
export const useParts = (library: Library | undefined): PartsState | null =>
  useSyncExternalStore(library?.subscribe ?? NOTHING, () => library?.getState() ?? null);

/** Whether the part that came last still stands where it was put. */
export const isWherePlaced = (placed: PlacedPart | null, items: RobotItem[]): placed is PlacedPart =>
  placed !== null && items.some(({ id, at }) => id === placed.id && at.every((mm, i) => mm === placed.at[i]));

const jobId = (id: string) => `part-job-${id}`;
const addId = (key: string) => `add-part-${key}`;

interface Props {
  library: Library;
  /** Why this person may not change the robot, or `null`. The sentence is in the robot's toolbar. */
  why: string | null;
  /** Why the server can't be reached, or `null`. */
  whyOffline: string | null;
  /** The robot takes no more items. */
  isFull: boolean;
  items: RobotItem[];
  picked: string | null;
  onClose: () => void;
}

/**
 * goBILDA's and REV's parts, in the assistant's place, so that the 3D view shows each part as it comes. It stays
 * open for the next one. The list is one stop for Tab: the arrow keys go through it, and up from its first part
 * is the search. Escape closes it, which stops no part.
 */
export function PartsLibrary({ library, why, whyOffline, isFull, items, picked, onClose }: Props) {
  const state = useParts(library)!;
  const { text, vendor, list, isAsking } = state;
  const id = useId();
  const search = useRef<HTMLInputElement>(null);
  const results = useRef<HTMLUListElement>(null);
  /** The part whose buttons Tab reaches. */
  const [active, setActive] = useState(0);
  const parts = "parts" in list ? list.parts : [];
  const by = asked(text);
  const isAnswered = !isAsking && list.step === "found" && list.text === text.trim();
  const isOffered = isAnswered && "is" in by && !parts.some((part) => isAsked(part, by));
  const cannotAdd = why !== null ? WHY_ID : isFull ? FULL_ID : null;

  useEffect(() => library.open(whyOffline), [library, whyOffline]);
  useEffect(() => {
    search.current!.focus();
    search.current!.select(); // what was typed last time is replaced by typing
  }, []);
  useEffect(() => setActive(0), [text, vendor]);

  /** What had the focus. A button that goes with its part gives the focus to the search. */
  const focused = useRef<Element | null>(null);
  useLayoutEffect(() => {
    if (!focused.current || focused.current.isConnected || document.activeElement !== document.body) return;
    focused.current = null;
    search.current!.focus();
  });

  const add = (what: Part | string) => cannotAdd === null && library.add(what);

  function focusPart(index: number) {
    const buttons = results.current?.querySelectorAll<HTMLElement>(".add") ?? [];
    if (index < 0 || buttons.length === 0) return search.current!.focus();
    const at = Math.min(index, buttons.length - 1);
    setActive(at);
    buttons[at].focus();
    buttons[at].closest("li")!.scrollIntoView({ block: "nearest" });
  }

  /** Enter in the search adds what can only be one part. Of several, it goes to the first. */
  function enter() {
    if (list.step === "old") return library.search(); // it can't get a part either
    if (list.step === "offline" || !("is" in by)) {
      if (!isAnswered) library.search(); // without the server, the list is there at once
      const { list: now, isAsking: isLate } = library.getState();
      if (isLate || !("parts" in now) || now.parts.length === 0) return;
      return now.parts.length === 1 ? add(now.parts[0]) : focusPart(0);
    }
    add(parts.find((part) => isAsked(part, by)) ?? text);
  }

  function onSearchKey(event: KeyboardEvent) {
    if (event.nativeEvent.isComposing || (event.key !== "Enter" && event.key !== "ArrowDown")) return;
    event.preventDefault();
    if (event.key === "Enter") enter();
    else if (parts.length > 0) focusPart(0);
  }

  function onListKey(event: KeyboardEvent) {
    const to = { ArrowDown: active + 1, ArrowUp: active - 1, Home: 0, End: parts.length - 1 }[event.key];
    if (to === undefined) return;
    event.preventDefault();
    focusPart(to);
  }

  return (
    <section
      className="library"
      role="dialog"
      aria-labelledby={`${id}-title`}
      onFocus={(event) => (focused.current = event.target)}
      onKeyDown={(event) => {
        if (event.key !== "Escape" || event.nativeEvent.isComposing) return;
        event.preventDefault();
        onClose();
      }}
    >
      <div className="head">
        <h2 id={`${id}-title`}>
          <Icon name="cube" size={18} />Parts library
        </h2>
        <CloseButton onClick={onClose} />
      </div>
      <div className="find">
        <div className="search">
          <Icon name="search" />
          <input
            ref={search}
            aria-label="Search for a part"
            placeholder="Name, part number or link"
            autoComplete="off"
            spellCheck={false}
            enterKeyHint="search"
            maxLength={500}
            value={text}
            onChange={(event) => library.type(event.target.value)}
            onKeyDown={onSearchKey}
          />
        </div>
        <fieldset className="speed">
          <legend className="for-readers">Vendor</legend>
          {[null, ...VENDORS].map((of) => (
            <label key={of ?? "all"}>
              <input type="radio" className="for-readers" name={`${id}-vendor`} checked={vendor === of} onChange={() => library.choose(of)} />
              {of === null ? "All" : VENDOR_LABELS[of]}
            </label>
          ))}
        </fieldset>
        {isAsking && <div className="progress" />}
      </div>

      <div className="found">
        <p className="quiet" role="status">
          {statusWords(state, by, isOffered)}
        </p>
        {isFull && why === null && (
          <p className="quiet" id={FULL_ID}>
            {ROBOT_FULL}
          </p>
        )}
        {list.step === "failed" && (
          <div className="item-state failed" role="alert">
            <Icon name="alert" size={14} />
            <p>{list.message}</p>
            <button type="button" onClick={() => library.search()}>
              Try again
            </button>
          </div>
        )}
        {isOffered && <Offer library={library} by={by} cannotAdd={cannotAdd} onGet={() => add(text)} />}
        {parts.length > 0 ? (
          <ul className="results" aria-label={listName(state)} ref={results} onKeyDown={onListKey}>
            {parts.map((part, index) => (
              <Result
                key={part.key}
                part={part}
                job={library.jobOf(part)}
                cannotAdd={cannotAdd}
                isActive={index === Math.min(active, parts.length - 1)}
                onFocus={() => setActive(index)}
                onAdd={() => add(part)}
              />
            ))}
          </ul>
        ) : (
          <NothingFound state={state} by={by} />
        )}
      </div>

      <OnTheWay library={library} items={items} picked={picked} />
      <p className="quiet note">
        <Icon name="lock" size={14} />Vendor files are for the team only. Don't pass them on.
      </p>
    </section>
  );
}

const listName = ({ list }: PartsState) =>
  list.step === "offline" ? "Parts on this laptop" : list.step === "found" && list.text === "" ? "The team's parts" : "Parts";

/** What the list is, in one line. */
function statusWords({ list, catalogue, isAsking, vendor, text }: PartsState, by: Asked, isOffered: boolean): string | null {
  switch (list.step) {
    case "none":
      return isAsking ? "Searching" : null;
    case "failed":
      return null; // it is an alert
    case "old":
      return "The team's server needs its update before it can find parts.";
    case "offline": {
      const hasNone = list.parts.length === 0 && vendor === null && text.trim() === "";
      return `${list.why} Only parts already on this laptop can be used${hasNone ? ", and it has none yet" : ""}.`;
    }
    case "found":
      if (list.text === "") return countLine(catalogue, vendor);
      if (by.kind === "other_link") return OTHER_SHOP;
      if (isOffered) return NOT_LISTED;
      if (list.parts.length === 0) return `No ${list.vendor === null ? "" : `${VENDOR_LABELS[list.vendor]} `}part matches "${list.text}".`;
      if (list.total > list.parts.length) return `The first ${list.parts.length} of ${list.total} parts. Type more to see fewer.`;
      return count(list.total, "part");
  }
}

/** What to do next, where the parts would be. */
function NothingFound({ state: { list, text }, by }: { state: PartsState; by: Asked }) {
  if (list.step === "offline" && text.trim() !== "") return <p className="quiet nothing">No part on this laptop matches.</p>;
  if (list.step !== "found") return null;
  if (list.text === "") return <p className="quiet nothing">The team has no parts yet. Type a name to find the first one.</p>;
  if (by.kind !== "words") return null;
  return <p className="quiet nothing">Paste its part number or product link here to get exactly that part.</p>;
}

/** The one part that was typed as a number or link, when the list doesn't show it. */
function Offer({ library, by, cannotAdd, onGet }: { library: Library; by: Asked; cannotAdd: string | null; onGet: () => void }) {
  if (!("is" in by)) return null;
  const job = library.jobOf(by.text);
  const isOnItsWay = job !== undefined && job.step.at !== "failed";
  const from = VENDOR_LABELS[by.vendor];
  return (
    <button type="button" className="get" {...greyed(isOnItsWay || cannotAdd !== null, job && isOnItsWay ? jobId(job.id) : cannotAdd)} onClick={onGet}>
      <Icon name="plus" />
      {by.kind === "number" ? `Get ${by.text} from ${from}` : `Get the part at this link from ${from}`}
    </button>
  );
}

interface ResultProps {
  part: Part;
  /** While it is on its way. */
  job: PartJob | undefined;
  cannotAdd: string | null;
  isActive: boolean;
  onFocus: () => void;
  onAdd: () => void;
}

function Result({ part, job, cannotAdd, isActive, onFocus, onAdd }: ResultProps) {
  const isOnItsWay = job !== undefined && job.step.at !== "failed"; // Add tries a failed one again
  const page = pageOf(part);
  const tabIndex = isActive ? undefined : -1;
  const label = VENDOR_LABELS[part.vendor];
  return (
    <li onFocus={onFocus}>
      <p className="name" title={part.name}>
        {part.name}
      </p>
      <p className="facts-of-part">
        {part.sku !== null && part.sku !== part.name && <span className="number">{part.sku}</span>}
        {page === null ? (
          <span>{label}</span>
        ) : (
          <button type="button" className="link" tabIndex={tabIndex} title={`Open ${label}'s page in the browser`}
            aria-label={`${label}: open the page of ${part.name}`} onClick={() => openPartPage(page)}>
            {label}
          </button>
        )}
        {part.files.length > 0 && (
          <span className="has">
            <Icon name="check" size={13} />Team has it
          </span>
        )}
      </p>
      <button type="button" className="add" id={addId(part.key)} tabIndex={tabIndex} aria-label={`Add ${part.name}`}
        {...greyed(isOnItsWay || cannotAdd !== null, cannotAdd ?? (job ? jobId(job.id) : null))} onClick={() => !isOnItsWay && onAdd()}>
        <Icon name="plus" size={14} />Add
      </button>
    </li>
  );
}

/** The parts on their way, and where the last one stands: in the library, or under the 3D view while it is closed. */
export function OnTheWay({ library, items, picked }: Pick<Props, "library" | "items" | "picked">) {
  const { jobs, placed } = useParts(library)!;
  const now = useNow(jobs.some(isMoving));
  const isNew = isWherePlaced(placed, items);
  if (jobs.length === 0 && !isNew) return null;
  return (
    <div className="on-the-way">
      {jobs.length > 0 && (
        <ul aria-label="On the way">
          {jobs.map((job) => (
            <Job key={job.id} job={job} library={library} now={now} />
          ))}
        </ul>
      )}
      {isNew && (
        <div className="placed">
          <Icon name="check" size={14} />
          <p>
            <strong>{placed.name}</strong>
            <span>{placedWords(placed, picked)}</span>
          </p>
        </div>
      )}
    </div>
  );
}

const isMoving = ({ step }: PartJob) => step.at !== "failed" && step.at !== "choosing";

const placedWords = ({ id, isBeside }: PlacedPart, picked: string | null) =>
  `${isBeside ? "It stands beside the robot." : "It is in the robot."} ${picked === id ? "Type its place under At to move it." : "Pick it in the list to move it."}`;

function Job({ job, library, now }: { job: PartJob; library: Library; now: number }) {
  const { id, name, part, step, since } = job;
  const files = useRef<HTMLDivElement>(null);
  const isChoosing = step.at === "choosing";
  // The question comes to who still waits for it, not to who types something else by now.
  useEffect(() => {
    const from = document.activeElement;
    if (isChoosing && (from === document.body || (part && from?.id === addId(part.key)))) files.current?.querySelector("button")?.focus();
  }, [isChoosing]);

  const words = partWords(step);
  return (
    <li>
      <p className="name" title={name}>
        {name}
      </p>
      {step.at === "failed" ? (
        <div className="item-state failed" role="alert">
          <Icon name="alert" size={14} />
          <p id={jobId(id)}>{words}</p>
          <button type="button" onClick={() => library.retry(id)}>
            Try again
          </button>
        </div>
      ) : (
        <p className="state">
          <span id={jobId(id)}>{words}</span>
          {isMoving(job) && ` · ${clock(now - since)}`}
        </p>
      )}
      {step.at === "asking" && <p className="quiet patience">The first time can take a minute or two.</p>}
      {isChoosing && (
        <div className="files" ref={files}>
          {step.files.map((file) => (
            <button type="button" key={file.file} onClick={() => library.pickFile(id, file)}>
              {file.name}, {fileSize(file.bytes)}
            </button>
          ))}
        </div>
      )}
      {!isMoving(job) && (
        <button type="button" className="tool close" aria-label={`Dismiss ${name}`} title="Dismiss" onClick={() => library.dismiss(id)}>
          <Icon name="close" size={14} />
        </button>
      )}
    </li>
  );
}

/** For screen readers: what happens to the newest part, without the seconds and percents. Always there, or its first words are lost. */
export function PartsSaid({ library, items, picked }: Pick<Props, "library" | "items" | "picked">) {
  const { jobs, placed } = useParts(library)!;
  const job = jobs.at(-1);
  let said: string | null = null;
  if (job && job.step.at !== "failed") said = `${job.name}: ${partWords(job.step).replace(/: \d+ %$/, "")}`;
  else if (!job && isWherePlaced(placed, items)) said = `${placed.name}: ${placedWords(placed, picked)}`;
  return (
    <p className="for-readers" role="status">
      {said}
    </p>
  );
}
