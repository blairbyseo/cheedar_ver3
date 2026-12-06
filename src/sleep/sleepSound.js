/* 소리 수면 측정 — 화면 쪽 연결 파일.
 *
 * 안드로이드 앱 안의 요청 창구(SleepSoundPlugin.java)를 부르고, 아침에 받은 결과를
 * 서버의 기존 수면 저장 기능(POST /api/health/sleep)으로 보낸다. 출처는 "phone_mic".
 *
 * 흐름: 시작 → 녹음 서비스가 밤새 30초마다 판정을 휴대폰 안에 쌓음 → 멈춤 → 결과 3가지
 *       (잔 시간·잠든 시각·일어난 시각) → 서버 전송. 소리 자체는 어디에도 저장·전송하지 않는다.
 * 판정 방식은 DeltaSleep(MIT)을 옮긴 것 — android/app/src/main/java/com/cheddar/care/sleep/ 참고.
 *
 * 안드로이드·아이폰 앱에서 동작(웹에서는 모든 함수가 아무 일도 하지 않는다). 판정은 두 플랫폼이 같다
 * (ios/App/App/Sleep/ 은 안드로이드 코드를 그대로 옮긴 것).
 * 아이폰만 다른 점: 앱이 백그라운드에 있으면 마이크를 새로 켤 수 없어, 밤에 한 번 '측정 시작'을 눌러야 한다
 * — 홈 수면 카드의 [오늘 밤 측정 시작] 버튼, 또는 밤 9시 알림을 누르면 시작(startTonightSleep).
 */
import { Capacitor, registerPlugin } from "@capacitor/core";
import { LocalNotifications } from "@capacitor/local-notifications";
import { ensureNotificationPermission } from "../notifications/mealReminders";
import { API_BASE } from "../api/base";

const SleepSound = registerPlugin("SleepSound");

// 한 번이라도 휴대폰 마이크 측정을 시작했는지 — Health Connect 수면이 같은 날을 덮어쓰지 않게 하는 데 쓴다
export const SLEEP_MIC_USED_KEY = "sleep.mic.used";
// 마지막 결과(홈 카드 표시용)
const LAST_RESULT_KEY = "sleep.mic.last";
// 수면 결과가 새로 생기면 홈 카드가 다시 읽도록 알리는 이벤트
export const SLEEP_UPDATED_EVENT = "cheddar:sleep-updated";
// 걸음수·수면이 서버에 새로 올라갔다는 신호 — 홈 인사말이 다시 불러온다(Home.jsx).
// 아침에 앱을 열면 인사말 요청이 수면 결과 업로드보다 먼저 끝날 수 있어서 필요하다.
export const HEALTH_UPDATED_EVENT = "cheddar:health-updated";

export function isSleepSoundAvailable() {
  return Capacitor.isNativePlatform() && ["android", "ios"].includes(Capacitor.getPlatform());
}

/** 아이폰인지 — 밤마다 시작을 눌러야 하는 방식이라 화면 문구·버튼이 다르다. */
export function isSleepManualStart() {
  return Capacitor.isNativePlatform() && Capacitor.getPlatform() === "ios";
}

// 아이폰 밤 9시 알림 — 누르면 오늘 밤 측정을 시작한다(App.jsx 의 알림 리스너 → startTonightSleep)
const SLEEP_NIGHT_NOTIFICATION_ID = 1201;
export const SLEEP_NIGHT_NOTIFICATION_EXTRA = "sleep-start";

async function scheduleNightReminder() {
  if (!(await ensureNotificationPermission())) return false;
  await LocalNotifications.cancel({ notifications: [{ id: SLEEP_NIGHT_NOTIFICATION_ID }] });
  await LocalNotifications.schedule({
    notifications: [
      {
        id: SLEEP_NIGHT_NOTIFICATION_ID,
        title: "오늘 밤 수면을 잴까요?",
        body: "알림을 누르면 측정을 준비해요. 휴대폰을 잠그고 주무시면 재기 시작해요",
        extra: { sleep: SLEEP_NIGHT_NOTIFICATION_EXTRA },
        schedule: { on: { hour: 21, minute: 0, second: 0 }, allowWhileIdle: true },
      },
    ],
  });
  return true;
}

