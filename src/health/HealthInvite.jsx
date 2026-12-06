/* '걸음수·수면 자동 기록' 안내 팝업 — 앱 진입 시 아래에서 올라오는 시트. 앱에서만.
 *
 * 2026-11-08 사용자 결정: "팝업에서 허용 한 번 누르면 끝". [허용] 한 번으로
 *  - 걸음수: '신체 활동' 권한 → 휴대폰 걸음 센서 연결
 *  - 수면(안드로이드): 마이크 권한 → '매일 밤 자동 기록' 켜기(밤에 화면이 꺼져 있을 때만 재고, 아침 첫 잠금 해제에 끝)
 * 이 순서로 안드로이드 권한 창이 이어서 뜬다(권한 창 자체는 OS 가 띄워 생략할 수 없다).
 * 시스템 권한 창을 바로 띄우지 않고 이 팝업으로 설명한 뒤 [허용]을 눌렀을 때만 띄운다
 * (안드로이드는 권한을 두 번 거절하면 창을 다시 안 띄워 준다 — 설명 없이 띄워 거절당하면 기회를 잃는다).
 *
 * 워치 수면 기록(2026-12-01 사용자 결정): 위 팝업 뒤에(또는 이미 다 켠 사용자는 단독으로) "갤럭시 워치를 사용하고
 * 있나요?" 시트를 한 번 더 띄운다. 워치를 쓰는 사람만 [허용]을 누르고, 그때만 헬스 커넥트 수면 읽기 권한 창이 뜬다.
 * 워치 기록은 휴대폰 소리 측정이 잘 되는지 견주어 보는 참고 자료라 앱 화면에는 결과를 보여주지 않는다
 * (끄기는 설정 → 건강 데이터). 노출 규칙은 아래와 같되 따로 센다(WATCH_INVITE_KEY).
 *
 * 노출 규칙: 아직 켜지 않은 항목이 있을 때. 첫 진입에 한 번 → '나중에' 누르면 7일 뒤 한 번 더 → 그 뒤로는 안 띄움.
 * 설정에서 걸음수를 직접 끈 사람에게는 걸음수를 다시 묻지 않는다. 같은 날 동기 점검 창이 뜨면 양보.
 */
import { useEffect, useState } from "react";
import {
  HEALTH_SYNC_KEY,
  isNativeApp,
  WATCH_SLEEP_KEY,
  checkAnyHealthAvailable,
  checkWatchSleepAvailable,
  checkHealthPermissions,
  connectHealth,
  isHealthSyncEnabled,
  isWatchSleepEnabled,
  isWatchSleepSupported,
  setWatchSleep,
} from "./healthData";
import { getSleepStatus, isSleepManualStart, isSleepSoundAvailable, setAutoSleep } from "../sleep/sleepSound";
import { motivationCheckPending } from "../motivationSnooze";
import "../MotivationCheck.css"; // 시트 모양(mot-overlay/mot-sheet/버튼)을 동기 점검 창과 같이 쓴다

// 수면 자동 측정이 생기면서 다시 한 번 묻도록 키를 바꿨다(이전: "health.invite")
const INVITE_KEY = "health.invite2"; // { shown: 나중에 누른 횟수, at: 마지막 '나중에' ms, done: 더 안 띄움 }

const WATCH_INVITE_KEY = "health.inviteWatch"; // 워치 수면 기록 시트용 — 같은 모양
const MAX_DISMISS = 2;
const REMIND_AFTER_MS = 7 * 24 * 60 * 60 * 1000;

function loadInvite(key = INVITE_KEY) {
  try {
    return JSON.parse(localStorage.getItem(key)) || {};
  } catch {
    return {};
  }
}

function saveInvite(state, key = INVITE_KEY) {
  try {
    localStorage.setItem(key, JSON.stringify(state));
  } catch {
    // 저장소를 못 쓰면 다음 실행에 다시 보일 수 있다 — 치명적이지 않음
  }
}

function stepsTurnedOffByUser() {
  try {
    return localStorage.getItem(HEALTH_SYNC_KEY) === "off";
  } catch {
    return true;
  }
}

