/* 스마트폰 건강 데이터(걸음수·수면) 연동.
 *
 * - 걸음수(안드로이드): **폰 센서**. Google Play 서비스의 Recording API 가 폰의 걸음 센서를 직접
 *   기록한다(앱 내장 플러그인 StepSensorPlugin.java). 삼성 헬스·Health Connect 를 거치지 않는다.
 *   2026-11-08 교체 — 삼성 헬스→Health Connect 쓰기가 기본 꺼짐이거나 몇 시간~하루씩 늦어서
 *   대부분 사용자에게 걸음이 안 들어왔다. 대신 "연결한 순간부터" 센다(과거 기록 X), 워치 걸음 X.
 * - 걸음수(iOS): HealthKit (@capgo/capacitor-health) 에서 **아이폰이 직접 센 걸음만** 읽는다(워치 걸음 제외).
 *   2026-12-07 — 안드로이드와 같은 기준(휴대폰 센서)으로 맞추고, 워치 걸음수는 비교용 참고 기록으로 따로 보낸다.
 * - 수면: Health Connect/HealthKit (@capgo/capacitor-health). 플러그인은 '조각' 목록만 줘서
 *   여기서 하룻밤으로 합친다(일어난 날짜 기준, 깬 구간 제외). 호흡음 측정으로 바꿀 예정.
 * 웹에서는 전부 no-op.
 *
 * 제품 원칙(2026-10-12 결정, HEALTH_DATA_INTEGRATION.md):
 * - 포인트 적립에 쓰지 않는다. 주간 리포트·동기 점검·AI 선인사 맥락으로만.
 * - 권한을 거절하거나 연동을 안 켜도 모든 기능이 그대로 동작해야 한다.
 */
import { Capacitor, registerPlugin } from "@capacitor/core";
import { Health } from "@capgo/capacitor-health";
import { HEALTH_UPDATED_EVENT, sleepMicWasUsed } from "../sleep/sleepSound";

// android/app/src/main/java/com/cheddar/care/StepSensorPlugin.java
const StepSensor = registerPlugin("StepSensor");

export function isNativeApp() {
  return Capacitor.isNativePlatform();
}

function isAndroid() {
  return Capacitor.getPlatform() === "android";
}

/**
 * 걸음수 연동을 켤 수 있는 플랫폼인지 — 안드로이드·아이폰 앱.
 * 2026-12-07: 아이폰도 켠다(to-do "수면은 마이크 사용자 시작, 걸음수는 HealthKit 센서 동시 수집, 웨어러블은 비교").
 * 아이폰 수면은 건강 앱이 아니라 휴대폰 마이크(src/sleep/)로만 재고, 건강 앱 수면은 워치 참고 기록으로만 읽는다.
 */
export function isHealthSupported() {
  return isNativeApp() && ["android", "ios"].includes(Capacitor.getPlatform());
}

// 연동 토글 상태. 기본값은 꺼짐 — 건강 데이터는 사용자가 직접 켜는 선택 기능.
// (키 이름은 걸음수만 있던 시절 그대로 — 이미 켠 사용자의 설정을 유지하기 위해)
export const HEALTH_SYNC_KEY = "health.steps";

export function isHealthSyncEnabled() {
  try {
    return localStorage.getItem(HEALTH_SYNC_KEY) === "on";
  } catch {
    return false;
  }
}

export function setHealthSyncEnabled(on) {
  try {
    localStorage.setItem(HEALTH_SYNC_KEY, on ? "on" : "off");
  } catch {
    // 저장소를 못 쓰면 이번 실행에서만 유지된다
  }
}

// 서버에 올릴 때 출처 표시. 나중에 출처별 품질 비교용.
function stepsSourceName() {
  return isAndroid() ? "phone_sensor" : "healthkit";
}
function sleepSourceName() {
  return isAndroid() ? "health_connect" : "healthkit";
}

// 같은 세션에서 너무 자주 올리지 않도록 — 앱 복귀 때마다 호출돼도 10분에 한 번만.
const SYNC_MIN_INTERVAL_MS = 10 * 60 * 1000;

