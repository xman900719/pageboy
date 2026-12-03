/** Goal wording is allowed; numeric forecasts and unconditional outcomes are not. */
export function dishonestLearningClaims(text: string): string[] {
  const violations: string[] = []
  const promises = /保证提分|必涨|保底得分|极易追回|(?:预计|预测|保证|一定)[^。！？\n]{0,20}(?:提高|提升|提分|追回|增加|考)[^。！？\n]{0,8}(?:\d+(?:\.\d+)?|[零〇一二两三四五六七八九十百千万]+|X)\s*分|(?:可|能|将|一定|轻松|保证)追回\s*(?:\d+(?:\.\d+)?|[零〇一二两三四五六七八九十百千万]+|X)\s*分/g
  for (const match of text.matchAll(promises)) violations.push(match[0])
  for (const match of text.matchAll(/预测|能力值/g)) {
    const before = text.slice(Math.max(0, match.index - 12), match.index)
    if (!/(?:不作|不是|不做|不进行|不得|不能|不|禁止)(?:中考分数|成绩|分数|未经校准的|未经校准成绩)?$/.test(before)) violations.push(match[0])
  }
  return violations
}
