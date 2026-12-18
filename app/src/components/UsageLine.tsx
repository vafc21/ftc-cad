import type { Model } from "../lib/serverClient";
import { type Usage, type UsageText, ftcCadUsageFor } from "../lib/usage";
import { useMinutes } from "./useMinutes";

/** How much is left for FTC CAD of the plan that the picked model counts on. */
export function UsageLine({ usage, model }: { usage: Usage | null; model: Model | undefined }) {
  const now = useMinutes(usage);
  if (!model) return <p className="usage">Usage shows when you pick a model</p>;
  const text = ftcCadUsageFor(usage, model, now);
  return (
    <p className={usageClass(text)}>
      {text.label} <UsageBar left={text.left} />
      <span>
        {text.amount !== null && <b>{text.amount}</b>} {text.rest}
      </span>
    </p>
  );
}

export const usageClass = ({ isLow, isOld }: Pick<UsageText, "isLow" | "isOld">) =>
  `usage${isLow ? " low" : ""}${isOld ? " old" : ""}`;

/** There is none if the number is not known: an empty one would look like nothing left. */
export function UsageBar({ left }: { left: number | null }) {
  if (left === null) return null;
  return (
    <span className="bar" aria-hidden="true">
      <i style={{ width: `${left}%` }} />
    </span>
  );
}
