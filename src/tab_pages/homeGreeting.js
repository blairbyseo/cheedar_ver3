/* 홈 캐릭터 말풍선 인사말 — 시간대 5개(2026-12-17 사용자 결정).
 *
 *   아침 05~11시  아침 인사  ↔ 어젯밤 수면시간
 *   점심 11~14시  점심 인사
 *   오후 14~17시  오후 인사  ↔ 오늘 걸음수
 *   저녁 17~20시  저녁 인사
 *   밤   20~05시  밤 인사    ↔ 오늘 걸음수(20~24시만 — 자정이 지나면 '오늘' 걸음이 거의 0이라)
 *
 * ↔ 는 홈을 열 때마다 번갈아 보여 준다는 뜻(짝수 차례 = 건강 정보). 건강 정보가 없으면 인사만.
 * 인사 후보는 시간대마다 여러 개이고, 날짜 + 여는 차례로 골라 열 때마다 다른 문장이 나온다.
 * 숫자(수면 분·걸음수)는 서버 GET /api/health/greeting 가 준다 — 섭식 고위험군이면 걸음수는 null.
 * 문장 원칙: 숫자는 그대로 말하되 많다·적다 평가, 목표, 칼로리 연결 표현은 쓰지 않는다.
 */

export const GREETINGS = {
  morning: [
    "좋은 아침이에요~\n오늘도 힘차게 시작해봐요!",
    "바빠도 아침은 꼭 챙겨 드세요",
    "상쾌한 아침이에요~\n가볍게 한 끼 어때요?",
    "아침 식사로 든든하게 하루를 깨워봐요~",
  ],
  lunch: [
    "점심 맛있게 드세요~",
    "든든한 점심으로 오후도 힘내봐요~",
    "오전도 수고했어요~\n점심 챙기는 거 잊지 마세요",
    "점심 한 끼로 에너지 채워봐요!",
  ],
  afternoon: [
    "오후도 힘내세요~",
    "잠깐 쉬어가는 것도 좋아요",
    "나른한 오후,\n물 한 잔 어때요?",
    "오후도 차근차근 보내봐요~",
  ],
  evening: [
    "저녁 맛있게 드세요~",
    "오늘 하루도 고생 많으셨어요",
    "저녁은 가볍게, 하루는 든든하게 마무리해요~",
    "편안한 저녁 보내세요~ 오늘도 잘하셨어요",
    "하루의 마지막 식사, 천천히 즐겨봐요",
  ],
  night: [
    "오늘 하루도 수고 많으셨어요",
    "포근한 밤 보내세요~",
    "오늘도 잘 해냈어요.\n푹 쉬어요",
    "잠들기 전엔 마음을 편하게 해봐요",
  ],
};

/** 시(0~23) → 시간대 이름 */
export function greetingSlot(hour) {
  if (hour >= 5 && hour < 11) return "morning";
  if (hour >= 11 && hour < 14) return "lunch";
  if (hour >= 14 && hour < 17) return "afternoon";
  if (hour >= 17 && hour < 20) return "evening";
  return "night";
}

function formatMinutes(min) {
  const h = Math.floor(min / 60);
  const m = min % 60;
  if (h === 0) return `${m}분`;
  return m === 0 ? `${h}시간` : `${h}시간 ${m}분`;
}

/** 이 시간대에 보여 줄 건강 정보 문장. 없으면 null. */
export function healthLine(hour, health) {
  // 서버 숫자가 오기 전(첫 화면)엔 health 가 null — 그땐 인사만
  const { lastNightMinutes, stepsToday } = health || {};
  const slot = greetingSlot(hour);
  if (slot === "morning" && lastNightMinutes) {
    return `어젯밤 ${formatMinutes(lastNightMinutes)}쯤 주무셨네요.\n오늘 컨디션은 어떠세요?`;
  }
  if (slot === "afternoon" && stepsToday) {
    return `오늘 지금까지 ${stepsToday.toLocaleString("ko-KR")}걸음 움직이셨어요.\n남은 오후도 편하게 보내세요`;
  }
  if (slot === "night" && hour >= 20 && stepsToday) {
    return `오늘 ${stepsToday.toLocaleString("ko-KR")}걸음 움직이셨어요.\n오늘 밤은 편히 쉬세요`;
  }
  return null;
}

/** 인사말 한 줄. turn = 홈을 연 차례(짝수면 건강 정보 차례), date = 오늘 날짜(1~31). */
export function pickGreeting({ hour, date, turn, health }) {
  const line = turn % 2 === 0 ? healthLine(hour, health) : null;
  if (line) return line;
  const pool = GREETINGS[greetingSlot(hour)];
  return pool[(date + turn) % pool.length];
}

// 홈을 열 때마다 1씩 느는 차례 번호(이 기기에만 저장).
// 읽기(peekNextGreetingTurn)와 저장(saveGreetingTurn)을 나눈 건, 개발 모드(StrictMode)가
// useState 초기값 함수를 두 번 불러 번호가 2씩 뛰던 것을 막기 위해서다.
const GREETING_TURN_KEY = "cheddar.homeGreetingTurn";
export function peekNextGreetingTurn() {
  try {
    return (Number(localStorage.getItem(GREETING_TURN_KEY)) || 0) + 1;
  } catch {
    return 0; // 저장소를 못 쓰면 건강 정보 차례로
  }
}
export function saveGreetingTurn(n) {
  try {
    localStorage.setItem(GREETING_TURN_KEY, String(n));
  } catch {
    /* 저장 못 해도 인사말은 보인다 */
  }
}
