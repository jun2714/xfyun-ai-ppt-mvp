type Dict = Record<string, unknown>;

export type MatchCard = { id: string; caption: string; image?: string };
export type ClassroomMatching = {
  id: string;
  title: string;
  cue: string;
  objects: MatchCard[];
  clues: MatchCard[];
  pairs: ReadonlyMap<string, string>;
};

const record = (value: unknown): Dict | undefined =>
  value && typeof value === "object" && !Array.isArray(value) ? value as Dict : undefined;
const copy = (value: unknown): string =>
  typeof value === "string" ? value.replace(/\s+/g, " ").trim() : "";

// The game is an enhancement to a verified native classroom slide, not a way
// to infer answers from scrolling position, generated pictures or speaker notes.
export function getClassroomMatching(slide: {
  layout?: string; layout_group?: string; html_content?: string | null;
  content: unknown; ui?: unknown;
} | null): ClassroomMatching | null {
  if (slide?.layout !== "classroom_cards_matching_6" ||
      slide.layout_group !== "classroom-game" || copy(slide.html_content)) return null;
  const content = record(slide.content);
  const contract = record(content?.__content_contract__);
  if (!contract || contract.classroom_mapping_version !== 1 ||
      contract.preserve_visible_copy !== true || contract.classroom_role !== "matching" ||
      contract.interaction_type !== "match" || contract.visual_audience !== "child") return null;
  const id = copy(contract.activity_id);
  const title = copy(contract.screen_title);
  const cue = copy(contract.screen_instruction);
  const points = Array.isArray(contract.screen_points) ? contract.screen_points.map(copy) : [];
  const components = record(slide.ui)?.components;
  if (!id || !title || points.length !== 6 || points.some((point) => !point) ||
      new Set(points).size !== 6 || !Array.isArray(components)) return null;

  const elementsIn = (id: string) => {
    const matches = components.map(record).filter((component) => component?.id === id);
    const elements = matches.length === 1 ? matches[0]?.elements : undefined;
    return Array.isArray(elements) ? elements.map(record) : [];
  };
  const matchesRenderedCopy = (id: string, name: string, expected: string) => {
    const elements = elementsIn(id).filter((element) => element?.type === "text" && element.name === name);
    const runs = elements.length === 1 ? elements[0]?.runs : undefined;
    return Array.isArray(runs) &&
      copy(runs.map((run: unknown) => record(run)?.text ?? "").join("")) === expected;
  };
  // Both the stored card and the visible editable text must agree. Old
  // teacher edits must not be replaced by a game with outdated answers.
  if (copy(record(content?.heading)?.title) !== title || !matchesRenderedCopy("heading", "title", title) ||
      copy(record(content?.invitation)?.cue) !== cue || !matchesRenderedCopy("invitation", "cue", cue)) return null;
  const cards: MatchCard[] = [];
  for (const [index, caption] of points.entries()) {
    const cardId = `card_${index}`;
    if (copy(record(content?.[cardId])?.text) !== caption || !matchesRenderedCopy(cardId, "text", caption)) return null;
    const src = index < 3
      ? elementsIn(cardId).find((element) => element?.type === "image" && element.name === "visual")?.data
      : undefined;
    const image = typeof src === "string" && /^(?:\/(?!\/)|https?:\/\/|data:image\/(?:png|jpeg|webp|gif|avif);base64,)/i.test(src)
      && !/(?:^|\/)placeholder(?:[-_.]|\/)/i.test(src) ? src : undefined;
    cards.push({ id: cardId, caption, image });
  }
  const objects = cards.slice(0, 3);
  const clues = cards.slice(3);
  if (clues.some((clue) => objects.some((object) =>
    object.caption.length >= 2 && clue.caption.includes(object.caption)
  ))) return null;
  const answers = record(contract.game_answer_map);
  if (!answers || Object.keys(answers).length !== 3) return null;
  const options = record(contract.game_options) ?? {};
  const resolveCaption = (key: string) => copy(Object.hasOwn(options, key) ? options[key] : key);
  const pairs = new Map<string, string>();
  const usedClues = new Set<string>();
  for (const [objectKey, value] of Object.entries(answers)) {
    if (typeof value !== "string") return null;
    const object = objects.find((card) => card.caption === resolveCaption(objectKey));
    const clue = clues.find((card) => card.caption === resolveCaption(value));
    if (!object || !clue || pairs.has(object.id) || usedClues.has(clue.id)) return null;
    pairs.set(object.id, clue.id);
    usedClues.add(clue.id);
  }
  // The left and right columns should not give away any match by their row.
  if (objects.some((card, i) => pairs.get(card.id) === clues[i].id)) return null;
  return { id, title, cue, objects, clues, pairs };
}

export type MatchState = {
  selected: string | null;
  matched: readonly { object: string; clue: string }[];
  attemptedClue: string | null;
  feedback: "start" | "select-clue" | "retry" | "correct" | "complete";
};
export const initialMatch = (): MatchState => ({
  selected: null, matched: [], attemptedClue: null, feedback: "start",
});

export function updateMatch(
  game: ClassroomMatching, state: MatchState,
  action: { type: "object" | "clue"; id: string } | { type: "reset" },
): MatchState {
  if (action.type === "reset") return initialMatch();
  if (state.matched.length === game.objects.length) return state;
  if (action.type === "object") {
    if (!game.pairs.has(action.id) || state.matched.some((pair) => pair.object === action.id)) return state;
    if (state.selected === action.id) {
      return { ...state, selected: null, attemptedClue: null, feedback: "start" };
    }
    return { ...state, selected: action.id, attemptedClue: null, feedback: "select-clue" };
  }
  if (!state.selected || !game.clues.some((clue) => clue.id === action.id) ||
      state.matched.some((pair) => pair.clue === action.id)) return state;
  if (game.pairs.get(state.selected) !== action.id) {
    return { ...state, attemptedClue: action.id, feedback: "retry" };
  }
  const matched = [...state.matched, { object: state.selected, clue: action.id }];
  return {
    selected: null, matched, attemptedClue: null,
    feedback: matched.length === game.objects.length ? "complete" : "correct",
  };
}

// Native buttons must receive Space/Enter instead of turning to the next slide.
export function classroomGameConsumesKey(key: string, target: EventTarget | null): boolean {
  return (key === " " || key === "Enter") &&
    typeof Element !== "undefined" && target instanceof Element &&
    Boolean(target.closest("[data-classroom-matching] button"));
}
