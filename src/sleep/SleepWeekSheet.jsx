/* 주간 리포트 '이번 주 수면' 시트.
 *
 * 수면은 하루가 지나면 홈에서 안 보여서, 주간 리포트의 수면 카드(또는 최근 8주 비교의
 * 수면 막대)를 누르면 아래에서 올라와 월~일 요일별 수면 시간을 막대로 보여 준다.
 *  - GET /api/health/sleep/week?start=YYYY-MM-DD → 7칸 + 그 주 밤 평균(카드와 같은 계산)
 *  - 날짜는 '일어난 날' 기준. 너무 짧게 잡힌 밤(counted=false)은 흐리게 + 평균에서 제외.
 *  - 막대를 누르면 그날 잠든·일어난 시각을 보여 준다.
 *  - 다른 건강 수치 화면처럼 숫자만 보여 주고 목표·평가 문구는 두지 않는다.
 *  - 고칠 수 있는 밤(editable)엔 [수정] — 시트 위에 시트를 겹치지 않고 이 시트 안에서
 *    내용만 시각 고치기(SleepTimeEditor)로 바꾼다. 저장·취소하면 다시 막대 화면(2026-12-17).
 */
import { useCallback, useEffect, useRef, useState } from "react";
import { Capacitor } from "@capacitor/core";
import { App as CapApp } from "@capacitor/app";
import SleepTimeEditor from "./SleepTimeEditor";
import "./SleepWeekSheet.css";

const WEEKDAYS = ["월", "화", "수", "목", "금", "토", "일"];
// 막대 최대 높이 기준(분) — 9시간. 더 길게 잔 날이 있으면 그 값에 맞춘다.
const SCALE_MIN = 540;
// 서버가 거슬러 볼 수 있게 허용하는 주 수(routers/health.py _SLEEP_WEEK_BACK)
const WEEKS_BACK = 8;

function toLocalDateStr(d) {
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
}

// "YYYY-MM-DD" → 로컬 자정 Date (new Date("YYYY-MM-DD") 는 UTC 라 하루 밀릴 수 있음)
function parseDay(s) {
  const [y, m, d] = s.split("-").map(Number);
  return new Date(y, m - 1, d);
}

function mondayOf(date) {
  const d = new Date(date);
  d.setHours(0, 0, 0, 0);
  d.setDate(d.getDate() - ((d.getDay() + 6) % 7));
  return d;
}

function addDays(s, n) {
  const d = parseDay(s);
  d.setDate(d.getDate() + n);
  return toLocalDateStr(d);
}

// 12.13(토)
function dayLabel(s, i) {
  const d = parseDay(s);
  return `${d.getMonth() + 1}.${d.getDate()}(${WEEKDAYS[i]})`;
}

// 410 → "6시간 50분", 420 → "7시간", 45 → "45분"
function formatSleepMinutes(minutes) {
  const h = Math.floor(minutes / 60);
  const m = minutes % 60;
  if (h && m) return `${h}시간 ${m}분`;
  if (h) return `${h}시간`;
  return `${m}분`;
}

