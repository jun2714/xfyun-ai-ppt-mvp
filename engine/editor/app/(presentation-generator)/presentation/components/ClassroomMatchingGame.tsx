"use client";

import { useId, useReducer, useState } from "react";
import { ArrowRight, Check, CircleHelp, Ear, Eye, RotateCcw } from "lucide-react";
import { resolveBackendAssetUrl } from "@/utils/api";
import {
  initialMatch,
  updateMatch,
  type ClassroomMatching,
  type MatchCard,
} from "../utils/classroomMatching";
import { distinctChildClues, type CluePicture } from "../utils/childCluePictures";
import style from "./ClassroomMatchingGame.module.css";

const feedback = {
  start: "先点左边的一张图，再找右边的线索；看不懂的线索请老师做一遍。",
  "select-clue": "选好了。哪一条线索和它配得上？",
  retry: "再想一想，看看它有什么特点，然后换一条线索。",
  correct: "配对成功！说说为什么，再选下一张卡。",
  complete: "三组都配好了！请说说你是怎么找到的。",
};

function ClueGraphic({ picture, index }: { picture: CluePicture | null; index: number }) {
  if (!picture) return (
    <span className={style.demoCue} aria-hidden="true">
      <Ear size={30} />
      <span className={style.dots}>{Array.from({ length: index + 1 }, (_, dot) => <i key={dot} />)}</span>
    </span>
  );
  return (
    <svg viewBox="0 0 96 68" className={style.cluePicture} fill="none" stroke="currentColor"
      strokeWidth="4" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      {picture === "circle" && <circle cx="48" cy="34" r="23" fill="var(--paper)" />}
      {picture === "triangle" && <path d="M48 10 75 59H21Z" fill="var(--paper)" />}
      {picture === "square" && <rect x="24" y="10" width="48" height="48" fill="var(--paper)" />}
      {picture === "sway" && <>
        <path d="M14 39h19C43 26 57 18 77 17c-3 9-9 16-18 22 9 5 15 12 18 21-19 0-34-8-44-19H14Z" fill="var(--paper)" />
        <path d="m42 37 24-12m-23 14 24 13M29 18c10-7 23-9 34-8m-5-5 5 5-7 4" />
      </>}
      {picture === "sideways" && <>
        <ellipse cx="26" cy="29" rx="8" ry="13" transform="rotate(-21 26 29)" fill="var(--paper)" />
        <ellipse cx="51" cy="44" rx="8" ry="13" transform="rotate(-24 51 44)" fill="var(--paper)" />
        <path d="M43 12h31m-7-7 7 7-7 7" />
      </>}
      {picture === "spray" && <>
        <path d="M13 45h18V27H13M37 31c11-11 23-12 39-6m-36 11c17-3 30 0 42 7m-44-1c9 4 16 9 20 16" />
        <circle cx="82" cy="24" r="2" fill="currentColor" /><circle cx="63" cy="59" r="2" fill="currentColor" />
      </>}
    </svg>
  );
}

function ObjectImage({ card }: { card: MatchCard }) {
  const [failedSource, setFailedSource] = useState<string>();
  const source = card.image ? resolveBackendAssetUrl(card.image) : "";
  return (
    <span className={style.picture} aria-hidden="true">
      {source && source !== failedSource ? (
        <img src={source} alt="" draggable={false} onError={() => setFailedSource(source)} />
      ) : <Eye />}
    </span>
  );
}

