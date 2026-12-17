/* 잠든·일어난 시각 고치기 — 휠 두 개 + 저장(2026-12-17).
 *
 * 홈 수면 카드에서는 바텀시트(SleepEditSheet) 안에, 주간 수면 시트에서는 그 시트 안에서
 * 내용만 바꿔 보여 준다(시트 위에 시트를 겹치지 않으려고).
 *  - 휠은 5분 간격. 지금 저장된 시각이 5분 단위가 아니면 그 시각도 한 칸으로 넣어 그대로 둘 수 있게 한다.
 *  - 잠든 시각: 전날 18:00 ~ 그날 12:00, 일어난 시각: 그날 00:00 ~ 15:00(오늘이면 지금까지).
 *  - 앱이 잰 시각을 아래에 작게 남겨 비교할 수 있게 하고, 고친 밤은 되돌리기를 보여 준다.
 */
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { previewAsleepMinutes, resetSleepTimes, saveSleepTimes } from "./sleepEdit";
import "./SleepTimeEditor.css";

const STEP_MS = 5 * 60 * 1000;
const ITEM_H = 40; // .ste-wheel-item 높이와 같아야 한다

function parseDay(s) {
  const [y, m, d] = s.split("-").map(Number);
  return new Date(y, m - 1, d);
}

function hhmm(ms) {
  const d = new Date(ms);
  return `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
}

function formatMinutes(min) {
  const h = Math.floor(min / 60);
  const m = min % 60;
  if (h && m) return `${h}시간 ${m}분`;
  if (h) return `${h}시간`;
  return `${m}분`;
}

/** from~to(ms) 5분 간격 + 지금 값(5분 단위가 아니어도) — 정렬된 ms 배열 */
function buildOptions(from, to, current) {
  const out = [];
  for (let t = from; t <= to; t += STEP_MS) out.push(t);
  if (current != null && current >= from && current <= to && !out.includes(current)) {
    out.push(current);
    out.sort((a, b) => a - b);
  }
  return out;
}

function nearestIndex(options, value) {
  let best = 0;
  for (let i = 1; i < options.length; i += 1) {
    if (Math.abs(options[i] - value) < Math.abs(options[best] - value)) best = i;
  }
  return best;
}

function TimeWheel({ label, options, value, onChange }) {
  const ref = useRef(null);
  const timer = useRef(null);
  const index = nearestIndex(options, value);

  // 처음 그릴 때(와 바깥에서 값이 바뀔 때) 그 칸이 가운데 오게
  useLayoutEffect(() => {
    const el = ref.current;
    if (el && Math.round(el.scrollTop / ITEM_H) !== index) el.scrollTop = index * ITEM_H;
  }, [index]);

  useEffect(() => () => clearTimeout(timer.current), []);

  const settle = () => {
    clearTimeout(timer.current);
    timer.current = setTimeout(() => {
      const el = ref.current;
      if (!el) return;
      const i = Math.min(options.length - 1, Math.max(0, Math.round(el.scrollTop / ITEM_H)));
      if (options[i] !== value) onChange(options[i]);
    }, 120);
  };

  const go = (i) => {
    const next = Math.min(options.length - 1, Math.max(0, i));
    ref.current?.scrollTo({ top: next * ITEM_H, behavior: "smooth" });
    onChange(options[next]);
  };

  return (
    <div className="ste-wheel-wrap">
      <span className="ste-wheel-label">{label}</span>
      <div
        ref={ref}
        className="ste-wheel"
        role="listbox"
        aria-label={label}
        tabIndex={0}
        onScroll={settle}
        onKeyDown={(e) => {
          if (e.key === "ArrowDown") { e.preventDefault(); go(index + 1); }
          if (e.key === "ArrowUp") { e.preventDefault(); go(index - 1); }
        }}
      >
        {options.map((t, i) => (
          <div
            key={t}
            role="option"
            aria-selected={i === index}
            className={`ste-wheel-item${i === index ? " is-on" : ""}`}
            onClick={() => go(i)}
          >
            {hhmm(t)}
          </div>
        ))}
      </div>
    </div>
  );
}

export default function SleepTimeEditor({ night, onSaved, onCancel }) {
  const dayStart = parseDay(night.day).getTime();
  const origBed = new Date(night.bed_start).getTime();
  const origWake = new Date(night.wake_end).getTime();

  const bedOptions = useMemo(
    () => buildOptions(dayStart - 6 * 3600e3, dayStart + 12 * 3600e3, origBed),
    [dayStart, origBed],
  );
  // 오늘 아침이면 아직 오지 않은 시각은 고를 수 없게 — 시트를 연 순간의 시각으로 고정
  const [openedAt] = useState(() => Math.floor(Date.now() / STEP_MS) * STEP_MS);
  const wakeOptions = useMemo(() => {
    const end = Math.min(dayStart + 15 * 3600e3, openedAt);
    return buildOptions(dayStart, Math.max(end, origWake), origWake);
  }, [dayStart, origWake, openedAt]);

  const [bed, setBed] = useState(origBed);
  const [wake, setWake] = useState(origWake);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const minutes = (wake - bed) / 60000;
  const invalid =
    minutes < 30 ? "일어난 시각은 잠든 시각보다 30분 이상 뒤여야 해요" :
    minutes > 16 * 60 ? "잔 시간이 16시간을 넘을 수는 없어요" : "";
  const changed = bed !== origBed || wake !== origWake;
  const preview = invalid ? null : previewAsleepMinutes(night, bed, wake);

  const appBed = night.edited ? night.app_bed_start : night.bed_start;
  const appWake = night.edited ? night.app_wake_end : night.wake_end;
  const d = parseDay(night.day);

  async function run(task) {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      onSaved(await task());
    } catch (err) {
      setError(err.message || "저장하지 못했어요. 잠시 후 다시 해 주세요.");
      setBusy(false);
    }
  }

  return (
    <div className="ste">
      <p className="ste-title">{d.getMonth() + 1}월 {d.getDate()}일 아침에 일어남</p>
      <div className="ste-wheels">
        <TimeWheel label="잠든 시각" options={bedOptions} value={bed} onChange={(v) => { setBed(v); setError(""); }} />
        <TimeWheel label="일어난 시각" options={wakeOptions} value={wake} onChange={(v) => { setWake(v); setError(""); }} />
      </div>
      <p className={`ste-sum${invalid ? " is-error" : ""}`} aria-live="polite">
        {invalid || `잔 시간 약 ${formatMinutes(preview)}`}
      </p>
      {appBed && appWake && (
        <p className="ste-app">앱이 잰 시각 {hhmm(new Date(appBed).getTime())} ~ {hhmm(new Date(appWake).getTime())}</p>
      )}
      {error && <p className="ste-error" role="alert">{error}</p>}
      <div className="ste-buttons">
        <button type="button" className="ste-btn" onClick={onCancel} disabled={busy}>취소</button>
        <button
          type="button"
          className="ste-btn ste-btn-save"
          disabled={busy || !!invalid || !changed}
          onClick={() => run(() => saveSleepTimes(night.day, new Date(bed), new Date(wake)))}
        >
          {busy ? "저장하는 중…" : "저장"}
        </button>
      </div>
      {night.edited && (
        <button type="button" className="ste-reset" disabled={busy} onClick={() => run(() => resetSleepTimes(night.day))}>
          앱이 잰 시각으로 되돌리기
        </button>
      )}
    </div>
  );
}
