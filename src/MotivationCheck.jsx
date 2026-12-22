/* MotivationCheck.jsx: 홈 진입 시 주 1회 뜨는 "동기 점검" 창.
 *
 * 설문 B-2 의 중요도·자신감(0~10)을 다시 묻고 지난 점수(첫 점검이면 설문 답)와 비교해 보여준다.
 * 몸무게는 선택 입력 — 서버가 show_weight=false(섭식 고위험군)를 주면 칸 자체를 숨긴다.
 * 띄울지 여부(due)는 서버(GET /api/motivation/status)가 정한다. "나중에"는 하루 동안만 미룬다.
 */
import { useEffect, useRef, useState } from "react";
import { App as CapApp } from "@capacitor/app";
import { isNativeApp } from "./health/healthData";
import "./MotivationCheck.css";

import { isSnoozed, snooze } from "./motivationSnooze";

const QUESTIONS = [
  {
    key: "importance",
    label: "중요도",
    text: "식습관·생활을 바꾸는 게 지금 나에게 얼마나 중요한가요?",
    low: "전혀",
    high: "매우",
  },
  {
    key: "confidence",
    label: "자신감",
    text: "바꿀 수 있다는 자신감은 얼마나 있나요?",
    low: "전혀",
    high: "매우",
  },
];


// 수면 분 → '6시간 30분' (서버 sleep_context.fmt_minutes 와 같은 표기)
function formatSleep(minutes) {
  const h = Math.floor(minutes / 60);
  const m = minutes % 60;
  if (h && m) return `${h}시간 ${m}분`;
  if (h) return `${h}시간`;
  return `${m}분`;
}

// 지난 점수 대비 변화 문구 (존댓말·비판단)
function trendText(prev, now) {
  if (prev == null) return "처음 기록했어요";
  if (now > prev) return "지난번보다 올라왔어요";
  if (now < prev) return "지난번보다 내려왔어요. 천천히 가요";
  return "지난번과 같아요";
}

// 첫 기록 대비 체중 변화 — 늘고 준 것을 칭찬하거나 걱정하지 않고 사실만 적는다
function weightText(values) {
  if (values.length < 2) return "처음 기록했어요";
  const diff = Math.round((values[values.length - 1] - values[0]) * 10) / 10;
  if (diff === 0) return "처음과 같아요";
  return `처음보다 ${Math.abs(diff)}kg ${diff > 0 ? "늘었어요" : "줄었어요"}`;
}

// 결과 한 칸 — 첫 기록부터 이번까지 '8 → 7 → 7' 로 모두 이어서 보여준다
function ResultRow({ label, values, unit = "", note }) {
  return (
    <li>
      <div className="mot-result-head">
        <span className="mot-result-label">{label}</span>
        <span className="mot-result-trend">{note}</span>
      </div>
      <p className="mot-result-flow">
        {values.map((v, i) => {
          const isLast = i === values.length - 1;
          return (
            <span className="mot-result-step" key={i}>
              {isLast ? <strong>{v}{unit}</strong> : v}
              {!isLast && <span className="mot-result-arrow" aria-label="다음">→</span>}
            </span>
          );
        })}
      </p>
    </li>
  );
}