// ───────────────────────── 사용 가능 여부 ─────────────────────────

/** Health Connect(안드로이드)/HealthKit(iOS)을 쓸 수 있는지 — 이제 안드로이드에선 수면용. */
export async function checkHealthAvailable() {
  if (!isHealthSupported()) return { available: false, reason: isNativeApp() ? "ios-disabled" : "web" };
  try {
    const res = await Health.isAvailable();
    return { available: !!res?.available, reason: res?.reason || "" };
  } catch (err) {
    console.error("[Health] isAvailable 실패:", err);
    return { available: false, reason: String(err?.message || err) };
  }
}

/** 걸음수를 읽을 수 있는지. 안드로이드=폰 센서(Play 서비스 버전), iOS=HealthKit. */
export async function checkStepsAvailable() {
  if (!isHealthSupported()) return { available: false, reason: isNativeApp() ? "ios-disabled" : "web" };
  if (!isAndroid()) return checkHealthAvailable();
  try {
    const res = await StepSensor.isAvailable();
    return { available: !!res?.available, reason: res?.reason || "" };
  } catch (err) {
    console.error("[StepSensor] isAvailable 실패:", err);
    return { available: false, reason: String(err?.message || err) };
  }
}

/** 연결할 수 있는 기기인지 — 안내 팝업 노출 판단용. 연결의 기준은 걸음수(안드로이드는 폰 센서). */
export async function checkAnyHealthAvailable() {
  return (await checkStepsAvailable()).available;
}

// ───────────────────────── 권한 ─────────────────────────

function authorizedSet(res) {
  return new Set(Array.isArray(res?.readAuthorized) ? res.readAuthorized : []);
}

/** 권한 창 없이 현재 허용 상태만 확인. { steps, sleep, any } */
export async function checkHealthPermissions() {
  const none = { steps: false, sleep: false, any: false };
  if (!isHealthSupported()) return none;
  let steps = false;
  let sleep = false;
  if (isAndroid()) {
    try {
      steps = !!(await StepSensor.checkActivityPermission())?.granted;
    } catch {
      steps = false;
    }
  }
  try {
    // 아이폰은 걸음수만 — 수면은 마이크로 재므로 건강 앱 수면을 기본 기록으로 쓰지 않는다
    const types = isAndroid() ? ["sleep"] : ["steps"];
    const got = authorizedSet(await Health.checkAuthorization({ read: types }));
    if (isAndroid()) sleep = got.has("sleep");
    else steps = got.has("steps");
  } catch {
    // Health Connect 미설치 등 — 수면만 없는 것으로 본다
  }
  return { steps, sleep, any: steps || sleep };
}

/**
 * 안드로이드 걸음 센서: '신체 활동' 권한 → 기록 시작(subscribe). 허용되면 true.
 * subscribe 한 순간부터 Play 서비스가 앱이 꺼져 있어도 계속 센다.
 */
async function connectStepSensor() {
  const perm = await StepSensor.requestActivityPermission();
  if (!perm?.granted) return false;
  await StepSensor.subscribe();
  return true;
}

// Date → 기기 로컬 날짜 "YYYY-MM-DD". (toISOString 은 UTC 라 자정 근처에 하루가 밀린다)
function localDayString(d) {
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
}

function rangeStart(days) {
  const start = new Date();
  start.setDate(start.getDate() - (days - 1));
  start.setHours(0, 0, 0, 0);
  return start;
}

// ───────────────────────── 걸음수 ─────────────────────────

/**
 * 최근 N일(오늘 포함) 일별 걸음수 합계. [{ day: "2026-10-19", steps: 6543 }, ...]
 * 안드로이드: 폰 센서(최대 10일 보관). iOS: HealthKit 에서 아이폰이 센 걸음만(워치 제외).
 */
