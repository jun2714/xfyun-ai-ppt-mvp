export type CluePicture = "sway" | "sideways" | "spray" | "circle" | "triangle" | "square";

// Only use a pictogram when it encodes the stated clue. An unfamiliar concept
// gets a distinct pointing token and a teacher demonstration, not a guessed
// drawing that could teach the wrong answer.
export function childCluePicture(clue: string): CluePicture | null {
  const text = clue.trim();
  if (/^(?:圆形|圆|圆圈)$/.test(text)) return "circle";
  if (/^三角形$/.test(text)) return "triangle";
  if (/^(?:正方形|方块)$/.test(text)) return "square";
  if (/^(?:摆尾(?:巴)?|(?:尾鳍|尾巴)(?:会)?左右摆(?:动)?(?:[，、, ]*(?:向前|往前)?(?:游|前进))?)[。！]?$/.test(text)) return "sway";
  if (/^(?:(?:步足交替|身体朝前)[，、, ]*)?(?:横着[走爬]|向侧边走|侧着走)(?:[。！]?)$/.test(text)) return "sideways";
  if (/^(?:排水漏斗|漏斗)?(?:喷水|喷出水)(?:[，、, ]*(?:向前|往前|向后|往后)?(?:冲|游|推出去|前进|后退))?(?:[。！]?)$/.test(text)) return "spray";
  return null;
}

export function distinctChildClues(clues: readonly string[]): (CluePicture | null)[] {
  const pictures = clues.map(childCluePicture);
  return pictures.map((picture) =>
    picture && pictures.filter((candidate) => candidate === picture).length === 1 ? picture : null);
}
