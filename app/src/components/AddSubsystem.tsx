import { useRef } from "react";
import type { ProjectInfo } from "../lib/serverClient";
import { Icon } from "./Icons";
import { WHY_ID, greyed } from "./RobotItems";

interface Props {
  projects: ProjectInfo[];
  /** Why this person may not change the robot, or `null`. */
  why: string | null;
  onAdd: (project: ProjectInfo) => void;
}

/** The button and its list of the team's subsystem projects. Escape or a click elsewhere closes the list. */
export function AddSubsystem({ projects, why, onAdd }: Props) {
  const menu = useRef<HTMLDivElement>(null);
  const subsystems = projects.filter(({ kind }) => kind === "subsystem");
  return (
    <>
      <button type="button" className="add-subsystem" popoverTarget={why === null ? "add-subsystem" : undefined}
        {...greyed(why !== null, WHY_ID)}>
        <Icon name="plus" />Add a subsystem
      </button>
      <div
        className="menu add-menu"
        id="add-subsystem"
        popover="auto"
        role="dialog"
        aria-label="Add a subsystem"
        ref={menu}
        onToggle={(event) => event.newState === "open" && menu.current?.querySelector("button")?.focus()}
      >
        {subsystems.length > 0 ? (
          <ul>
            {subsystems.map((project) => (
              <li key={project.id}>
                <button
                  type="button"
                  onClick={() => {
                    menu.current?.hidePopover();
                    onAdd(project);
                  }}
                >
                  <Icon name="layers" />
                  <span>{project.name}</span>
                </button>
              </li>
            ))}
          </ul>
        ) : (
          <p className="quiet">There are no subsystem projects yet.</p>
        )}
      </div>
    </>
  );
}