export async function readDailySteps(days = 7) {
  if (!isNativeApp()) return [];
  if (isAndroid()) {
    // 혹시 Play 서비스 쪽 구독이 풀렸어도(데이터 초기화 등) 다시 걸어 둔다 — 이미 구독 중이면 무해
    await StepSensor.subscribe();
    const res = await StepSensor.readDailySteps({ days });
    return (res?.days || [])
      .map((r) => ({ day: r.day, steps: Math.round(Number(r.steps) || 0) }))
      .filter((r) => r.steps > 0)
      .sort((a, b) => (a.day < b.day ? -1 : 1));
  }

  return readHealthKitDailySteps(days, isIphoneStepSample);
}

// ── 아이폰 HealthKit 걸음수를 기기별로 나눠 읽기 ──
// 건강 앱 합계(queryAggregated)는 아이폰·워치 걸음을 합친 값이라, 기기를 나눠 보려면 조각(readSamples)을 직접 더한다.
// 아이폰·애플워치가 센 기록은 출처 번들 ID 가 com.apple.health 로 시작하고, 이름은 기기 이름("홍길동의 iPhone")이다.
const HEALTHKIT_STEP_SAMPLE_LIMIT = 20000;

function isWatchStepSample(s) {
  return /watch/i.test(String(s?.sourceName || ""));
}

function isAppleDeviceSample(s) {
  return String(s?.sourceId || "").startsWith("com.apple.health");
}

/** 아이폰이 직접 센 걸음 — 워치가 아닌 애플 기기 출처. 다른 앱이 쓴 걸음은 뺀다. */
function isIphoneStepSample(s) {
  return isAppleDeviceSample(s) && !isWatchStepSample(s);
}

/** 애플워치가 센 걸음 — 비교용 참고 기록(syncWatchSleepIfEnabled)이 쓴다. */
function isAppleWatchStepSample(s) {
  return isAppleDeviceSample(s) && isWatchStepSample(s);
}

/** (아이폰) 최근 N일 HealthKit 걸음 조각 중 keep 을 통과한 것만 날짜별로 더한다. [{ day, steps }] */
async function readHealthKitDailySteps(days, keep) {
  const res = await Health.readSamples({
    dataType: "steps",
    startDate: rangeStart(days).toISOString(),
    endDate: new Date().toISOString(),
    limit: HEALTHKIT_STEP_SAMPLE_LIMIT,
    ascending: true,
  });
  const samples = res?.samples || [];
  // 출처 번들 ID 규칙이 기기·OS 버전마다 다를 수 있어, 애플 기기 출처가 하나도 안 잡히면 이름(watch)으로만 가른다
  const anyApple = samples.some(isAppleDeviceSample);
  const byDay = new Map();
  for (const s of samples) {
    if (anyApple ? !keep(s) : keep === isIphoneStepSample ? isWatchStepSample(s) : !isWatchStepSample(s)) continue;
    const value = Number(s?.value);
    if (!Number.isFinite(value) || value <= 0) continue;
    const key = localDayString(new Date(s.startDate));
    byDay.set(key, (byDay.get(key) || 0) + value);
  }
  return [...byDay.entries()]
    .map(([day, steps]) => ({ day, steps: Math.round(steps) }))
    .filter((r) => r.steps > 0)
    .sort((a, b) => (a.day < b.day ? -1 : 1));
}

/**
 * 건강 앱(Health Connect / HealthKit)의 일별 걸음수 합계 — 휴대폰·워치 걸음을 건강 앱이 중복 없이 합친 값.
 * 안드로이드 '워치 기록 보내기'(참고 기록)가 쓴다.
 */
async function readHealthAppDailySteps(days) {
  const res = await Health.queryAggregated({
    dataType: "steps",
    startDate: rangeStart(days).toISOString(),
    endDate: new Date().toISOString(),
    bucket: "day",
    aggregation: "sum",
  });
  const byDay = new Map();
  for (const s of res?.samples || []) {
    const value = Number(s?.value ?? s?.values?.sum ?? 0);
    if (!Number.isFinite(value) || value < 0) continue;
    const key = localDayString(new Date(s.startDate));
    byDay.set(key, Math.round((byDay.get(key) || 0) + value));
  }
  return [...byDay.entries()]
    .map(([day, steps]) => ({ day, steps }))
    .sort((a, b) => (a.day < b.day ? -1 : 1));
}

// ───────────────────────── 수면 ─────────────────────────

