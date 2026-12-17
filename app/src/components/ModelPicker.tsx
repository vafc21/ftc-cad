import type { Effort } from "../lib/protocol";
import type { Workspace, WorkspaceState } from "../state/workspace";

interface Props {
  state: Pick<WorkspaceState, "models" | "model" | "effort">;
  workspace: Pick<Workspace, "choose">;
}

const SPEEDS: Record<Effort, string> = { medium: "Quick", high: "Normal", max: "Best" };

/** The user picks the model and the speed. The app never does. */
export function ModelPicker({ state: { models, model, effort }, workspace }: Props) {
  return (
    <div className="picks">
      <label>
        Model
        <select value={model ?? ""} onChange={(event) => workspace.choose({ model: event.target.value })}>
          {/* Never another model in its place: the user picks. */}
          <option value="" disabled hidden>
            Pick a model
          </option>
          {models.map(({ id, label }) => (
            <option key={id} value={id}>
              {label}
            </option>
          ))}
        </select>
      </label>
      <label>
        Speed
        <select value={effort} onChange={(event) => workspace.choose({ effort: event.target.value as Effort })}>
          {Object.entries(SPEEDS).map(([value, label]) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </select>
      </label>
      {effort === "max" && <p className="quiet">Best can take hours.</p>}
    </div>
  );
}
