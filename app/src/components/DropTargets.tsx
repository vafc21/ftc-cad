import { useEffect, useRef, useState } from "react";
import { projectNameOf, whyUnreadable } from "../lib/cadFiles";
import { type FileDrag, onFileDrags } from "../lib/fileDrops";
import { Icon } from "./Icons";

export interface DropRobot {
  name: string;
  /** Why nothing can be added to it now, or `null`. */
  why: string | null;
}

interface Props {
  /** The robot that is open. Without one, a drop makes a new project. */
  robot: DropRobot | null;
  /** Why no project can be made now, or `null`. */
  whyNotNew: string | null;
  onAdd: (paths: string[]) => void;
  onNew: (paths: string[]) => void;
  /** Files were dropped where they can't go: why, in words. */
  onRefused: (why: string) => void;
}

const DIALOG_OPEN = "Finish what is open in front first, then drop the file.";

const DROPPED_BEHIND = "Nothing was opened, because something else was open in front. Drop the file again.";

const isDialogOpen = () => document.querySelector("dialog[open]") !== null;
const whyRefused = (paths: string[]) => paths.map(whyUnreadable).find((why) => why !== null) ?? null;

/** "arm", or "arm and 2 more files". */
const namesOf = (paths: string[]) =>
  projectNameOf(paths[0]) + (paths.length > 1 ? ` and ${paths.length - 1} more file${paths.length > 2 ? "s" : ""}` : "");

/**
 * While CAD files are dragged over the window: what a drop will do, over everything. With a robot open there are
 * two places to drop them, which share the whole window, so that no drop falls between them. A drop is a shortcut:
 * the keyboard has "Start from a CAD file" and Import for the same.
 */
export function DropTargets({ robot, whyNotNew, onAdd, onNew, onRefused }: Props) {
  const box = useRef<HTMLDivElement>(null);
  const [drag, setDrag] = useState<{ paths: string[]; at: number } | null>(null);

  const refused = drag && whyRefused(drag.paths);
  const isBlocked = drag !== null && isDialogOpen();
  const targets = [
    ...(robot ? [{ id: "add", icon: "import" as const, title: `Add to ${robot.name}`, why: robot.why, take: onAdd }] : []),
    { id: "new", icon: "plus" as const, title: "New project", why: whyNotNew, take: onNew },
  ];
  /** Files that can't go anywhere are told in one place. */
  const whyNowhere = isBlocked
    ? DIALOG_OPEN
    : (refused ?? (targets.every(({ why }) => why !== null) ? targets[0].why : null));

  function hear(event: FileDrag) {
    if (event.type === "leave") return setDrag(null);
    // By the place alone, not by what is drawn there: a quick drop comes before the places are drawn.
    const at = Math.min(targets.length - 1, Math.max(0, Math.floor((event.x / innerWidth) * targets.length)));
    if (event.type === "over") return setDrag({ paths: event.paths, at });
    setDrag(null);
    // Over an open dialog nobody would see what came of it. This is seen once it is closed.
    const why = isDialogOpen() ? DROPPED_BEHIND : (whyRefused(event.paths) ?? targets[at].why);
    if (why !== null) onRefused(why);
    else targets[at].take(event.paths);
  }
  // One listener for the app's life, which always hears with the newest props.
  const newest = useRef(hear);
  newest.current = hear;
  useEffect(() => onFileDrags((event) => newest.current(event)), []);

  const isOver = drag !== null;
  useEffect(() => {
    if (isOver) box.current?.showPopover(); // over an open dialog too
  }, [isOver]);

  if (!drag) return null;
  return (
    <div className="drop" popover="manual" ref={box} role="status">
      {whyNowhere !== null ? (
        <div className="drop-target refused">
          <Icon name="alert" size={30} />
          <strong>{refused !== null && !isBlocked ? "This file can't be opened" : "Not now"}</strong>
          <span>{whyNowhere}</span>
        </div>
      ) : (
        targets.map(({ id, icon, title, why }, i) => (
          <div className={`drop-target${why ? " refused" : ""}`} data-over={(!why && drag.at === i) || undefined} key={id}>
            <Icon name={icon} size={30} />
            <strong>{title}</strong>
            <span>{why ?? (id === "new" ? `Named "${projectNameOf(drag.paths[0])}"` : namesOf(drag.paths))}</span>
          </div>
        ))
      )}
    </div>
  );
}