async function cancelNightReminder() {
  await LocalNotifications.cancel({ notifications: [{ id: SLEEP_NIGHT_NOTIFICATION_ID }] });
}

/**
 * (아이폰) 오늘 밤 측정 시작 — 마이크를 켜 두고, 휴대폰이 잠기면 재기 시작한다.
 * 반환: { status: "started" | "not-night" | "denied" | "off" | "failed" | "unavailable" }
 */
export async function startTonightSleep() {
  if (!isSleepManualStart()) return { status: "unavailable" };
  try {
    await SleepSound.startTonight();
    return { status: "started" };
  } catch (err) {
    const code = err?.code;
    if (code === "NOT_NIGHT") return { status: "not-night" };
    if (code === "NO_PERMISSION") return { status: "denied" };
    if (code === "AUTO_OFF") return { status: "off" };
    console.error("[SleepSound] 오늘 밤 측정 시작 실패:", err);
    return { status: "failed" };
  } finally {
    window.dispatchEvent(new Event(SLEEP_UPDATED_EVENT));
  }
}

/** (아이폰) 오늘 측정 끝내기 — 재던 기록이 있으면 결과를 만들고 마이크를 끈다. */
export async function stopTonightSleep() {
  if (!isSleepManualStart()) return;
  await SleepSound.stopTonight();
  window.dispatchEvent(new Event(SLEEP_UPDATED_EVENT));
  uploadPendingNights();
}

export function sleepMicWasUsed() {
  try {
    return localStorage.getItem(SLEEP_MIC_USED_KEY) === "1";
  } catch {
    return false;
  }
}

export function loadLastSleepResult() {
  try {
    return JSON.parse(localStorage.getItem(LAST_RESULT_KEY)) || null;
  } catch {
    return null;
  }
}

function saveLastSleepResult(result) {
  try {
    localStorage.setItem(LAST_RESULT_KEY, JSON.stringify(result));
  } catch {
    // 저장소를 못 쓰면 카드에 지난 결과만 안 보인다
  }
  // 앱을 다시 열 때 올라간 결과가 카드에 바로 보이도록(먼저 그려진 카드가 다시 읽는다)
  window.dispatchEvent(new Event(SLEEP_UPDATED_EVENT));
}

/** {running, sessionId, startedAt, epochCount}. 앱이 아니면 null. */
export async function getSleepStatus() {
  if (!isSleepSoundAvailable()) return null;
  return SleepSound.getStatus();
}

// ───────── 매일 밤 자동 기록(한 번 켜면 끝) ─────────
// 밤(밤 9시~오전 9시)에 휴대폰 화면이 꺼져 있을 때만 마이크로 잰다. 사용자가 정하는 시각은 없다.

/**
 * 자동 기록 켜기/끄기. 켤 때 마이크 권한을 먼저 묻는다.
 * 반환: { status: "on" | "off" | "denied" | "unavailable" }
 */
export async function setAutoSleep(enabled) {
  if (!isSleepSoundAvailable()) return { status: "unavailable" };
  if (enabled) {
    const perm = await SleepSound.requestMicPermission();
    if (!perm?.granted) return { status: "denied" };
    try {
      localStorage.setItem(SLEEP_MIC_USED_KEY, "1");
    } catch {
      // 무시 — Health Connect 수면과 겹칠 수 있다는 것뿐
    }
  }
  await SleepSound.setAutoMode({ enabled });
  if (isSleepManualStart()) {
    // 알림을 거절해도 기록은 켜진다 — 홈 카드 버튼으로 시작할 수 있다
    try {
      if (enabled) await scheduleNightReminder();
      else await cancelNightReminder();
    } catch (err) {
      console.error("[SleepSound] 밤 9시 알림 예약 실패:", err);
    }
  }
  return { status: enabled ? "on" : "off" };
}

