import { type SubmitEvent, useEffect, useId, useRef, useState } from "react";
import { Icon } from "./Icons";

interface Props {
  /** The robot has a placed subsystem, so "Only my new parts" has something in it. */
  hasSubsystems: boolean;
  /** Meshes of the robot that can't go into a STEP file, and why, as the end of a sentence. */
  leftOut?: { id: string; name: string; why: string }[];
  /** Meshes that can: as bodies of flat faces. */
  faceted?: { id: string; name: string }[];
  /** `whole`: the whole robot with the new parts, else only the new parts. Told once the dialog has closed. */
  onExport: (whole: boolean) => void;
  /** Cancel or Escape. */
  onClose: () => void;
}

const CHOICES = [
  { value: "only", label: "Only my new parts", help: "The subsystems you placed, at their places on the robot." },
  { value: "whole", label: "The whole robot with my new parts", help: "This can take a few minutes." },
] as const;

/**
 * Export STEP in a robot project: only the new parts (the default), or the whole robot with them. Moving
 * between the choices changes nothing until Export. Without a subsystem, "Only my new parts" is greyed.
 */
export function ExportDialog({ hasSubsystems, leftOut = [], faceted = [], onExport, onClose }: Props) {
  const dialog = useRef<HTMLDialogElement>(null);
  const id = useId();
  const [isWhole, setIsWhole] = useState(!hasSubsystems);
  /** What Export chose; `null` while the dialog closes by Cancel or Escape. */
  const chosen = useRef<boolean | null>(null);

  useEffect(() => {
    if (!dialog.current!.open) dialog.current!.showModal();
    dialog.current!.querySelector<HTMLInputElement>("input:checked")?.focus();
  }, []);

  function exportChosen(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault();
    chosen.current = isWhole;
    dialog.current!.close();
  }

  return (
    <dialog
      className="dialog"
      ref={dialog}
      aria-labelledby={`${id}-title`}
      onClose={() => (chosen.current === null ? onClose() : onExport(chosen.current))}
    >
      <form onSubmit={exportChosen} noValidate>
        <h2 id={`${id}-title`}>
          <Icon name="export" size={20} />Export STEP
        </h2>
        <div className="scroll">
          <fieldset className="choices export-choices" role="radiogroup" aria-labelledby={`${id}-title`}>
            {CHOICES.map(({ value, label, help }) => {
              const isGreyed = value === "only" && !hasSubsystems;
              const describedBy = isGreyed ? `${id}-${value}-help ${id}-why` : `${id}-${value}-help`;
              return (
                <div className="choice" key={value}>
                  <input
                    type="radio"
                    id={`${id}-${value}`}
                    name={`${id}-choice`}
                    value={value}
                    checked={isWhole === (value === "whole")}
                    // A greyed choice can be reached, so that its reason is heard, but never chosen.
                    onChange={() => !isGreyed && setIsWhole(value === "whole")}
                    aria-disabled={isGreyed || undefined}
                    aria-describedby={describedBy}
                  />
                  <label htmlFor={`${id}-${value}`}>{label}</label>
                  <span className="help" id={`${id}-${value}-help`}>
                    {help}
                  </span>
                  {isGreyed && (
                    <span className="help why" id={`${id}-why`}>
                      Add a subsystem first.
                    </span>
                  )}
                </div>
              );
            })}
          </fieldset>
          {/* Before exporting, and only for the choice they matter to. Said as the choice changes. */}
          <div className="left-out" role="status">
            {isWhole && leftOut.length > 0 && (
              <>
                <p>
                  <Icon name="alert" size={15} />
                  {leftOut.length === 1 ? "This item will be missing from the STEP file:" : "These items will be missing from the STEP file:"}
                </p>
                <ul>
                  {leftOut.map(({ id, name, why }) => (
                    <li key={id}>
                      <b>{name}</b>: {why}
                    </li>
                  ))}
                </ul>
              </>
            )}
            {isWhole && faceted.length > 0 && (
              <p className="quiet">
                {faceted.map(({ name }) => name).join(", ")}: {faceted.length === 1 ? "a mesh, so it has" : "meshes, so they have"} flat
                faces instead of round ones.
              </p>
            )}
          </div>
        </div>
        <div className="buttons">
          <button type="button" onClick={() => dialog.current!.close()}>
            Cancel
          </button>
          <button type="submit" className="primary">
            <Icon name="export" />Export
          </button>
        </div>
      </form>
    </dialog>
  );
}
