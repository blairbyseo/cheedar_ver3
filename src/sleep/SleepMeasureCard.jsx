/* 홈 '수면' 카드 — 결과만 보여 준다(안드로이드 앱). 2026-11-08 사용자 결정으로 단순화.
 *
 * 켜기는 홈 팝업(HealthInvite)의 [허용] 한 번, 끄기는 설정 → 건강 데이터.
 * 측정은 '매일 밤 자동'(SleepRecordService) — 밤에 스스로 시작, 오전 11시에 끝(안드로이드, 2026-12-07).
 * 아침에 잠금을 풀면 그때까지의 결과가 먼저 나온다(측정은 11시까지 계속) — 그 결과가 있으면 '재는 중' 대신 보여 준다.
 * 그래서 홈에는 어젯밤 결과(또는 지금 재는 중)만 한 줄로 보여 주고, 아무것도 없으면 카드를 숨긴다.
 * 결과는 숫자와 시각만 보여 준다(설명 문구 없이 — 2026-11-08 사용자 결정). 평가·목표도 없이 사실만.
 *
 * 회원이 고칠 수 있게(2026-12-17): 서버의 가장 최근 밤(GET /api/health/sleep/latest)을 함께 읽어,
 * 폰에 남은 마지막 결과보다 같거나 새 날이면 서버 값(회원이 고친 시각 포함)을 보여 주고 [수정]을 단다.
 * [수정] → SleepEditSheet(바텀시트). 소리 측정(phone_mic) 밤만 — 워치 기록만 있는 사람에겐 카드를 새로 띄우지 않는다.
 * 아침 확인 질문(2026-12-17 사용자 결정): 오늘 아침에 끝난 밤을 아직 고치지도 확인하지도 않았으면
 * "어젯밤 수면 시각이 맞나요? [맞아요] [고칠래요]"를 카드 안에 보여 준다. 답하면 사라지고 작은 [수정]만 남는다.
 * "맞아요"도 서버에 남겨(confirmed_at) 수면 판정을 고칠 때 정답 자료로 쓴다.
 *
 * 아이폰(2026-12-05): 밤에 한 번 시작을 눌러야 한다 — 수면 기록을 켠 사용자에게 카드를 항상 보여 주고(2026-12-06, 낮엔 흐린 버튼) 밤 구간(밤 9시~오전 9시)에
 * [오늘 밤 측정 시작] 버튼을, 시작한 뒤에는 [오늘 측정 끝내기] 버튼을 보여 준다. 밤 9시 알림을 눌러도 시작된다.
 */
import { useEffect, useState } from "react";
import { App as CapApp } from "@capacitor/app";
import {
  HEALTH_UPDATED_EVENT,
  SLEEP_UPDATED_EVENT,
  isSleepSoundAvailable,
  getSleepStatus,
  isSleepManualStart,
  loadLastSleepResult,
  startTonightSleep,
  stopTonightSleep,
} from "./sleepSound";
import { confirmSleepTimes, fetchLatestSleep } from "./sleepEdit";
import SleepEditSheet from "./SleepEditSheet";
import "./SleepMeasure.css";

