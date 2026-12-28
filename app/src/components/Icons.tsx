// All artwork is local. The label next to each glyph names the action.
const paths = {
  folder: "M3 18V6a1 1 0 0 1 1-1h5l2 2h9a1 1 0 0 1 1 1v2H6L3 18l3-8h16l-3 9H4a1 1 0 0 1-1-1Z",
  cube: "m12 2 9 5v10l-9 5-9-5V7zM3 7l9 5 9-5m-9 5v10M7.5 4.5l9 5",
  layers: "m12 3 10 5-10 5L2 8zM2 12l10 5 10-5M2 16l10 5 10-5",
  ruler: "M2 15 15 2l7 7L9 22zm4-4 3 3m0-6 2 2m1-5 3 3",
  bore: "M20.5 12a8.5 8.5 0 1 1-17 0 8.5 8.5 0 1 1 17 0ZM12 1v6m0 10v6M1 12h6m10 0h6",
  team: "M14 8a4 4 0 1 1-8 0 4 4 0 1 1 8 0ZM2 20v-1c0-3 3-4 8-4s8 1 8 4v1M17 4.5a4 4 0 0 1 0 7m3 4q2 1 2 4",
  person: "M16 8a4 4 0 1 1-8 0 4 4 0 1 1 8 0ZM4 20v-1c0-3 3-4 8-4s8 1 8 4v1",
  invite: "M13 8a4 4 0 1 1-8 0 4 4 0 1 1 8 0ZM2 20v-1c0-3 3-4 7-4s7 1 7 4v1M19 7v6m-3-3h6",
  settings: "m10 2-.6 2.3-2.7 1.6-2.3-.6-2 3.4L4 10.4v3.2l-1.6 1.7 2 3.4 2.3-.6 2.7 1.6.6 2.3h4l.6-2.3 2.7-1.6 2.3.6 2-3.4-1.6-1.7v-3.2l1.6-1.7-2-3.4-2.3.6-2.7-1.6L14 2zM15.4 12a3.4 3.4 0 1 1-6.8 0 3.4 3.4 0 1 1 6.8 0Z",
  laptop: "M4 16V5h16v11m-16 0h16l2 3H2z",
  export: "M12 3v12m-5-5 5 5 5-5M4 15v5h16v-5",
  import: "M14 3H6v18h12V7zm0 0v4h4M12 10v7m-3-3 3 3 3-3",
  plus: "M5 12h14M12 5v14",
  search: "M17 10.5a6.5 6.5 0 1 1-13 0 6.5 6.5 0 1 1 13 0ZM15.2 15.2 21 21",
  close: "M6 6l12 12M6 18 18 6",
  down: "m6 9 6 6 6-6",
  next: "m9 6 6 6-6 6",
  forward: "M4 12h16m-6-6 6 6-6 6",
  send: "M12 20V4m-7 7 7-7 7 7",
  stop: "M6 6h12v12H6z",
  check: "m4 12 5 5L20 6",
  undo: "M8 5 3 10l5 5m-5-5h11a6 6 0 0 1 6 6v2",
  history: "M3 5v5h5M3 10a9 9 0 1 1 1 7m8-10v5l3 2",
  refresh: "M3 5v6h6M3 11a9 9 0 0 1 16-5m2 13v-6h-6m6 0a9 9 0 0 1-16 5",
  steps: "M4 4h4v4H4zM16 16h4v4h-4zM6 8v6a4 4 0 0 0 4 4h6M12 5h8m-8 4h5",
  cpu: "M5 5h14v14H5zM9 9h6v6H9zM9 2v3m6-3v3M9 19v3m6-3v3M2 9h3m-3 6h3m14-6h3m-3 6h3",
  assistant: "M3 6q0-2 2-2h14q2 0 2 2v10q0 2-2 2H9l-5 4v-4H3zm4 3 2.5 2.5L7 14m6 0h4",
  key: "M14 13a6 6 0 1 0-3-3l-9 9v3h5v-3h3v-3h2ZM17 7h.01",
  copy: "M8 8h12v13H8zM4 16H3V3h12v1",
  trash: "M3 6h18M9 6V3h6v3M6 6l1 15h10l1-15m-8 4v7m4-7v7",
  edit: "m4 15 12-12 5 5L9 20l-6 1zm9-9 5 5",
  lock: "M5 10h14v11H5zm3 0V7a4 4 0 0 1 8 0v3m-4 4v3",
  clock: "M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0ZM12 7v5l3 2",
  mail: "M3 5h18v14H3zm0 1 9 7 9-7",
  alert: "M12 3 2 20h20zM12 9v4m0 3.5v.1",
};

export type IconName = keyof typeof paths;

export function Icon({ name, size = 16 }: { name: IconName; size?: number }) {
  return (
    <svg className={`icon i-${name}`} width={size} height={size} viewBox="0 0 24 24" aria-hidden="true"
      fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinejoin="round" strokeLinecap="round">
      <path d={paths[name]} />
    </svg>
  );
}

/** A split hexagonal collar seen from above. */
export function Mark() {
  return (
    <svg className="mark" width="28" height="30" viewBox="0 0 28 30" fill="currentColor" aria-hidden="true">
      <path d="M14 0 27 7.5l-6 3.46-7-4.04-7 4.04v8.08l7 4.04 7-4.04 6 3.46L14 30 1 22.5v-15Z" />
      <path d="M1 7.5 7 11v8l7 4v7L1 22.5Z" fill="var(--mark-shade)" />
      <path d="m10 12.7 4-2.3 4 2.3v4.6l-4 2.3-4-2.3Z" />
    </svg>
  );
}

/** A two-hole plate with construction lines, illustrating the example prompt. */
export function PlateSketch() {
  return (
    <svg className="sketch" viewBox="0 0 200 124" fill="none" stroke="currentColor" strokeLinejoin="round" aria-hidden="true">
      <g opacity=".55">
        <path d="M20 49 4 41m76-22L64 11M9 44l60-30M6 40l6 8m54-38 6 8M120 109l16 8m44-38 16 8m-65 27 60-30m-63 26 6 8m54-38 6 8" />
        <path d="M20 59 80 29l100 50M80 19v10M20 40v28m160-10v27M120 92v24" strokeDasharray="3 3" />
      </g>
      <g strokeWidth="1.65">
        <path d="m20 49 60-30 100 50-60 30Z" fill="currentColor" fillOpacity=".08" />
        <path d="m20 49 100 50v10L20 59Z" fill="currentColor" fillOpacity=".23" />
        <path d="m120 99 60-30v10l-60 30Z" fill="currentColor" fillOpacity=".13" />
        <ellipse cx="67" cy="42.5" rx="8" ry="4.2" />
        <ellipse cx="133" cy="75.5" rx="8" ry="4.2" />
      </g>
      <path d="m44 31 111 55.5M56 48l22-11m44 44 22-11" strokeDasharray="6 3 1 3" />
    </svg>
  );
}
