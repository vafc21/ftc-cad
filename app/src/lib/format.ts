const millimetres = new Intl.NumberFormat("en", { maximumFractionDigits: 2, useGrouping: false });

/** At most two digits after the point. */
export const digits = (value: number) => millimetres.format(value);

/** Such as "60 x 40 x 6". */
export const sides = (size: readonly number[]) => size.map(digits).join(" x ");

/** Such as "1 hole" or "2 holes". */
export const count = (number: number, thing: string) => `${number} ${thing}${number === 1 ? "" : "s"}`;

/** Such as "4 min" or "1 h 5 min". `null` for less than a minute. */
export function minutes(ms: number): string | null {
  const all = Math.floor(ms / 60_000);
  if (all < 1) return null;
  const [hours, rest] = [Math.floor(all / 60), all % 60];
  return [hours > 0 && `${hours} h`, rest > 0 && `${rest} min`].filter(Boolean).join(" ");
}