// 깨어 있던 구간 — 수면 시간에서 뺀다. 나머지(asleep/rem/deep/light/미표기)는 잔 것으로 본다.
const AWAKE_STATES = new Set(["awake", "inBed"]);

/**
 * 수면 조각 목록 → 실제로 잔 구간 [{start, end}] 로 펼친다.
 * - 단계(stages) 정보가 있으면 단계별로 쪼개고 awake/inBed 단계는 버린다.
 * - 없으면 조각 자체를 하나의 구간으로. 조각이 awake/inBed 면 버린다.
 */
function asleepIntervals(samples) {
  const out = [];
  for (const s of samples) {
    if (s?.hasStageData && Array.isArray(s.stages) && s.stages.length > 0) {
      for (const st of s.stages) {
        if (AWAKE_STATES.has(st.stage)) continue;
        out.push({ start: new Date(st.startDate), end: new Date(st.endDate) });
      }
      continue;
    }
    if (AWAKE_STATES.has(s?.sleepState)) continue;
    out.push({ start: new Date(s.startDate), end: new Date(s.endDate) });
  }
  return out.filter((iv) => iv.end > iv.start);
}

/** 겹치는 구간을 합친다(폰+워치가 같은 밤을 둘 다 기록해도 두 배로 안 세게). */
function mergeIntervals(intervals) {
  const sorted = [...intervals].sort((a, b) => a.start - b.start);
  const merged = [];
  for (const iv of sorted) {
    const last = merged[merged.length - 1];
    if (last && iv.start <= last.end) {
      if (iv.end > last.end) last.end = iv.end;
    } else {
      merged.push({ start: new Date(iv.start), end: new Date(iv.end) });
    }
  }
  return merged;
}

/**
 * 조각 → 하룻밤. 각 구간을 **끝난(일어난) 날짜**에 붙이고 그 날의 구간을 전부 합산한다.
 * 반환: [{ day, asleep_minutes, bed_start, wake_end }, ...] (day 오름차순)
 *
 * 수면 조각은 플러그인이 집계를 지원하지 않아 여기서 직접 합친다. 자정을 넘겨 자므로
 * 잠든 날이 아니라 깬 날이 "그 밤"이다. 낮잠도 같은 날에 더해진다(별도 구분 X).
 */
export function buildNightsFromSamples(samples) {
  const byDay = new Map();
  for (const iv of mergeIntervals(asleepIntervals(samples))) {
    const key = localDayString(iv.end);
    const night = byDay.get(key) || { minutes: 0, start: iv.start, end: iv.end };
    night.minutes += (iv.end - iv.start) / 60000;
    if (iv.start < night.start) night.start = iv.start;
    if (iv.end > night.end) night.end = iv.end;
    byDay.set(key, night);
  }
  return [...byDay.entries()]
    .map(([day, n]) => ({
      day,
      asleep_minutes: Math.round(n.minutes),
      bed_start: n.start.toISOString(),
      wake_end: n.end.toISOString(),
    }))
    .sort((a, b) => (a.day < b.day ? -1 : 1));
}

/** 최근 N일 수면 조각을 건강 앱에서 그대로 읽는다. */
async function readSleepSamples(days, limit = 500) {
  if (!isNativeApp()) return [];
  // 첫날 밤은 전날 저녁에 시작하므로 조회 시작을 하루 앞당긴다.
  const start = rangeStart(days);
  start.setDate(start.getDate() - 1);
  const res = await Health.readSamples({
    dataType: "sleep",
    startDate: start.toISOString(),
    endDate: new Date().toISOString(),
    limit,
    ascending: true,
  });
  return res?.samples || [];
}

/** 최근 N일 밤 수면을 읽어 하룻밤 단위로 만든다. */
export async function readNightlySleep(days = 7) {
  return buildNightsFromSamples(await readSleepSamples(days));
}