/** 앱이 열릴 때마다 — 자동 기록이 꺼져 있으면(재부팅 등) 다시 켠다. 아이폰은 밤 9시 알림 예약만 맞춘다. */
export async function ensureAutoSleep() {
  if (!isSleepSoundAvailable()) return null;
  try {
    if (isSleepManualStart()) {
      const st = await SleepSound.getStatus();
      if (st?.autoEnabled) {
        const { notifications = [] } = await LocalNotifications.getPending();
        if (!notifications.some((n) => n.id === SLEEP_NIGHT_NOTIFICATION_ID)) {
          const perm = await LocalNotifications.checkPermissions();
          if (perm.display === "granted") await scheduleNightReminder();
        }
      }
    }
    // 서버 주소도 알려 준다 — 측정이 끝나면 앱을 열지 않아도 안드로이드 서비스가 직접 결과를 보낸다
    // (SleepUploader.java). 아이폰은 이 값을 쓰지 않는다.
    return await SleepSound.ensureAuto({ apiBase: API_BASE });
  } catch (err) {
    console.error("[SleepSound] 자동 기록 다시 켜기 실패:", err);
    return null;
  }
}

let uploading = null;

/**
 * 아직 서버에 못 보낸 밤 결과를 보낸다. 앱 진입·복귀 때마다 불러도 된다.
 * 밤중에 끊긴 측정도 이때 마무리돼 함께 올라간다.
 */
export function uploadPendingNights() {
  if (!isSleepSoundAvailable()) return Promise.resolve(null);
  if (!uploading) {
    uploading = doUpload().finally(() => {
      uploading = null;
    });
  }
  return uploading;
}

async function doUpload() {
  try {
    const { nights = [] } = (await SleepSound.getPendingNights()) || {};
    if (nights.length === 0) return null;

    // 같은 날이 두 번 있으면(낮잠 측정 등) 더 오래 잔 쪽만 — 서버는 날짜당 한 줄
    // sent = 서비스가 이미 서버로 보낸 밤(앱 versionCode 21+). 다시 보내지 않고 카드 표시·정리만 한다
    const byDay = new Map();
    for (const n of nights) {
      if (n.sent) continue;
      const prev = byDay.get(n.day);
      if (!prev || n.asleep_minutes > prev.asleep_minutes) byDay.set(n.day, n);
    }
    const latest = nights[nights.length - 1];
    if (latest) saveLastSleepResult(latest);

    if (byDay.size === 0) {
      await SleepSound.markUploaded({ sessionIds: nights.map((n) => n.sessionId) });
      return null;
    }
    const res = await fetch("/api/health/sleep", {
      method: "POST",
      credentials: "include",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        source: "phone_mic",
        nights: [...byDay.values()].map((n) => ({
          day: n.day,
          asleep_minutes: n.asleep_minutes,
          bed_start: n.bed_start,
          wake_end: n.wake_end,
          // 2026-11-27 추가 지표 — 예전 앱 버전이 만든 결과엔 없어서 undefined(=안 보냄)
          deep_minutes: n.deep_minutes,
          light_minutes: n.light_minutes,
          rem_minutes: n.rem_minutes,
          awake_minutes: n.awake_minutes,
          awakenings: n.awakenings,
          sleep_efficiency: n.sleep_efficiency,
          breathing_rate: n.breathing_rate,
          breathing_detected_pct: n.breathing_detected_pct,
          apnea_count: n.apnea_count,
          hypopnea_count: n.hypopnea_count,
          // 2026-11-30 밝기·움직임 센서 기록(판정에는 안 씀) — 센서 없는 폰·예전 결과엔 없음
          sensor_series: n.sensor_series,
        })),
      }),
    });
    if (!res.ok) throw new Error(`/api/health/sleep ${res.status}`);
    await SleepSound.markUploaded({ sessionIds: nights.map((n) => n.sessionId) });
    window.dispatchEvent(new Event(HEALTH_UPDATED_EVENT));
    return res.json();
  } catch (err) {
    console.error("[SleepSound] 수면 결과 전송 실패 — 다음에 다시 보냄:", err);
    return null;
  }
}
