/* 회원이 다음 날 잠든·일어난 시각을 고치는 서버 호출(2026-12-17).
 *
 *  - GET    /api/health/sleep/latest       → 가장 최근 밤(홈 수면 카드)
 *  - PUT    /api/health/sleep/{day}/times  → 고친 시각 저장(잔 시간은 서버가 다시 계산)
 *  - DELETE /api/health/sleep/{day}/times  → 앱이 잰 시각으로 되돌리기
 *  - POST   /api/health/sleep/{day}/confirm → 아침 확인 질문에 "맞아요"
 * 응답은 모두 주간 수면 시트의 하루와 같은 모양(SleepWeekDayOut).
 */
import { HEALTH_UPDATED_EVENT, SLEEP_UPDATED_EVENT } from "./sleepSound";

export async function fetchLatestSleep() {
  const res = await fetch("/api/health/sleep/latest", { credentials: "include", cache: "no-store" });
  if (!res.ok) throw new Error(`sleep/latest ${res.status}`);
  return res.json();
}

async function send(method, day, body, action = "times") {
  const res = await fetch(`/api/health/sleep/${day}/${action}`, {
    method,
    credentials: "include",
    headers: body ? { "Content-Type": "application/json" } : undefined,
    body: body ? JSON.stringify(body) : undefined,
  });
  if (!res.ok) {
    let detail = "";
    try {
      detail = (await res.json())?.detail;
    } catch {
      // 본문이 JSON 이 아니면 기본 문구
    }
    throw new Error(typeof detail === "string" && detail ? detail : "저장하지 못했어요. 잠시 후 다시 해 주세요.");
  }
  const night = await res.json();
  // 홈 카드·주간 리포트 카드가 고친 값을 다시 읽도록
  window.dispatchEvent(new Event(SLEEP_UPDATED_EVENT));
  window.dispatchEvent(new Event(HEALTH_UPDATED_EVENT));
  return night;
}

export function saveSleepTimes(day, bedStart, wakeEnd) {
  return send("PUT", day, { bed_start: bedStart.toISOString(), wake_end: wakeEnd.toISOString() });
}

export function resetSleepTimes(day) {
  return send("DELETE", day);
}

/** 아침 확인 질문에 "맞아요" — 앱이 잰 시각이 맞다고 서버에 남긴다. */
export function confirmSleepTimes(day) {
  return send("POST", day, null, "confirm");
}

/** 서버(routers/health.py edited_asleep_minutes)와 같은 계산 — 저장 전에 미리 보여 주는 잔 시간. */
export function previewAsleepMinutes(night, bed, wake) {
  const appBed = night.edited ? night.app_bed_start : night.bed_start;
  const appWake = night.edited ? night.app_wake_end : night.wake_end;
  const appAsleep = night.edited ? night.app_asleep_minutes : night.asleep_minutes;
  const range = (wake - bed) / 60000;
  if (!appBed || !appWake || appAsleep == null) return Math.round(range);
  const ob = new Date(appBed).getTime();
  const ow = new Date(appWake).getTime();
  const orig = (ow - ob) / 60000;
  if (orig <= 0) return Math.round(range);
  const ratio = Math.min(1, Math.max(0, appAsleep / orig));
  const overlap = Math.max(0, (Math.min(wake, ow) - Math.max(bed, ob)) / 60000);
  return Math.round(Math.min(range, Math.max(0, range - overlap + overlap * ratio)));
}