function inviteAllowedNow(key = INVITE_KEY) {
  if (!isNativeApp()) return false;
  const inv = loadInvite(key);
  if (inv.done || (inv.shown ?? 0) >= MAX_DISMISS) return false;
  if ((inv.shown ?? 0) === 0) return true;
  return Date.now() - (inv.at ?? 0) >= REMIND_AFTER_MS;
}

/** 이번에 물어볼 것: { steps, sleep } — 둘 다 false 면 팝업을 띄우지 않는다. */
async function whatToAsk() {
  // 토글이 켜져 있어도 '신체 활동' 권한이 없으면(예전 방식으로 켰거나 권한을 뺀 경우) 다시 묻는다
  const stepsReady = isHealthSyncEnabled() && !!(await checkHealthPermissions())?.steps;
  const steps = !stepsReady && !stepsTurnedOffByUser() && (await checkAnyHealthAvailable());
  let sleep = false;
  if (isSleepSoundAvailable()) {
    const s = await getSleepStatus().catch(() => null);
    sleep = !!s && !s.autoEnabled;
  }
  return { steps, sleep };
}

/** 워치 수면 기록을 물어볼지 — 헬스 커넥트를 쓸 수 있고, 아직 안 켰고, 설정에서 직접 끈 적도 없을 때. */
async function shouldAskWatch() {
  if (!isWatchSleepSupported() || isWatchSleepEnabled() || !inviteAllowedNow(WATCH_INVITE_KEY)) return false;
  try {
    if (localStorage.getItem(WATCH_SLEEP_KEY) === "off") return false;
  } catch {
    return false;
  }
  return !!(await checkWatchSleepAvailable()).available;
}

