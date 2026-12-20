import { type ComponentProps, useId } from "react";

/** A request in flight keeps its button in the tab order, with a reason to wait. */
export function PendingButton({
  pending,
  reason = "Working",
  onClick,
  ...button
}: ComponentProps<"button"> & { pending: boolean; reason?: string }) {
  const id = useId();
  const description = button["aria-describedby"];
  return (
    <>
      <button
        {...button}
        aria-disabled={pending || button["aria-disabled"]}
        aria-busy={pending || undefined}
        aria-describedby={pending ? [description, id].filter(Boolean).join(" ") : description}
        onClick={pending ? (event) => event.preventDefault() : onClick}
      />
      {pending && <span id={id} hidden>{reason}</span>}
    </>
  );
}