export default function ClassroomMatchingGame({ game }: { game: ClassroomMatching }) {
  const titleId = useId();
  const [showCaptions, setShowCaptions] = useState(false);
  const [state, dispatch] = useReducer(
    (previous: ReturnType<typeof initialMatch>, action: Parameters<typeof updateMatch>[2]) =>
      updateMatch(game, previous, action),
    undefined, initialMatch
  );
  const active = state.selected !== null;
  const allDone = state.matched.length === game.objects.length;
  const pictures = distinctChildClues(game.clues.map((card) => card.caption));
  const FeedbackIcon = state.feedback === "correct" || allDone ? Check
    : state.feedback === "retry" ? CircleHelp : Eye;

  return (
    <section
      data-classroom-matching
      data-show-text={showCaptions}
      aria-labelledby={titleId}
      className={style.viewport}
    >
      <div className={style.board}>
        <header className={style.header}>
          <div className={style.heading}>
            <h1 id={titleId}>{game.title}</h1>
            {game.cue && <p className={style.optionalCopy}>{game.cue}</p>}
          </div>
          <div className={style.tools}>
            <span className={style.progress}>已配对 {state.matched.length}/{game.objects.length}</span>
            <button type="button" className={style.reset} aria-pressed={showCaptions}
              onClick={() => setShowCaptions((value) => !value)}>
              {showCaptions ? "隐藏文字提示" : "显示文字提示"}
            </button>
            <button type="button" className={style.reset} onClick={() => dispatch({ type: "reset" })}>
              <RotateCcw aria-hidden="true" size={18} /> 重新玩
            </button>
          </div>
        </header>
        <div className={style.columns}>
          <div className={style.column} role="group" aria-label="要配对的对象">
            <h2 className={style.optionalCopy}>选一张对象卡</h2>
            {game.objects.map((card) => {
              const matchedIndex = state.matched.findIndex((pair) => pair.object === card.id);
              const selected = state.selected === card.id;
              return (
                <button
                  type="button" key={card.id}
                  className={style.card}
                  data-kind="object"
                  data-state={matchedIndex >= 0 ? "matched" : selected ? "selected" : "ready"}
                  aria-pressed={selected}
                  aria-label={card.caption}
                  aria-disabled={matchedIndex >= 0 || undefined}
                  onClick={() => dispatch({ type: "object", id: card.id })}
                >
                  <ObjectImage card={card} />
                  <span className={`${style.caption} ${style.optionalCopy}`}>{card.caption}</span>
                  {matchedIndex >= 0 && (
                    <span className={style.matchMark} title={`已配对，第 ${matchedIndex + 1} 组`}>
                      <Check size={18} aria-hidden="true" /> {matchedIndex + 1}
                    </span>
                  )}
                  {selected && <span className={style.selectedMark}><ArrowRight size={22} aria-hidden="true" /></span>}
                </button>
              );
            })}
          </div>
          <div className={style.column} role="group" aria-label="候选线索">
            <h2 className={style.optionalCopy}>找一条线索（耳朵图标表示听老师示范或说线索）</h2>
            {game.clues.map((card, index) => {
              const matchedIndex = state.matched.findIndex((pair) => pair.clue === card.id);
              const tried = state.attemptedClue === card.id;
              return (
                <button
                  type="button" key={card.id}
                  className={style.card}
                  data-kind="clue"
                  data-state={matchedIndex >= 0 ? "matched" : tried ? "retry" : "ready"}
                  aria-label={`线索 ${index + 1}：${card.caption}`}
                  aria-disabled={!active || matchedIndex >= 0 || undefined}
                  onClick={() => dispatch({ type: "clue", id: card.id })}
                >
                  <ClueGraphic picture={pictures[index]} index={index} />
                  <span className={`${style.caption} ${style.optionalCopy}`}>{card.caption}</span>
                  {matchedIndex >= 0 && (
                    <span className={style.matchMark} title={`已配对，第 ${matchedIndex + 1} 组`}>
                      <Check size={18} aria-hidden="true" /> {matchedIndex + 1}
                    </span>
                  )}
                </button>
              );
            })}
          </div>
        </div>
        <div className={style.feedback} data-feedback={state.feedback} role="status" aria-atomic="true">
          <FeedbackIcon size={30} aria-hidden="true" /> <span className={style.optionalCopy}>{feedback[state.feedback]}</span>
        </div>
      </div>
    </section>
  );
}
