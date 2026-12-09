const paths = {
  book: "M5 4h12a2 2 0 0 1 2 2v14H6a3 3 0 0 1-3-3V6a2 2 0 0 1 2-2Zm-2 13a3 3 0 0 1 3-3h13M8 8h7",
  page: "M6 3h8l4 4v14H6zM14 3v5h5M9 12h6m-6 4h6",
  check: "m5 12 4 4L19 6",
  play: "m8 5 12 7-12 7Z",
  image: "M4 5h16v14H4zM4 16l5-5 4 4 3-3 4 4M15 8h.01",
  view: "M2 12s4-6 10-6 10 6 10 6-4 6-10 6-10-6-10-6Zm13 0a3 3 0 1 1-6 0 3 3 0 0 1 6 0Z",
  shield: "M12 3 4 6v5c0 5 3 8 8 10 5-2 8-5 8-10V6l-8-3Zm-4 9 2.5 2.5L16 9",
  screen: "M3 5h18v12H3zm9 12v4m-4 0h8M8 12l2-2 2 2 4-4",
  layers: "m12 3 9 5-9 5-9-5 9-5ZM3 12l9 5 9-5M3 16l9 5 9-5",
  edit: "m15 5 4 4m-2-6 4 4L9 19l-5 1 1-5L17 3Z",
  chevron: "m6 9 6 6 6-6",
} as const;

export function OutlineIcon({ kind }: { kind: keyof typeof paths }) {
  return <svg viewBox="0 0 24 24" fill={kind === "play" ? "currentColor" : "none"} stroke="currentColor"
    strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={paths[kind]} /></svg>;
}