// ───────────────────────── 워치 수면 기록(참고 보관) ─────────────────────────
// 안드로이드는 갤럭시 워치(삼성 헬스 → Health Connect), 아이폰은 애플워치(건강 앱 = HealthKit).
// 2026-12-06: 걸음수도 같은 토글로 참고 기록(POST /api/health/steps-reference)을 보낸다.
// 아이폰 걸음수 참고 기록은 애플워치가 센 걸음만 보낸다(2026-12-07) — 회원 걸음수(아이폰이 센 걸음)와 견주기 위해.
// 워치 등 건강 앱이 기록한 수면을 **단계 구간째** 서버에 올린다(POST /api/health/sleep-sessions).
// 휴대폰 소리 측정과 같은 밤을 비교하기 위한 연구용이라, 올린 값은 **관리자 화면에서만** 본다 —
// 회원 화면·채팅·리포트에는 쓰지 않고, 소리 측정 기록(/api/health/sleep)과도 섞이지 않는다.
// 걸음수 토글과는 별개의 선택 기능(2026-12-01).

export const WATCH_SLEEP_KEY = "health.watchSleep";
const STAGE_NAMES = new Set(["awake", "light", "deep", "rem", "asleep", "inBed"]);
const MAX_SESSIONS = 100;
const MAX_STAGES = 2000;

/** 워치 수면 기록 보내기를 쓸 수 있는 플랫폼인지 — 안드로이드·아이폰 앱. */
export function isWatchSleepSupported() {
  return isNativeApp() && ["android", "ios"].includes(Capacitor.getPlatform());
}

/** 워치 수면을 읽을 건강 앱(Health Connect / HealthKit)을 이 기기에서 쓸 수 있는지. */
export async function checkWatchSleepAvailable() {
  if (!isWatchSleepSupported()) return { available: false, reason: "web" };
  try {
    const res = await Health.isAvailable();
    return { available: !!res?.available, reason: res?.reason || "" };
  } catch (err) {
    console.error("[Health] isAvailable 실패:", err);
    return { available: false, reason: String(err?.message || err) };
  }
}

export function isWatchSleepEnabled() {
  try {
    return localStorage.getItem(WATCH_SLEEP_KEY) === "on";
  } catch {
    return false;
  }
}

function setWatchSleepEnabled(on) {
  try {
    localStorage.setItem(WATCH_SLEEP_KEY, on ? "on" : "off");
  } catch {
    // 저장소를 못 쓰면 이번 실행에서만 유지된다
  }
}

/**
 * 수면 조각 → 서버에 올릴 기록 목록. 단계 구간은 받은 그대로(깬 구간 포함) 담는다.
 * 단계 정보가 없는 조각은 잔 것(asleep/rem/deep/light)만 단계 없이 올린다.
 * 반환: [{ day, start, end, source_name, device_type, stages: [{start, end, stage}] }]
 */
export function buildReferenceSessions(samples) {
  const out = [];
  for (const s of samples) {
    const start = new Date(s?.startDate);
    const end = new Date(s?.endDate);
    if (!(end > start)) continue;
    let stages = [];
    if (s?.hasStageData && Array.isArray(s.stages) && s.stages.length > 0) {
      stages = s.stages
        .filter((st) => STAGE_NAMES.has(st?.stage) && new Date(st.endDate) > new Date(st.startDate))
        .slice(0, MAX_STAGES)
        .map((st) => ({
          start: new Date(st.startDate).toISOString(),
          end: new Date(st.endDate).toISOString(),
          stage: st.stage,
        }));
    } else if (AWAKE_STATES.has(s?.sleepState)) {
      continue;
    }
    out.push({
      day: localDayString(end),
      start: start.toISOString(),
      end: end.toISOString(),
      source_name: s?.sourceName ? String(s.sourceName).slice(0, 128) : null,
      device_type: s?.deviceType ? String(s.deviceType).slice(0, 32) : null,
      stages,
    });
  }
  return out.slice(-MAX_SESSIONS);
}

// 아이폰 건강 앱은 수면을 '단계 하나 = 조각 하나'로 준다(밤 하나가 수십 조각). 같은 출처의 조각이
// 이만큼 안 끊기고 이어지면 한 번의 잠으로 묶는다.
const HEALTHKIT_SESSION_GAP_MS = 60 * 60 * 1000;
const ASLEEP_STAGES = new Set(["light", "deep", "rem", "asleep"]);