// ISO 시각 → 로컬 "23:40"
function hhmm(iso) {
  const d = new Date(iso);
  return `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
}

// 기본으로 고를 날 — 가장 최근에 기록이 있는 날(없으면 마지막 칸)
function defaultPick(days) {
  for (let i = days.length - 1; i >= 0; i -= 1) {
    if (days[i].asleep_minutes != null) return i;
  }
  return days.length - 1;
}

function SleepWeekSheet({ weekStart, onClose }) {
  const thisMonday = toLocalDateStr(mondayOf(new Date()));
  const oldestMonday = addDays(thisMonday, -7 * (WEEKS_BACK - 1));
  const [start, setStart] = useState(weekStart || thisMonday);
  const [data, setData] = useState(null);
  const [state, setState] = useState("loading"); // loading | ok | error
  const [pick, setPick] = useState(null);
  const [editing, setEditing] = useState(false);
  const [reload, setReload] = useState(0);

  // 고치는 중이면 Esc·뒤로가기는 막대 화면으로, 아니면 시트를 닫는다
  const editingRef = useRef(false);
  useEffect(() => {
    editingRef.current = editing;
  }, [editing]);
  const closeOrBack = useCallback(() => {
    if (editingRef.current) setEditing(false);
    else onClose();
  }, [onClose]);

  useEffect(() => {
    let cancelled = false;
    fetch(`/api/health/sleep/week?start=${start}`, { credentials: "include", cache: "no-store" })
      .then((res) => {
        if (!res.ok) throw new Error(`sleep/week ${res.status}`);
        return res.json();
      })
      .then((body) => {
        if (cancelled) return;
        setData(body);
        // 고친 뒤 다시 읽을 때는 보던 날을 그대로 둔다
        setPick((prev) => (reload > 0 && prev != null ? prev : defaultPick(body.days)));
        setState("ok");
      })
      .catch((err) => {
        console.error("[SleepWeekSheet] load failed:", err);
        if (!cancelled) setState("error");
      });
    return () => { cancelled = true; };
  }, [start, reload]);

  // 뒤에 깔린 화면이 같이 스크롤되지 않게, Esc 로도 닫히게
  useEffect(() => {
    const onKey = (e) => { if (e.key === "Escape") closeOrBack(); };
    window.addEventListener("keydown", onKey);
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      window.removeEventListener("keydown", onKey);
      document.body.style.overflow = prevOverflow;
    };
  }, [closeOrBack]);

  // 주를 바꾸면 새 데이터가 올 때까지 막대를 흐리게 둔다(이전 주 막대는 남겨 깜빡임 방지)
  const goWeek = (delta) => {
    setState("loading");
    setStart(addDays(start, delta));
  };

  // 안드로이드 뒤로가기 버튼으로 시트를 닫는다(시트가 열려 있는 동안만 리스너를 둔다)
  useEffect(() => {
    if (!Capacitor.isNativePlatform()) return undefined;
    let handle = null;
    let disposed = false;
    CapApp.addListener("backButton", () => closeOrBack()).then((h) => {
      if (disposed) h.remove();
      else handle = h;
    });
    return () => {
      disposed = true;
      handle?.remove();
    };
  }, [closeOrBack]);

  const isThisWeek = start >= thisMonday;
  const weeksAgo = Math.round((parseDay(thisMonday) - parseDay(start)) / (7 * 24 * 3600 * 1000));
  const weekName = weeksAgo <= 0 ? "이번 주" : weeksAgo === 1 ? "지난주" : `${weeksAgo}주 전`;
  const title = `${weekName} 수면`;
  const canPrev = start > oldestMonday;
  const canNext = !isThisWeek;

  const days = data?.days ?? [];
  const max = Math.max(SCALE_MIN, ...days.map((d) => d.asleep_minutes ?? 0));
  const pct = (v) => Math.max(3, Math.round((v / max) * 100));
  const avg = data?.avg_minutes ?? null;
  const picked = pick != null ? days[pick] : null;

  return (
    <div className="sws-overlay" onClick={onClose} role="presentation">
      <div
        className="sws-sheet"
        role="dialog"
        aria-modal="true"
        aria-label="요일별 수면 시간"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="sws-grip" aria-hidden="true" />
        <div className="sws-head">
          <button
            type="button"
            className="sws-nav"
            aria-label="지난주 보기"
            disabled={!canPrev || editing}
            onClick={() => goWeek(-7)}
          >
            ‹
          </button>
          <div className="sws-title-wrap">
            <h2 className="sws-title">{title}</h2>
            {data && (
              <p className="sws-range">
                {dayLabel(data.start, 0)} ~ {dayLabel(data.end, 6)}
              </p>
            )}
          </div>
          <button
            type="button"
            className="sws-nav"
            aria-label="다음 주 보기"
            disabled={!canNext || editing}
            onClick={() => goWeek(7)}
          >
            ›
          </button>
        </div>

        {state === "error" && <p className="sws-state">수면 기록을 불러오지 못했어요. 잠시 후 다시 열어 주세요.</p>}
        {state === "loading" && !data && <p className="sws-state">불러오는 중…</p>}

        {editing && picked && (
          <SleepTimeEditor
            night={picked}
            onCancel={() => setEditing(false)}
            onSaved={(night) => {
              // 고친 날을 바로 바꿔 보여 주고, 평균은 서버에서 다시 받는다
              setData((prev) => prev && { ...prev, days: prev.days.map((d) => (d.day === night.day ? night : d)) });
              setEditing(false);
              setReload((n) => n + 1);
            }}
          />
        )}

        {data && state !== "error" && !editing && (
          <>
            <p className="sws-legend">
              {avg != null ? (
                <>
                  <i className="sws-legend-line" aria-hidden="true" />
                  {weekName} 평균 {formatSleepMinutes(avg)}
                </>
              ) : (
                `${weekName}에는 수면 기록이 없어요`
              )}
            </p>

            <div className={`sws-chart${state === "loading" ? " is-loading" : ""}`}>
              {avg != null && (
                <div
                  className="sws-avg"
                  // 요일 글자 줄(--sws-label) 위의 막대 영역 안에서 평균 높이에 맞춘다
                  style={{ bottom: `calc(var(--sws-label) + (100% - var(--sws-label)) * ${pct(avg) / 100})` }}
                  aria-hidden="true"
                />
              )}
              {days.map((d, i) => {
                const v = d.asleep_minutes;
                const cls = v == null ? " is-empty" : d.counted ? "" : " is-short";
                return (
                  <button
                    type="button"
                    key={d.day}
                    className={`sws-col${pick === i ? " is-picked" : ""}`}
                    onClick={() => setPick(i)}
                    aria-label={`${dayLabel(d.day, i)} ${v == null ? "기록 없음" : formatSleepMinutes(v)}`}
                  >
                    <span className="sws-bar-area">
                      <span className={`sws-bar${cls}`} style={{ height: v == null ? "3%" : `${pct(v)}%` }} />
                    </span>
                    <span className="sws-day">{WEEKDAYS[i]}</span>
                  </button>
                );
              })}
            </div>

            {picked && (
              <div className="sws-detail">
                {picked.asleep_minutes == null ? (
                  <>
                    <p className="sws-detail-date">{dayLabel(picked.day, pick)}</p>
                    <p className="sws-detail-main">이날은 수면 기록이 없어요</p>
                  </>
                ) : (
                  <>
                    <div className="sws-detail-row">
                      <p className="sws-detail-date">
                        {dayLabel(picked.day, pick)} 아침에 일어남
                        {picked.edited ? " · 고침" : !picked.counted && " · 부정확할 수 있음"}
                      </p>
                      {picked.editable && picked.bed_start && picked.wake_end && (
                        <button type="button" className="sws-edit" onClick={() => setEditing(true)}>
                          수정
                        </button>
                      )}
                    </div>
                    <p className="sws-detail-main">
                      {formatSleepMinutes(picked.asleep_minutes)}
                      {picked.bed_start && picked.wake_end && (
                        <span className="sws-detail-time">
                          {" "}· {hhmm(picked.bed_start)} 잠듦 → {hhmm(picked.wake_end)} 일어남
                        </span>
                      )}
                    </p>
                  </>
                )}
              </div>
            )}

            <p className="sws-foot">일어난 날 기준이에요 · 흐린 막대는 짧게 잡혀 부정확할 수 있어요</p>
          </>
        )}

      </div>
    </div>
  );
}

export default SleepWeekSheet;