export default function HealthInvite() {
  const [visible, setVisible] = useState(false);
  const [ask, setAsk] = useState({ steps: false, sleep: false });
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [finished, setFinished] = useState(false); // 결과 문구만 남기고 버튼 숨김
  const [stage, setStage] = useState("main"); // "main" 걸음수·수면 → "watch" 워치 수면 기록
  const [watchPending, setWatchPending] = useState(false); // main 뒤에 워치 시트를 이어 띄울지

  useEffect(() => {
    if (!isNativeApp()) return undefined;
    let cancelled = false;
    (async () => {
      // 동기 점검 창이 뜨는 진입이면 이번엔 양보 — 노출 횟수는 차감하지 않는다
      if (await motivationCheckPending()) return;
      const next = inviteAllowedNow() ? await whatToAsk() : { steps: false, sleep: false };
      const watch = await shouldAskWatch();
      if (cancelled) return;
      const main = next.steps || next.sleep;
      if (!main && !watch) return;
      setAsk(next);
      setWatchPending(main && watch);
      setStage(main ? "main" : "watch");
      setVisible(true);
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  if (!visible) return null;

  /** main 시트를 닫을 때 — 워치 시트가 남아 있으면 그쪽으로 넘어간다. */
  function closeMain() {
    if (!watchPending) {
      setVisible(false);
      return;
    }
    setWatchPending(false);
    setFinished(false);
    setMessage("");
    setStage("watch");
  }

  function handleWatchLater() {
    const inv = loadInvite(WATCH_INVITE_KEY);
    saveInvite({ ...inv, shown: (inv.shown ?? 0) + 1, at: Date.now() }, WATCH_INVITE_KEY);
    setVisible(false);
  }

  function handleWatchNo() {
    saveInvite({ ...loadInvite(WATCH_INVITE_KEY), done: true }, WATCH_INVITE_KEY);
    setVisible(false);
  }

  async function handleWatchAllow() {
    if (busy) return;
    setBusy(true);
    try {
      const { status } = await setWatchSleep(true);
      saveInvite({ ...loadInvite(WATCH_INVITE_KEY), done: true }, WATCH_INVITE_KEY);
      if (status === "on") {
        setVisible(false);
        return;
      }
      setMessage("권한이 허용되지 않았어요. 설정에서 다시 켤 수 있어요.");
      setFinished(true);
    } catch (err) {
      console.error("[HealthInvite] 워치 수면 기록 켜기 실패:", err);
      setMessage("켜지 못했어요. 설정에서 다시 시도해 주세요.");
      setFinished(true);
    } finally {
      setBusy(false);
    }
  }

  function handleLater() {
    const inv = loadInvite();
    saveInvite({ ...inv, shown: (inv.shown ?? 0) + 1, at: Date.now() });
    setVisible(false);
  }

  async function handleAllow() {
    if (busy) return;
    setBusy(true);
    setMessage("");
    const done = [];
    const missed = [];
    try {
      if (ask.steps) {
        const { status } = await connectHealth();
        if (status === "connected" || status === "no-data") done.push("걸음수");
        else missed.push(isSleepManualStart() ? "걸음수(건강 앱 권한)" : "걸음수(신체 활동 권한)");
      }
      if (ask.sleep) {
        const { status } = await setAutoSleep(true);
        if (status === "on") done.push("수면");
        else missed.push("수면(마이크 권한)");
      }
      saveInvite({ ...loadInvite(), done: true });
      // 다 허용됐으면 안내 없이 바로 닫는다(2026-11-08 사용자 결정 — 멘트 최소화)
      if (!missed.length) {
        closeMain();
        return;
      }
      setFinished(true);
      setMessage("권한이 허용되지 않았어요. 설정에서 다시 켤 수 있어요.");
    } catch (err) {
      console.error("[HealthInvite] 켜기 실패:", err);
      setMessage("켜지 못했어요. 설정에서 다시 시도해 주세요.");
      setFinished(true);
    } finally {
      setBusy(false);
    }
  }

  // 바깥(어두운 배경)을 눌러 닫으면 '나중에'와 같게 친다. 결과 화면에선 그냥 닫기.
  function handleBackdrop() {
    if (busy) return;
    if (stage === "watch") {
      if (finished) setVisible(false);
      else handleWatchLater();
      return;
    }
    if (finished) closeMain();
    else handleLater();
  }

  const title =
    ask.steps && ask.sleep
      ? isSleepManualStart()
        ? "걸음수와 밤 수면을 기록할까요?"
        : "걸음수와 수면을 자동으로 기록할까요?"
      : ask.sleep
        ? isSleepManualStart()
          ? "밤에 수면을 기록할까요?"
          : "수면을 자동으로 기록할까요?"
        : "걸음수를 자동으로 기록할까요?";

  return (
    <div className="mot-overlay" onClick={handleBackdrop}>
      <div
        className="mot-sheet"
        role="dialog"
        aria-modal="true"
        aria-label="건강 데이터 자동 기록 안내"
        onClick={(e) => e.stopPropagation()}
      >
        {finished ? (
          <>
            <p className="health-invite-text">{message}</p>
            <div className="mot-actions">
              <button
                type="button"
                className="mot-submit"
                onClick={stage === "watch" ? () => setVisible(false) : closeMain}
              >
                확인
              </button>
            </div>
          </>
        ) : stage === "watch" ? (
          <>
            <p className="mot-title">
              {isSleepManualStart() ? "애플워치를 사용하고 있나요?" : "갤럭시 워치를 사용하고 있나요?"}
            </p>
            <p className="health-invite-text">
              워치 수면 기록과 걸음수를 함께 받아, 휴대폰 측정이 잘 되고 있는지 확인하는 데 써요.
            </p>
            <div className="mot-actions">
              <button type="button" className="mot-later" onClick={handleWatchNo} disabled={busy}>
                아니요
              </button>
              <button type="button" className="mot-submit" onClick={handleWatchAllow} disabled={busy}>
                {busy ? "켜는 중…" : "허용"}
              </button>
            </div>
          </>
        ) : (
          <>
            <p className="mot-title">{title}</p>
            <div className="mot-actions">
              <button type="button" className="mot-later" onClick={handleLater} disabled={busy}>
                나중에
              </button>
              <button type="button" className="mot-submit" onClick={handleAllow} disabled={busy}>
                {busy ? "켜는 중…" : "허용"}
              </button>
            </div>
          </>
        )}
      </div>
    </div>
  );
}
