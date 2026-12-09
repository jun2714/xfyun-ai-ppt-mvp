import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import { transform } from "esbuild";

// Match the editor's test runner on Node 20 as well as newer local versions.
async function loadUtility(filename) {
  const url = new URL(`../app/(presentation-generator)/presentation/utils/${filename}.ts`, import.meta.url);
  const source = await readFile(url, "utf8");
  const { code } = await transform(source, { loader: "ts", format: "esm", target: "es2022" });
  return import(`data:text/javascript;base64,${Buffer.from(code).toString("base64")}`);
}

const [{ getClassroomMatching, initialMatch, updateMatch }, { childCluePicture, distinctChildClues }] =
  await Promise.all([loadUtility("classroomMatching"), loadUtility("childCluePictures")]);

function fixture() {
  const points = ["小丑鱼", "岸蟹", "章鱼", "横着走", "喷水", "摆尾巴"];
  const title = "谁这样动？";
  const cue = "找一找离不开哪个身体部位。";
  const content = {
    heading: { title }, invitation: { cue },
    __content_contract__: {
      classroom_mapping_version: 1, preserve_visible_copy: true, classroom_role: "matching",
      interaction_type: "match", visual_audience: "child", activity_id: "ocean-moves",
      screen_title: title, screen_instruction: cue, screen_points: points,
      game_options: { fish: "小丑鱼", crab: "岸蟹", octopus: "章鱼", tail: "摆尾巴", side: "横着走", jet: "喷水" },
      game_answer_map: { fish: "tail", crab: "side", octopus: "jet" },
    },
  };
  const label = (name, text) => ({ type: "text", name, runs: [{ text }] });
  const components = [
    { id: "heading", elements: [label("title", title)] },
    { id: "invitation", elements: [label("cue", cue)] },
  ];
  points.forEach((point, index) => {
    const id = `card_${index}`;
    content[id] = { text: point };
    components.push({ id, elements: [
      { type: "image", name: "visual", data: `/app_data/images/${id}.png` },
      label("text", point),
    ] });
  });
  return { layout: "classroom_cards_matching_6", layout_group: "classroom-game", content, ui: { components } };
}

test("matches stored option IDs without displaying the candidate illustrations or sorting by answer", () => {
  const game = getClassroomMatching(fixture());
  assert.ok(game);
  assert.deepEqual(game.objects.map(card => card.caption), ["小丑鱼", "岸蟹", "章鱼"]);
  assert.deepEqual(game.clues.map(card => card.caption), ["横着走", "喷水", "摆尾巴"]);
  assert.ok(game.objects.every(card => card.image));
  assert.ok(game.clues.every(card => !card.image));
  assert.deepEqual([...game.pairs], [["card_0", "card_5"], ["card_1", "card_3"], ["card_2", "card_4"]]);
});

test("manual edits, revealed answers and malformed contracts fall back to the original slide", () => {
  for (const change of [
    slide => { slide.content.card_0.text = "老师刚改过"; },
    slide => { slide.ui.components[2].elements[1].runs = [{text:"老师改了屏幕文字"}]; },
    slide => { slide.ui.components[1].elements[0].runs = [{text:"新玩法"}]; },
    slide => { slide.content.__content_contract__.game_answer_map.fish = "side"; },
    slide => { slide.content.__content_contract__.game_answer_map = { fish:"side", crab:"tail", octopus:"jet" }; },
    slide => { slide.content.__content_contract__.classroom_role = "answer-reveal"; },
    slide => { slide.content.__content_contract__.visual_audience = "teacher"; },
    slide => { slide.html_content = "<p>手动设计的新页面</p>"; },
  ]) {
    const slide = fixture();
    change(slide);
    assert.equal(getClassroomMatching(slide), null);
  }
});

test("a missing or placeholder object image doesn't block a valid pair", () => {
  const slide = fixture();
  slide.ui.components[2].elements[0].data = "/static/images/placeholder.jpg";
  const game = getClassroomMatching(slide);
  assert.ok(game);
  assert.equal(game.objects[0].image, undefined);
});

test("lets the child retry, remembers successful pairs and can restart a completed round", () => {
  const game = getClassroomMatching(fixture());
  assert.ok(game);
  let state = initialMatch();
  assert.equal(updateMatch(game, state, { type:"clue", id:"card_3" }), state);
  state = updateMatch(game, state, { type:"object", id:"card_0" });
  assert.equal(state.feedback, "select-clue");
  state = updateMatch(game, state, { type:"clue", id:"card_3" });
  assert.equal(state.feedback, "retry");
  assert.equal(state.selected, "card_0");
  assert.equal(state.matched.length, 0);
  state = updateMatch(game, state, { type:"clue", id:"card_5" });
  assert.equal(state.matched.length, 1);
  assert.equal(state.feedback, "correct");
  assert.equal(updateMatch(game, state, { type:"object", id:"card_0" }), state);
  for (const [object, clue] of [["card_1", "card_3"],["card_2", "card_4"]]) {
    state = updateMatch(game, state, { type:"object", id:object });
    state = updateMatch(game, state, { type:"clue", id:clue });
  }
  assert.equal(state.feedback, "complete");
  assert.equal(state.matched.length, 3);
  assert.deepEqual(updateMatch(game, state, { type:"reset" }), initialMatch());
});

test("shows useful pictures for distinct motion and shape clues, not guesses for other subjects", () => {
  assert.deepEqual(distinctChildClues(["步足交替，横着爬", "排水漏斗喷水，往前冲", "尾鳍左右摆，往前游"]),
    ["sideways", "spray", "sway"]);
  assert.deepEqual(distinctChildClues(["圆形", "三角形", "正方形"]), ["circle", "triangle", "square"]);
  assert.deepEqual(distinctChildClues(["圆形", "圆圈", "请轮流等候"]), [null, null, null]);
  assert.equal(childCluePicture("不是圆形"), null);
  assert.equal(childCluePicture("不向侧边走"), null);
  assert.equal(childCluePicture("尾巴不会左右摆"), null);
});