function MotivationCheck() {
  const [phase, setPhase] = useState("hidden"); // hidden | asking | done
  const [status, setStatus] = useState(null);
  const [scores, setScores] = useState({ importance: null, confidence: null });
  const [weight, setWeight] = useState("");
  const [result, setResult] = useState(null);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [error, setError] = useState("");

  // 앱을 켤 때 + 백그라운드에 있던 앱으로 돌아올 때마다 확인한다(2026-12-22).
  // 폰은 앱을 닫아도 대개 살아 있어서, 켤 때만 보면 7일이 지나도 몇 주씩 안 뜰 수 있다.
  const phaseRef = useRef(phase);
  useEffect(() => { phaseRef.current = phase; }, [phase]);

  useEffect(() => {
    let cancelled = false;
    const check = () => {
      if (isSnoozed() || phaseRef.current !== "hidden") return;
      // 다른 시트(건강 연결 안내 등)가 이미 떠 있으면 이번엔 넘어간다
      if (document.querySelector(".mot-overlay")) return;
      fetch("/api/motivation/status", { credentials: "include" })
        .then((res) => (res.ok ? res.json() : null))
        .then((data) => {
          if (cancelled || !data?.due || phaseRef.current !== "hidden") return;
          setStatus(data);
          // 앱이 몇 주씩 살아 있을 수 있다 — 지난번에 고른 점수·몸무게가 남지 않게 비우고 연다
          setScores({ importance: null, confidence: null });
          setWeight("");
          setResult(null);
          setError("");
          setPhase("asking");
        })
        .catch(() => {}); // 못 불러오면 조용히 넘어간다(다음 진입 때 다시)
    };
    check();

    const sub = isNativeApp()
      ? CapApp.addListener("appStateChange", ({ isActive }) => { if (isActive) check(); })
      : null;
    const onVisible = () => { if (document.visibilityState === "visible") check(); };
    if (!sub) document.addEventListener("visibilitychange", onVisible);
    return () => {
      cancelled = true;
      sub?.then((h) => h.remove()).catch(() => {});
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, []);

  if (phase === "hidden" || !status) return null;

  const prev = status.previous;
  const prevWord = prev?.source === "survey" ? "설문 때" : "지난번";
  const canSubmit = scores.importance != null && scores.confidence != null && !isSubmitting;

  function close() {
    setPhase("hidden");
  }

  function later() {
    snooze();
    close();
  }

  async function submit() {
    if (!canSubmit) return;
    const w = weight.trim() === "" ? null : Number(weight);
    if (w != null && !(w >= 20 && w <= 300)) {
      setError("몸무게는 20~300kg 사이로 입력해 주세요.");
      return;
    }
    setIsSubmitting(true);
    setError("");
    try {
      const res = await fetch("/api/motivation/checkin", {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ...scores, weight_kg: status.show_weight ? w : null }),
      });
      if (!res.ok) throw new Error(`checkin ${res.status}`);
      setResult(await res.json());
      setPhase("done");
    } catch (err) {
      console.error("[MotivationCheck] save failed:", err);
      setError("기록에 실패했어요. 잠시 후 다시 시도해 주세요.");
    } finally {
      setIsSubmitting(false);
    }
  }

  return (
    <div className="mot-overlay" onClick={phase === "done" ? close : undefined}>
      <div className="mot-sheet" role="dialog" aria-modal="true" onClick={(e) => e.stopPropagation()}>
        {phase === "asking" && (
          <>
            <p className="mot-title">이번 주 동기 점검</p>
            <p className="mot-sub">지난 일주일을 떠올리며 편하게 답해 주세요</p>
            {/* 스마트폰 걸음수(연동한 사용자만, 고위험군 제외). 평가 없이 사실만 — 점수와 무관 */}
            {status.recent_avg_steps != null && (
              <p className="mot-steps">
                지난 7일 하루 평균 약{" "}
                {Number(status.recent_avg_steps).toLocaleString()}걸음을 걸었어요
              </p>
            )}
            {status.recent_avg_sleep_minutes != null && (
              <p className="mot-steps">
                지난 7일 밤 평균 약{" "}
                {formatSleep(status.recent_avg_sleep_minutes)} 주무셨어요
              </p>
            )}

            {QUESTIONS.map((q) => {
              const value = scores[q.key];
              const before = prev?.[q.key];
              return (
                <div className="mot-question" key={q.key}>
                  <p className="mot-q-text">{q.text}</p>
                  <div className="mot-scale">
                    {Array.from({ length: 11 }, (_, n) => (
                      <button
                        type="button"
                        key={n}
                        className={`mot-dot${value === n ? " is-selected" : ""}`}
                        onClick={() => setScores((s) => ({ ...s, [q.key]: n }))}
                        aria-label={`${q.label} ${n}점`}
                        aria-pressed={value === n}
                      >
                        {n}
                      </button>
                    ))}
                  </div>
                  <div className="mot-scale-ends">
                    <span>{q.low}</span>
                    {before != null && (
                      <span className="mot-prev">{prevWord} {before}점</span>
                    )}
                    <span>{q.high}</span>
                  </div>
                </div>
              );
            })}

            {status.show_weight && (
              <label className="mot-weight">
                <span className="mot-q-text">몸무게 <em>(선택)</em></span>
                <div className="mot-weight-input">
                  <input
                    type="number"
                    inputMode="decimal"
                    step="0.1"
                    value={weight}
                    onChange={(e) => setWeight(e.target.value)}
                    placeholder={status.last_weight_kg ? String(status.last_weight_kg) : "예: 55.0"}
                  />
                  <span>kg</span>
                </div>
                <span className="mot-weight-hint">운동 칼로리 계산에 쓰여요. 비워 둬도 괜찮아요</span>
              </label>
            )}

            {error && <p className="mot-error">{error}</p>}

            <div className="mot-actions">
              <button type="button" className="mot-later" onClick={later} disabled={isSubmitting}>
                나중에
              </button>
              <button type="button" className="mot-submit" onClick={submit} disabled={!canSubmit}>
                {isSubmitting ? "기록 중..." : "기록하기"}
              </button>
            </div>
          </>
        )}

        {phase === "done" && result && (
          <>
            <p className="mot-title">기록했어요</p>
            <ul className="mot-result">
              {QUESTIONS.map((q) => {
                const before = result.previous?.[q.key];
                const now = result[q.key];
                return (
                  <ResultRow
                    key={q.key}
                    label={q.label}
                    // 서버가 아직 이력을 안 주면(구버전) 지난번 → 이번만
                    values={result.history?.[q.key] ?? [before, now].filter((v) => v != null)}
                    note={trendText(before, now)}
                  />
                );
              })}
              {/* 이번에 몸무게를 적은 사람에게만 — 서버가 목록을 비워 주면 숨긴다 */}
              {result.history?.weight_kg?.length > 0 && (
                <ResultRow
                  label="몸무게"
                  values={result.history.weight_kg}
                  unit="kg"
                  note={weightText(result.history.weight_kg)}
                />
              )}
            </ul>
            <p className="mot-sub">체다가 대화할 때 참고할게요. 다음 주에 또 같이 봐요!</p>
            <div className="mot-actions">
              <button type="button" className="mot-submit" onClick={close}>
                닫기
              </button>
            </div>
          </>
        )}
      </div>
    </div>
  );
}

export default MotivationCheck;