function hhmm(value) {
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return "";
  return `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
}

function formatMinutes(min) {
  const h = Math.floor(min / 60);
  const m = min % 60;
  if (h === 0) return `${m}분`;
  return m === 0 ? `${h}시간` : `${h}시간 ${m}분`;
}

/** 기기 시간대의 오늘 날짜("YYYY-MM-DD") — 서버의 day(일어난 날)와 견준다. */
function todayStr() {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

/** 오늘 오후 1시 전에 끝난 결과면 "어젯밤", 아니면 날짜(예: "11월 8일"). */
function nightLabel(result) {
  const end = new Date(result.wake_end);
  const now = new Date();
  if (end.toDateString() === now.toDateString() && end.getHours() < 13) return "어젯밤";
  return `${end.getMonth() + 1}월 ${end.getDate()}일`;
}

export default function SleepMeasureCard() {
  const [status, setStatus] = useState(null);
  const [last, setLast] = useState(loadLastSleepResult);
  const [serverNight, setServerNight] = useState(null);
  const [editing, setEditing] = useState(false);

  useEffect(() => {
    let alive = true;
    const load = () => {
      getSleepStatus()
        .then((s) => {
          if (!alive) return;
          setStatus(s);
          setLast(loadLastSleepResult());
        })
        .catch((err) => console.error("[SleepCard] 상태 확인 실패:", err));
      if (isSleepSoundAvailable()) {
        fetchLatestSleep()
          .then((n) => { if (alive) setServerNight(n); })
          .catch((err) => console.error("[SleepCard] 최근 수면 불러오기 실패:", err));
      }
    };
    load();
    // 밤사이 자동 측정이 끝나 결과가 올라왔으면 앱으로 돌아올 때 다시 읽는다
    const sub = CapApp.addListener("appStateChange", ({ isActive }) => {
      if (isActive) load();
    });
    window.addEventListener(SLEEP_UPDATED_EVENT, load);
    window.addEventListener(HEALTH_UPDATED_EVENT, load);
    return () => {
      alive = false;
      window.removeEventListener(SLEEP_UPDATED_EVENT, load);
      window.removeEventListener(HEALTH_UPDATED_EVENT, load);
      sub.then((h) => h.remove()).catch(() => {});
    };
  }, []);

  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");

  // 보여 줄 결과: 서버의 최근 밤이 폰에 남은 결과보다 같거나 새 날이면 서버 값(고친 시각 포함)
  const fromServer =
    !!serverNight && serverNight.source === "phone_mic" && serverNight.bed_start && serverNight.wake_end &&
    (!last || !last.day || serverNight.day >= last.day);
  const shown = fromServer ? serverNight : last;

  const manual = isSleepManualStart();
  // 안드로이드: 아침에 먼저 나온 결과(같은 측정)가 있으면 11시 전이라도 결과를 보여 준다
  const hasResult = !manual && !!last && !!status?.sessionId && last.sessionId === status.sessionId;
  const running = !!status?.running && !hasResult;
  const armed = manual && !!status?.autoArmed;
  const canStart = manual && !!status?.canStartTonight;
  // 아이폰: 수면 기록을 켠 사용자에게는 카드를 항상 보여 준다(2026-12-06) — 낮에는 흐린 버튼으로
  const alwaysShow = manual && !!status?.autoEnabled;
  if (!alwaysShow && !running && !shown) return null;

  async function handleStart() {
    if (busy) return;
    setBusy(true);
    setNotice("");
    const { status: st } = await startTonightSleep();
    if (st === "denied") setNotice("마이크 권한이 필요해요. 아이폰 설정 → Cheddar 에서 마이크를 켜 주세요.");
    else if (st === "failed") setNotice("마이크를 켜지 못했어요. 잠시 후 다시 눌러 주세요.");
    setBusy(false);
  }

  async function handleStop() {
    if (busy) return;
    setBusy(true);
    await stopTonightSleep().catch((err) => console.error("[SleepCard] 측정 끝내기 실패:", err));
    setBusy(false);
  }

  const showResult = !!shown && !armed && !(!manual && running);
  const canEdit = showResult && fromServer && serverNight.editable;
  // 오늘 아침 밤을 아직 고치지도 "맞아요"라고 하지도 않았으면 카드 안에서 한 번 묻는다
  const askConfirm = canEdit && !serverNight.edited && !serverNight.confirmed && serverNight.day === todayStr();

  async function handleConfirm() {
    if (busy) return;
    setBusy(true);
    setNotice("");
    try {
      setServerNight(await confirmSleepTimes(serverNight.day));
    } catch (err) {
      setNotice(err.message);
    }
    setBusy(false);
  }

  // 아이폰 상태 문구 — 결과가 있으면 결과 아래에, 없으면 이 한 줄만
  let manualLine = "";
  if (alwaysShow) {
    if (armed && running) manualLine = `${status.startedAt ? `${hhmm(status.startedAt)}부터 ` : ""}재고 있어요. 아침에 잠금을 풀면 끝나요`;
    else if (armed) manualLine = "휴대폰을 잠그면 재기 시작해요. 아침에 잠금을 풀면 끝나요";
    else if (running) manualLine = "측정이 멈췄어요. 다시 시작하면 이어서 재요";
    else if (canStart) manualLine = "누르고 휴대폰을 잠그면 재기 시작해요. 소리는 저장하지 않아요";
    else manualLine = "밤 9시부터 시작할 수 있어요";
  }

  return (
    <section className="sleep-card" aria-label="수면" data-tour="home-sleep">
      <div className="sleep-card-head">
        <h3>수면</h3>
        {(manual ? armed : running) && <span className="sleep-card-live">{running ? "재는 중" : "준비됨"}</span>}
        {canEdit && !askConfirm && (
          <button type="button" className="sleep-card-edit" onClick={() => setEditing(true)}>
            수정
          </button>
        )}
      </div>
      {!manual && running && (
        <p className="sleep-card-desc">
          {status.startedAt ? `${hhmm(status.startedAt)}부터 ` : ""}재고 있어요
        </p>
      )}
      {showResult && (
        <div className="sleep-card-result">
          <span className="sleep-card-label">{nightLabel(shown)}</span>
          <strong>{formatMinutes(shown.asleep_minutes)}</strong>
          <span>
            {hhmm(shown.bed_start)} ~ {hhmm(shown.wake_end)}
            {fromServer && serverNight.edited && " · 고침"}
          </span>
        </div>
      )}
      {askConfirm && (
        <div className="sleep-card-ask">
          <p>어젯밤 수면 시각이 맞나요?</p>
          <div className="sleep-card-ask-buttons">
            <button type="button" className="sleep-card-ask-yes" onClick={handleConfirm} disabled={busy}>
              맞아요
            </button>
            <button type="button" className="sleep-card-ask-edit" onClick={() => setEditing(true)} disabled={busy}>
              고칠래요
            </button>
          </div>
        </div>
      )}
      {editing && (
        <SleepEditSheet
          night={serverNight}
          onClose={() => setEditing(false)}
          onSaved={(n) => {
            setServerNight(n);
            setEditing(false);
          }}
        />
      )}
      {manualLine && <p className="sleep-card-desc">{manualLine}</p>}
      {alwaysShow &&
        (armed ? (
          <button type="button" className="sleep-card-button sleep-card-button-sub" onClick={handleStop} disabled={busy}>
            오늘 측정 끝내기
          </button>
        ) : (
          <button type="button" className="sleep-card-button" onClick={handleStart} disabled={busy || !canStart}>
            {busy ? "준비하는 중…" : "오늘 밤 측정 시작"}
          </button>
        ))}
      {notice && <p className="sleep-card-desc">{notice}</p>}
    </section>
  );
}
