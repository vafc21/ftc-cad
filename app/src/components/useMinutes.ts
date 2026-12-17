import { useEffect, useState } from "react";

/** The time now. The component is drawn again once a minute, counted from `start`. */
export function useMinutes(start: unknown): number {
  const [, count] = useState(0);
  useEffect(() => {
    const timer = setInterval(() => count((minutes) => minutes + 1), 60_000);
    return () => clearInterval(timer);
  }, [start]);
  return Date.now();
}
