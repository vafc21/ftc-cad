import type { ComponentProps } from "react";

/** A request in flight keeps its button in the tab order. Its changed label says that it is busy. */
export function PendingButton({ pending, onClick, ...button }: ComponentProps<"button"> & { pending: boolean }) {
  return (
    <button
      {...button}
      aria-disabled={pending || button["aria-disabled"]}
      onClick={pending ? (event) => event.preventDefault() : onClick}
    />
  );
}
