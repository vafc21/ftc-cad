/** Checks that data from outside has the shape that its type promises. */

export type Check<T> = (value: unknown) => value is T;

export const text: Check<string> = (value) => typeof value === "string";
export const flag: Check<boolean> = (value) => typeof value === "boolean";
export const number: Check<number> = (value): value is number => Number.isFinite(value);
export const whole: Check<number> = (value): value is number => Number.isInteger(value);

export const matches =
  (pattern: RegExp): Check<string> =>
  (value): value is string =>
    text(value) && pattern.test(value);

export const oneOf =
  <const T extends string>(...values: T[]): Check<T> =>
  (value): value is T =>
    values.includes(value as T);

/** The server leaves out what is not set. */
export const maybe =
  <T>(check: Check<T>): Check<T | null | undefined> =>
  (value): value is T | null | undefined =>
    value === undefined || value === null || check(value);

export const list =
  <T>(item: Check<T>): Check<T[]> =>
  (value): value is T[] =>
    Array.isArray(value) && value.every(item);

const isObject = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);

export const table =
  <T>(item: Check<T>): Check<Record<string, T>> =>
  (value): value is Record<string, T> =>
    isObject(value) && Object.values(value).every(item);

/** Other fields than those of `shape` are allowed. */
export const object =
  <T>(shape: { [K in keyof T]-?: Check<T[K]> }): Check<T> =>
  (value): value is T =>
    isObject(value) && Object.entries<Check<unknown>>(shape).every(([name, check]) => check(value[name]));