/**
 * (아이폰) 건강 앱 수면 조각 → 서버에 올릴 기록 목록. 출처(기기)별로 시간순 정렬 후, 1시간 넘게 끊기지 않은
 * 조각들을 한 기록으로 묶고 각 조각을 단계 구간으로 담는다. 잔 단계가 하나도 없는 묶음(침대에 있음만)은 뺀다.
 * 기기 이름("홍길동의 Apple Watch")에는 사람 이름이 들어가므로 보내지 않고, 기기 종류만 watch/phone 으로 보낸다.
 * 반환 모양은 buildReferenceSessions 와 같다.
 */
export function buildReferenceSessionsFromHealthKit(samples) {
  const bySource = new Map();
  for (const s of samples) {
    const start = new Date(s?.startDate);
    const end = new Date(s?.endDate);
    if (!(end > start) || !STAGE_NAMES.has(s?.sleepState)) continue;
    const key = s?.sourceId || s?.sourceName || "";
    if (!bySource.has(key)) bySource.set(key, []);
    bySource.get(key).push({ start, end, stage: s.sleepState, sourceId: s?.sourceId, sourceName: s?.sourceName });
  }
  const out = [];
  for (const list of bySource.values()) {
    list.sort((a, b) => a.start - b.start);
    let group = null;
    const flush = () => {
      if (!group || !group.stages.some((st) => ASLEEP_STAGES.has(st.stage))) return;
      const name = String(group.sourceName || "");
      out.push({
        day: localDayString(group.end),
        start: group.start.toISOString(),
        end: group.end.toISOString(),
        source_name: group.sourceId ? String(group.sourceId).slice(0, 128) : null,
        device_type: /watch/i.test(name) ? "watch" : /iphone/i.test(name) ? "phone" : null,
        stages: group.stages.slice(0, MAX_STAGES).map((st) => ({
          start: st.start.toISOString(),
          end: st.end.toISOString(),
          stage: st.stage,
        })),
      });
    };
    for (const piece of list) {
      if (group && piece.start - group.end < HEALTHKIT_SESSION_GAP_MS) {
        group.stages.push(piece);
        if (piece.end > group.end) group.end = piece.end;
      } else {
        flush();
        group = { start: piece.start, end: piece.end, sourceId: piece.sourceId, sourceName: piece.sourceName, stages: [piece] };
      }
    }
    flush();
  }
  out.sort((a, b) => (a.start < b.start ? -1 : 1));
  return out.slice(-MAX_SESSIONS);
}

/** 워치 기록 읽기 권한 — { sleep, steps }. 걸음수는 2026-12-06 추가라, 그 전에 켠 사용자는 수면만 있을 수 있다. */
async function watchReadPermissions() {
  try {
    const got = authorizedSet(await Health.checkAuthorization({ read: ["sleep", "steps"] }));
    return { sleep: got.has("sleep"), steps: got.has("steps") };
  } catch {
    return { sleep: false, steps: false }; // Health Connect 미설치 등
  }
}

let lastWatchSleepSyncAt = 0;

/**
 * 워치 기록 보내기가 켜져 있고 권한이 있으면 수면·걸음수 참고 기록을 올린다. 앱 진입·복귀 시 호출.
 * 수면과 걸음수는 서로 독립 — 한쪽이 실패하거나 권한이 없어도 다른 쪽은 올린다.
 * 반환: { saved: 수면 기록 수, stepsSaved: 걸음수 날짜 수 } | null
 */
