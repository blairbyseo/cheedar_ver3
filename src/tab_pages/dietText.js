/* 식단 기록 글자 규칙(2026-12-17 사용자 요청) — 이모지·특수 문자를 막고 한글·영어 위주로.
 *
 * 받는 글자: 한글(입력 중 낱자 ㄱ·ㅏ 포함), 영어, 숫자, 공백, 쉼표·마침표·괄호.
 *  - 숫자: "깍두기 30g 추가", "콜라 500ml" 처럼 양을 적어야 해서 남긴다.
 *  - 쉼표·마침표·괄호: 여러 음식을 나열하거나 "(1인분)" 처럼 적을 때.
 * 공백만 있는 칸은 빈칸으로 본다(저장할 때 trim).
 * 서버(app/schemas/meal.py)도 이모지·기호를 지우고 빈 기록을 막는다 — 예전 앱 대비.
 */

// 한글 낱자(호환 자모 U+3130–318F, 첫가끝 U+1100–11FF)는 키보드가 글자를 조합하는 중에 들어온다
const NOT_ALLOWED = /[^가-힣㄰-㆏ᄀ-ᇿa-zA-Z0-9\s,.()]/gu;

export const DIET_TEXT_HINT = "한글·영어·숫자만 입력할 수 있어요";

/** 받지 않는 글자를 뺀 값과, 뺀 게 있었는지. */
export function cleanDietText(value) {
  const cleaned = String(value ?? "").replace(NOT_ALLOWED, "");
  return { value: cleaned, removed: cleaned !== String(value ?? "") };
}