export async function syncWatchSleepIfEnabled({ force = false } = {}) {
  if (!isWatchSleepSupported() || !isWatchSleepEnabled()) return null;
  if (!force && Date.now() - lastWatchSleepSyncAt < SYNC_MIN_INTERVAL_MS) return null;
  lastWatchSleepSyncAt = Date.now();
  const perm = await watchReadPermissions();
  if (!perm.sleep && !perm.steps) return null;
  const out = { saved: 0, stepsSaved: 0 };
  // 삼성 헬스 → Health Connect 는 늦게 넘어올 수 있어 매번 최근 7일을 다시 올린다(같은 기록은 덮어씀)
  if (perm.sleep) {
    try {
      const sessions = isAndroid()
        ? buildReferenceSessions(await readSleepSamples(7))
        : buildReferenceSessionsFromHealthKit(await readSleepSamples(7, 3000));
      if (sessions.length > 0) {
        out.saved = (await post("/api/health/sleep-sessions", { source: sleepSourceName(), sessions }))?.saved ?? 0;
      }
    } catch (err) {
      console.error("[Health] 워치 수면 기록 전송 실패:", err);
    }
  }
  // 걸음수 참고 기록(2026-12-06) — 회원에게 보이는 걸음수(폰 센서)와 따로, 관리자 비교용으로만 저장된다
  if (perm.steps) {
    try {
      const days = isAndroid()
        ? (await readHealthAppDailySteps(7)).filter((d) => d.steps > 0)
        : await readHealthKitDailySteps(7, isAppleWatchStepSample);
      if (days.length > 0) {
        out.stepsSaved = (await post("/api/health/steps-reference", { source: sleepSourceName(), days }))?.saved ?? 0;
      }
    } catch (err) {
      console.error("[Health] 워치 걸음수 전송 실패:", err);
    }
  }
  return out;
}

/**
 * 워치 기록 보내기 켜기/끄기. 켤 때 건강 앱(Health Connect / HealthKit)의 수면·걸음수 읽기 권한을 묻는다.
 * 반환: { status: "on" | "off" | "denied" | "unavailable", saved?, stepsSaved? }
 */
export async function setWatchSleep(enabled) {
  if (!enabled) {
    setWatchSleepEnabled(false);
    return { status: "off" };
  }
  if (!isWatchSleepSupported() || !(await checkWatchSleepAvailable()).available) return { status: "unavailable" };
  // 아이폰은 사용자가 거절했는지 앱이 알 수 없다(HealthKit 정책) — 권한 창이 한 번 떴으면 허용으로 보이고,
  // 거절했다면 읽히는 기록이 0개일 뿐이다
  const got = authorizedSet(await Health.requestAuthorization({ read: ["sleep", "steps"] }));
  if (!got.has("sleep") && !got.has("steps")) return { status: "denied" };
  setWatchSleepEnabled(true);
  const res = await syncWatchSleepIfEnabled({ force: true });
  return { status: "on", saved: res?.saved ?? 0, stepsSaved: res?.stepsSaved ?? 0 };
}

// ───────────────────────── 서버 동기화 ─────────────────────────

async function post(path, body) {
  const res = await fetch(path, {
    method: "POST",
    credentials: "include",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!res.ok) throw new Error(`${path} ${res.status}`);
  return res.json();
}

/**
 * 허용된 데이터만 읽어 서버에 올린다. 권한 창은 띄우지 않는다.
 * 걸음·수면은 서로 독립 — 한쪽이 실패해도 다른 쪽은 올린다.
 * 반환: { steps: 서버응답|null, sleep: 서버응답|null } — 둘 다 null 이면 올린 게 없음.
 */
export async function syncHealthToServer(days = 7) {
  const result = { steps: null, sleep: null };
  if (!isNativeApp()) return result;
  const perm = await checkHealthPermissions();
  if (perm.steps) {
    try {
      const rows = await readDailySteps(days);
      if (rows.length > 0) {
        result.steps = await post("/api/health/steps", { source: stepsSourceName(), days: rows });
      }
    } catch (err) {
      console.error("[Health] 걸음수 동기화 실패:", err);
    }
  }
  // 휴대폰 마이크로 수면을 재기 시작한 사용자는 Health Connect 수면을 올리지 않는다 —
  // 서버는 날짜당 한 줄이라 나중에 올린 쪽이 마이크 결과를 덮어쓰기 때문(src/sleep/sleepSound.js)
  if (perm.sleep && !sleepMicWasUsed()) {
    try {
      const nights = await readNightlySleep(days);
      if (nights.length > 0) {
        result.sleep = await post("/api/health/sleep", { source: sleepSourceName(), nights });
      }
    } catch (err) {
      console.error("[Health] 수면 동기화 실패:", err);
    }
  }
  if (result.steps || result.sleep) window.dispatchEvent(new Event(HEALTH_UPDATED_EVENT));
  return result;
}

/**
 * 연동 켜기 전체 흐름 — 설정 토글과 홈 안내 팝업이 같이 쓴다.
 * 안드로이드: '신체 활동' 권한(걸음 센서) → Health Connect 가 있으면 수면 권한 → 바로 동기화.
 * iOS: HealthKit 걸음수 읽기 권한 하나(수면은 마이크로 재므로 묻지 않는다).
 * 반환: { status, stepsGranted, sleepGranted, gotSteps, gotSleep }
 *   status: "connected" | "no-data" | "denied" | "unavailable"
 *   안드로이드 걸음 센서는 연결한 순간부터 세므로 처음엔 데이터가 없어도 "connected".
 * 예외는 그대로 던진다(호출 쪽에서 '연동 실패' 안내).
 */
export async function connectHealth() {
  const stepsAvail = await checkStepsAvailable();
  if (!stepsAvail.available) return { status: "unavailable" };

  let stepsGranted = false;
  let sleepGranted = false;
  if (isAndroid()) {
    // 2026-11-08: 안드로이드는 Health Connect 수면 권한을 더 묻지 않는다 — 수면은 홈 카드의
    // 소리 측정(src/sleep/)으로 잰다. 권한 창은 '신체 활동' 하나.
    if (stepsAvail.available) stepsGranted = await connectStepSensor();
  } else {
    const got = authorizedSet(await Health.requestAuthorization({ read: ["steps"] }));
    stepsGranted = got.has("steps");
  }
  if (!stepsGranted && !sleepGranted) return { status: "denied", stepsGranted, sleepGranted };

  setHealthSyncEnabled(true);
  const result = await syncHealthIfEnabled({ force: true });
  const gotSteps = !!result?.steps?.latest_day;
  const gotSleep = !!result?.sleep?.latest_day;
  const connected = gotSteps || gotSleep || (isAndroid() && stepsGranted);
  return {
    status: connected ? "connected" : "no-data",
    stepsGranted,
    sleepGranted,
    gotSteps,
    gotSleep,
  };
}

/** 연결 직후 안내 문구 — 폰 센서는 지금부터 세기 시작하므로 그렇게 알려 준다. */
export function connectedMessage(stepsGranted, gotSleep) {
  const parts = [];
  if (stepsGranted) {
    parts.push(isAndroid() ? "걸음수는 지금부터 휴대폰이 직접 세요." : "아이폰이 센 걸음수를 건강 앱에서 가져와요.");
  }
  if (gotSleep) parts.push("수면 기록도 연결됐어요.");
  return `연결됐어요! ${parts.join(" ")} 체다가 대화할 때 참고할게요.`;
}

/**
 * 예전(Health Connect 걸음수) 방식으로 연동을 켜 둔 사용자 — 토글은 켜져 있는데
 * 걸음 센서 권한이 없다. 설정 화면에서 '다시 연결' 안내를 띄우는 데 쓴다.
 */
export async function stepsNeedReconnect() {
  if (!isNativeApp() || !isAndroid() || !isHealthSyncEnabled()) return false;
  const avail = await checkStepsAvailable();
  if (!avail.available) return false;
  const perm = await checkHealthPermissions();
  return !perm.steps;
}

let lastSyncAt = 0;

/** 토글이 켜져 있으면 동기화. 앱 진입·복귀 시 호출. 웹/꺼짐이면 null. */
export async function syncHealthIfEnabled({ force = false } = {}) {
  if (!isHealthSupported() || !isHealthSyncEnabled()) return null;
  if (!force && Date.now() - lastSyncAt < SYNC_MIN_INTERVAL_MS) return null;
  lastSyncAt = Date.now();
  try {
    return await syncHealthToServer();
  } catch (err) {
    console.error("[Health] 건강 데이터 동기화 실패:", err);
    return null;
  }
}
