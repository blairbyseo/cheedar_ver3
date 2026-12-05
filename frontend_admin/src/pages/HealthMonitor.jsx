import { useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";

import { api } from "../api/api";

// 건강 데이터 수집 모니터링 — [걸음수] / [수면] 탭으로 나눠 본다.
// - 날짜별: 그날 기록을 보낸 회원 수(출처별), 평균값
// - 회원별: 마지막으로 들어온 날 → 며칠째 끊겼는지 + 최근 값
// 수면 날짜는 '일어난 날' 기준(오늘 줄 = 어젯밤 잠).
// 수면 탭의 효율·단계·호흡·무호흡 지표는 앱 1.0.18+ 소리 측정(DeltaSleep 기반 추정값)에서만 나온다.

const SOURCE_LABELS = {
  phone_sensor: "폰 센서",
  phone_mic: "폰 마이크",
  health_connect: "Health Connect",
  healthkit: "HealthKit",
};
const SOURCE_COLORS = {
  phone_sensor: "#14b8a6",
  phone_mic: "#6366f1",
  health_connect: "#f59e0b",
  healthkit: "#ec4899",
};
const RANGES = [7, 14, 30];
const STALE_DAYS = 2; // 마지막 기록이 이틀 이상 전이면 '끊김'
const TABS = [
  { key: "steps", label: "걸음수" },
  { key: "sleep", label: "수면" },
];

function fmtDay(day) {
  const [y, m, d] = day.split("-").map(Number);
  const wd = "일월화수목금토"[new Date(Date.UTC(y, m - 1, d)).getUTCDay()];
  return `${m}/${d} (${wd})`;
}

function fmtMinutes(min) {
  if (min == null) return "—";
  return `${Math.floor(min / 60)}시간 ${min % 60}분`;
}

function fmtClock(value) {
  if (!value) return "—";
  return new Date(value).toLocaleTimeString("ko-KR", {
    hour: "2-digit",
    minute: "2-digit",
    timeZone: "Asia/Seoul",
  });
}

const dash = (v, suffix = "") => (v == null ? "—" : `${v.toLocaleString()}${suffix}`);

function daysBetween(from, to) {
  // "YYYY-MM-DD" 두 개의 차이(일) — UTC 로 계산해 시간대 밀림 없음
  const p = (s) => {
    const [y, m, d] = s.split("-").map(Number);
    return Date.UTC(y, m - 1, d);
  };
  return Math.round((p(to) - p(from)) / 86400000);
}

function SourceChips({ bySource }) {
  const entries = Object.entries(bySource || {}).sort((a, b) => b[1] - a[1]);
  if (!entries.length) return null;
  return (
    <span className="hm-chips">
      {entries.map(([src, n]) => (
        <span
          key={src}
          className="hm-chip"
          style={{ color: SOURCE_COLORS[src] || "var(--muted)", borderColor: SOURCE_COLORS[src] || "var(--border)" }}
        >
          {SOURCE_LABELS[src] || src} {n}
        </span>
      ))}
    </span>
  );
}

function Freshness({ lastDay, source, today }) {
  if (!lastDay) return <span className="hm-status none">기록 없음</span>;
  const gap = daysBetween(lastDay, today);
  const cls = gap <= 0 ? "ok" : gap < STALE_DAYS ? "warn" : "stale";
  const text = gap <= 0 ? "오늘" : gap === 1 ? "어제" : `${gap}일째 없음`;
  return (
    <span className="hm-fresh">
      <span className={`hm-status ${cls}`}>{text}</span>
      <span className="hm-sub">
        {fmtDay(lastDay)} · {SOURCE_LABELS[source] || source}
      </span>
    </span>
  );
}

function SummaryCard({ label, value, prev, suffix, danger }) {
  const diff = prev != null && value != null ? value - prev : null;
  return (
    <div className="stat-card">
      <div className="stat-body">
        <span className="stat-label">{label}</span>
        <span className="stat-value" style={danger && value > 0 ? { color: "var(--danger)" } : undefined}>
          {value == null ? "—" : value.toLocaleString()}
          {value != null && <span className="stat-suffix">{suffix}</span>}
        </span>
        {diff != null && (
          <span className="hm-sub">
            전날 대비 {diff > 0 ? `+${diff}` : diff}
          </span>
        )}
      </div>
    </div>
  );
}

export default function HealthMonitor() {
  const [tab, setTab] = useState("steps");
  const [days, setDays] = useState(14);
  const [data, setData] = useState(null);
  const [error, setError] = useState("");

  useEffect(() => {
    setError("");
    api.healthOverview({ days }).then(setData).catch((e) => setError(e.message));
  }, [days]);

  return (
    <div className="page">
      <header className="page-header page-header-row">
        <div>
          <h1>건강 데이터</h1>
          <p className="page-desc">걸음수·수면이 앱에서 잘 들어오고 있는지 확인합니다.</p>
        </div>
        <div className="health-ranges">
          {RANGES.map((n) => (
            <button
              key={n}
              className={`health-range${days === n ? " active" : ""}`}
              onClick={() => setDays(n)}
            >
              최근 {n}일
            </button>
          ))}
        </div>
      </header>

      <div className="tabs">
        {TABS.map((t) => (
          <button
            key={t.key}
            className={`tab${tab === t.key ? " active" : ""}`}
            onClick={() => setTab(t.key)}
          >
            {t.label}
          </button>
        ))}
      </div>

      {error && <p className="error-banner">{error}</p>}
      {!data && !error && <p className="muted">불러오는 중…</p>}

      {data && tab === "steps" && <StepsView data={data} />}
      {data && tab === "sleep" && <SleepView data={data} />}
    </div>
  );
}

/** 회원 목록에서 이 탭 기준(걸음 또는 수면)으로 기록이 있는 회원만, 끊김 여부 표시. */
function useUsers(data, dayKey) {
  return useMemo(() => {
    return data.users
      .filter((u) => u[dayKey])
      .map((u) => ({ ...u, stale: daysBetween(u[dayKey], data.today) >= STALE_DAYS }));
  }, [data, dayKey]);
}

function StaleToggle({ checked, onChange }) {
  return (
    <label className="hm-toggle">
      <input type="checkbox" checked={checked} onChange={(e) => onChange(e.target.checked)} />
      {STALE_DAYS}일 이상 끊긴 회원만
    </label>
  );
}

function MemberCell({ u }) {
  return (
    <td>
      <span className="cell-strong">{u.user_id}</span>
      {u.nickname && <span className="hm-sub"> {u.nickname}</span>}
    </td>
  );
}

// ───────── 걸음수 ─────────

function StepsView({ data }) {
  const navigate = useNavigate();
  const [staleOnly, setStaleOnly] = useState(false);
  const all = useUsers(data, "last_steps_day");
  const users = staleOnly ? all.filter((u) => u.stale) : all;
  const today = data.daily[0];
  const yday = data.daily[1];

  return (
    <>
      <div className="card-grid">
        <SummaryCard label="오늘 걸음수 업로드" value={today.steps_users} prev={yday?.steps_users} suffix="명" />
        <SummaryCard label="오늘 평균 걸음" value={today.avg_steps} prev={yday?.avg_steps} suffix="보" />
        <SummaryCard label="걸음 보낸 적 있는 회원" value={all.length} suffix="명" />
        <SummaryCard
          label={`${STALE_DAYS}일 이상 끊긴 회원`}
          value={all.filter((u) => u.stale).length}
          suffix="명"
          danger
        />
      </div>

      <h2 className="dashboard-section-title">날짜별 수신</h2>
      <div className="table-wrap">
        <table className="data-table health-table">
          <thead>
            <tr>
              <th>날짜</th>
              <th className="num">걸음 회원</th>
              <th>걸음 출처</th>
              <th className="num">평균 걸음</th>
            </tr>
          </thead>
          <tbody>
            {data.daily.map((d) => (
              <tr key={d.day}>
                <td>{fmtDay(d.day)}</td>
                <td className="num cell-strong">{d.steps_users || <span className="health-missing">0</span>}</td>
                <td><SourceChips bySource={d.steps_by_source} /></td>
                <td className="num">{dash(d.avg_steps)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="muted health-note">
        폰 센서는 11/8 앱 업데이트(1.0.12) 이후 생긴 출처예요. 업데이트 이후 날짜에서 이 출처 숫자가 늘어나면 새
        방식이 잘 동작하는 거예요.
      </p>

      <div className="hm-users-head">
        <h2 className="dashboard-section-title">회원별 마지막 수신</h2>
        <StaleToggle checked={staleOnly} onChange={setStaleOnly} />
      </div>
      <div className="table-wrap">
        <table className="data-table health-table">
          <thead>
            <tr>
              <th>회원</th>
              <th>마지막 걸음 기록</th>
              <th className="num">그날 걸음수</th>
              <th className="num">최근 7일 기록</th>
              <th>마지막 업로드</th>
            </tr>
          </thead>
          <tbody>
            {users.length === 0 && (
              <tr>
                <td colSpan={5} className="muted">해당하는 회원이 없어요.</td>
              </tr>
            )}
            {users.map((u) => (
              <tr key={u.id} className="row-clickable" onClick={() => navigate(`/users/${u.id}`)}>
                <MemberCell u={u} />
                <td><Freshness lastDay={u.last_steps_day} source={u.last_steps_source} today={data.today} /></td>
                <td className="num">{dash(u.last_steps, "보")}</td>
                <td className="num">{u.steps_days_7d}/7</td>
                <td className="hm-sub">
                  {u.last_synced_at ? new Date(u.last_synced_at).toLocaleString("ko-KR") : "—"}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="muted health-note">
        걸음 데이터를 한 번이라도 보낸 회원만 나와요. 가장 오래 끊긴 회원이 위에 있고, 줄을 누르면 회원 상세의 걸음·수면
        탭에서 날짜별로 볼 수 있어요.
      </p>

      <StepsCompare rows={data.steps_compare || []} onOpen={(id) => navigate(`/users/${id}`)} />
    </>
  );
}

const WATCH_STEPS_SOURCE_LABELS = { health_connect: "헬스 커넥트", healthkit: "건강 앱(iOS)" };

/** 같은 날의 휴대폰 센서 걸음수 ↔ 건강 앱(워치 포함) 걸음수 — 참고 기록 비교(2026-12-06). */
function StepsCompare({ rows, onOpen }) {
  const both = rows.filter((r) => r.phone_steps != null);
  const meanAbs = both.length
    ? Math.round(both.reduce((sum, r) => sum + Math.abs(r.phone_steps - r.watch_steps), 0) / both.length)
    : null;
  return (
    <>
      <h2 className="dashboard-section-title">폰 센서 ↔ 워치(건강 앱) 걸음수 (같은 날)</h2>
      {rows.length === 0 ? (
        <p className="muted health-note">
          이 기간에 받은 건강 앱 걸음수가 없어요. 회원이 앱에서 워치 기록 보내기를 허용하면 여기에 나와요.
        </p>
      ) : (
        <>
          <p className="muted health-note">
            건강 앱 걸음수가 있는 날 {rows.length}개 · 폰 센서와 둘 다 있는 날 {both.length}개
            {meanAbs != null && ` · 차이 평균 ${meanAbs.toLocaleString()}보`}
          </p>
          <div className="table-wrap">
            <table className="data-table health-table">
              <thead>
                <tr>
                  <th>회원</th>
                  <th>날짜</th>
                  <th>건강 앱</th>
                  <th className="num">폰 센서</th>
                  <th className="num">워치(건강 앱)</th>
                  <th className="num">차이</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={`${r.id}-${r.day}`} className="row-clickable" onClick={() => onOpen(r.id)}>
                    <MemberCell u={r} />
                    <td>{fmtDay(r.day)}</td>
                    <td className="health-source">{WATCH_STEPS_SOURCE_LABELS[r.watch_source] || r.watch_source}</td>
                    <td className="num">
                      {r.phone_steps == null ? <span className="health-missing">—</span> : r.phone_steps.toLocaleString()}
                    </td>
                    <td className="num hm-watch">{r.watch_steps.toLocaleString()}</td>
                    <td className="num">
                      {r.phone_steps == null ? (
                        <span className="health-missing">—</span>
                      ) : (
                        `${r.phone_steps - r.watch_steps > 0 ? "+" : ""}${(r.phone_steps - r.watch_steps).toLocaleString()}`
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p className="muted health-note">
            '폰 센서'는 회원에게 보이는 걸음수, '워치(건강 앱)'는 헬스 커넥트·건강 앱이 휴대폰과 워치 걸음을 중복 없이
            합친 하루 값이에요(참고 기록 — 회원 화면·리포트에는 쓰지 않아요). 차이 = 폰 − 워치. 워치를 차고 휴대폰을 두고
            다닌 날은 워치 쪽이 크게 나와요.
          </p>
        </>
      )}
    </>
  );
}

// ───────── 수면 ─────────

function SleepView({ data }) {
  const navigate = useNavigate();
  const [staleOnly, setStaleOnly] = useState(false);
  const all = useUsers(data, "last_sleep_day");
  const users = staleOnly ? all.filter((u) => u.stale) : all;
  const today = data.daily[0];
  const yday = data.daily[1];

  return (
    <>
      <div className="card-grid">
        <SummaryCard label="어젯밤 수면 기록" value={today.sleep_users} prev={yday?.sleep_users} suffix="명" />
        <SummaryCard
          label="어젯밤 평균 수면 효율"
          value={today.avg_sleep_efficiency}
          prev={yday?.avg_sleep_efficiency}
          suffix="%"
        />
        <SummaryCard label="수면 보낸 적 있는 회원" value={all.length} suffix="명" />
        <SummaryCard
          label={`${STALE_DAYS}일 이상 끊긴 회원`}
          value={all.filter((u) => u.stale).length}
          suffix="명"
          danger
        />
      </div>

      <h2 className="dashboard-section-title">날짜별 수신</h2>
      <div className="table-wrap table-scroll">
        <table className="data-table health-table sleep-table">
          <thead>
            <tr>
              <th>날짜</th>
              <th className="num">수면 회원</th>
              <th>수면 출처</th>
              <th className="num">평균 수면</th>
              <th className="num">이상 수면값</th>
              <th className="num" title="그날 워치(건강 앱) 수면 기록이 들어온 회원 수">워치 기록</th>
              <th className="num" title="아래 지표가 있는 기록 수(앱 1.0.18+ 소리 측정)">지표 있는 기록</th>
              <th className="num">평균 효율</th>
              <th className="num">깊은</th>
              <th className="num">얕은</th>
              <th className="num">렘(추정)</th>
              <th className="num">깬 시간</th>
              <th className="num">깬 횟수</th>
              <th className="num">호흡수</th>
              <th className="num">숨 감지</th>
              <th className="num">무호흡/저호흡</th>
            </tr>
          </thead>
          <tbody>
            {data.daily.map((d) => (
              <tr key={d.day}>
                <td>{fmtDay(d.day)}</td>
                <td className="num cell-strong">{d.sleep_users || <span className="health-missing">0</span>}</td>
                <td><SourceChips bySource={d.sleep_by_source} /></td>
                <td className="num">{fmtMinutes(d.avg_asleep_minutes)}</td>
                <td className={`num${d.odd_sleep_count ? " health-odd" : ""}`}>{d.odd_sleep_count || "—"}</td>
                <td className="num">{d.watch_users || "—"}</td>
                <td className="num">{d.sleep_detail_users || "—"}</td>
                <td className="num">{dash(d.avg_sleep_efficiency, "%")}</td>
                <td className="num">{d.avg_deep_minutes == null ? "—" : fmtMinutes(d.avg_deep_minutes)}</td>
                <td className="num">{d.avg_light_minutes == null ? "—" : fmtMinutes(d.avg_light_minutes)}</td>
                <td className="num">{d.avg_rem_minutes == null ? "—" : fmtMinutes(d.avg_rem_minutes)}</td>
                <td className="num">{dash(d.avg_awake_minutes, "분")}</td>
                <td className="num">{dash(d.avg_awakenings, "회")}</td>
                <td className="num">{dash(d.avg_breathing_rate, "회/분")}</td>
                <td className="num">{dash(d.avg_breathing_detected_pct, "%")}</td>
                <td className="num">
                  {d.sleep_detail_users ? `${d.apnea_total} / ${d.hypopnea_total}` : "—"}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="muted health-note">
        효율 = 잔 시간 ÷ (일어난 시각 − 잠든 시각). 효율·단계·호흡·무호흡 지표는 앱 1.0.18 이상의 소리 측정에서만 나오는
        추정값이에요(실제 사람으로 검증 전). <b>숨 감지</b>가 낮으면 호흡수·무호흡·렘은 믿기 어려워요. 이상 수면값은
        3시간 미만이거나 12시간을 넘는 기록 수예요.
      </p>

      <SleepCompare rows={data.sleep_compare || []} onOpen={(id) => navigate(`/users/${id}`)} />

      <div className="hm-users-head">
        <h2 className="dashboard-section-title">회원별 최근 밤</h2>
        <StaleToggle checked={staleOnly} onChange={setStaleOnly} />
      </div>
      <div className="table-wrap table-scroll">
        <table className="data-table health-table sleep-table">
          <thead>
            <tr>
              <th>회원</th>
              <th>마지막 수면 기록</th>
              <th className="num">잔 시간</th>
              <th className="num">잠든 ~ 일어난</th>
              <th className="num">효율</th>
              <th className="num">깊은</th>
              <th className="num">얕은</th>
              <th className="num">렘(추정)</th>
              <th className="num">깬 시간(횟수)</th>
              <th className="num">호흡수</th>
              <th className="num">숨 감지</th>
              <th className="num">무호흡/저호흡</th>
              <th className="num">최근 7일 기록</th>
            </tr>
          </thead>
          <tbody>
            {users.length === 0 && (
              <tr>
                <td colSpan={13} className="muted">해당하는 회원이 없어요.</td>
              </tr>
            )}
            {users.map((u) => (
              <tr key={u.id} className="row-clickable" onClick={() => navigate(`/users/${u.id}`)}>
                <MemberCell u={u} />
                <td><Freshness lastDay={u.last_sleep_day} source={u.last_sleep_source} today={data.today} /></td>
                <td className="num">{fmtMinutes(u.last_asleep_minutes)}</td>
                <td className="num">
                  {fmtClock(u.last_bed_start)} ~ {fmtClock(u.last_wake_end)}
                </td>
                <td className="num cell-strong">{dash(u.last_sleep_efficiency, "%")}</td>
                <td className="num">{u.last_deep_minutes == null ? "—" : fmtMinutes(u.last_deep_minutes)}</td>
                <td className="num">{u.last_light_minutes == null ? "—" : fmtMinutes(u.last_light_minutes)}</td>
                <td className="num">{u.last_rem_minutes == null ? "—" : fmtMinutes(u.last_rem_minutes)}</td>
                <td className="num">
                  {u.last_awake_minutes == null ? "—" : `${u.last_awake_minutes}분 (${u.last_awakenings ?? 0}회)`}
                </td>
                <td className="num">{dash(u.last_breathing_rate, "회/분")}</td>
                <td className="num">{dash(u.last_breathing_detected_pct, "%")}</td>
                <td className="num">
                  {u.last_apnea_count == null ? "—" : `${u.last_apnea_count} / ${u.last_hypopnea_count ?? 0}`}
                </td>
                <td className="num">{u.sleep_days_7d}/7</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="muted health-note">
        수면 데이터를 한 번이라도 보낸 회원만 나와요. 자동 기록을 켰는지는 폰에만 저장돼서 서버는 알 수 없어요. 가장 오래
        끊긴 회원이 위에 있고, 줄을 누르면 회원 상세의 걸음·수면 탭에서 밤마다 볼 수 있어요.
      </p>
    </>
  );
}

// ───────── 폰 마이크 ↔ 워치 (같은 밤) ─────────
// 워치 기록이 있는 밤만. 폰 마이크 측정이 잘 되고 있는지 워치와 견주어 보는 표.

const DEVICE_LABELS = { watch: "워치", phone: "휴대폰", ring: "반지", fitnessBand: "밴드" };

function minutesOfDay(value) {
  // 두 시각의 차이(분)만 필요하므로 절대 시각(ms)으로 비교한다
  return value ? Math.round(new Date(value).getTime() / 60000) : null;
}

function Diff({ phone, watch, warnOver }) {
  if (phone == null || watch == null) return <span className="health-missing">—</span>;
  const d = phone - watch;
  const text = `${d > 0 ? "+" : ""}${d}분`;
  return <span className={Math.abs(d) > warnOver ? "health-odd" : undefined}>{text}</span>;
}

function Pair({ phone, watch, fmt = fmtMinutes }) {
  return (
    <>
      <td className="num">{phone == null ? <span className="health-missing">—</span> : fmt(phone)}</td>
      <td className="num hm-watch">{watch == null ? <span className="health-missing">—</span> : fmt(watch)}</td>
    </>
  );
}

function SleepCompare({ rows, onOpen }) {
  const both = rows.filter((r) => r.phone_asleep_minutes != null);
  const meanAbs = both.length
    ? Math.round(
        both.reduce((sum, r) => sum + Math.abs(r.phone_asleep_minutes - r.watch_asleep_minutes), 0) / both.length,
      )
    : null;
  return (
    <>
      <h2 className="dashboard-section-title">폰 마이크 ↔ 워치 (같은 밤)</h2>
      {rows.length === 0 ? (
        <p className="muted health-note">
          이 기간에 받은 워치 수면 기록이 없어요. 회원이 앱에서 워치 수면 기록 보내기를 허용하면 여기에 나와요.
        </p>
      ) : (
        <>
          <p className="muted health-note">
            워치 기록이 있는 밤 {rows.length}개 · 폰 마이크와 둘 다 있는 밤 {both.length}개
            {meanAbs != null && ` · 잔 시간 차이 평균 ${meanAbs}분`}
          </p>
          <div className="table-wrap table-scroll">
            <table className="data-table health-table sleep-table">
              <thead>
                <tr>
                  <th rowSpan={2}>회원</th>
                  <th rowSpan={2}>날짜</th>
                  <th rowSpan={2}>기기</th>
                  <th colSpan={3} className="hm-group">잔 시간</th>
                  <th colSpan={3} className="hm-group">잠든 시각</th>
                  <th colSpan={3} className="hm-group">일어난 시각</th>
                  <th colSpan={2} className="hm-group">깊은</th>
                  <th colSpan={2} className="hm-group">얕은</th>
                  <th colSpan={2} className="hm-group">렘</th>
                  <th colSpan={2} className="hm-group">깬 시간</th>
                </tr>
                <tr>
                  {["잔", "잠든", "일어난"].map((k) => (
                    <FragmentHead key={k} withDiff />
                  ))}
                  {["깊은", "얕은", "렘", "깬"].map((k) => (
                    <FragmentHead key={k} />
                  ))}
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={`${r.id}-${r.day}`} className="row-clickable" onClick={() => onOpen(r.id)}>
                    <MemberCell u={r} />
                    <td>{fmtDay(r.day)}</td>
                    <td className="health-source">{DEVICE_LABELS[r.device_type] || r.device_type || ""}</td>
                    <Pair phone={r.phone_asleep_minutes} watch={r.watch_asleep_minutes} />
                    <td className="num">
                      <Diff phone={r.phone_asleep_minutes} watch={r.watch_asleep_minutes} warnOver={60} />
                    </td>
                    <Pair phone={r.phone_bed_start} watch={r.watch_start_at} fmt={fmtClock} />
                    <td className="num">
                      <Diff phone={minutesOfDay(r.phone_bed_start)} watch={minutesOfDay(r.watch_start_at)} warnOver={30} />
                    </td>
                    <Pair phone={r.phone_wake_end} watch={r.watch_end_at} fmt={fmtClock} />
                    <td className="num">
                      <Diff phone={minutesOfDay(r.phone_wake_end)} watch={minutesOfDay(r.watch_end_at)} warnOver={30} />
                    </td>
                    <Pair phone={r.phone_deep_minutes} watch={r.watch_has_stages ? r.watch_deep_minutes : null} />
                    <Pair phone={r.phone_light_minutes} watch={r.watch_has_stages ? r.watch_light_minutes : null} />
                    <Pair phone={r.phone_rem_minutes} watch={r.watch_has_stages ? r.watch_rem_minutes : null} />
                    <Pair
                      phone={r.phone_awake_minutes}
                      watch={r.watch_has_stages ? r.watch_awake_minutes : null}
                      fmt={(m) => `${m}분`}
                    />
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p className="muted health-note">
            '폰'은 폰 마이크 측정, '워치'는 워치(건강 앱) 기록이에요. 차이 = 폰 − 워치. 잔 시간이 1시간, 잠든·일어난 시각이
            30분 넘게 다르면 빨갛게 표시해요. 워치 값도 추정값이라 정답은 아니고, 폰 측정이 크게 어긋나는 밤을 찾는
            용도예요. 그날 워치 기록이 여럿이면(낮잠 등) 가장 오래 잔 것 하나만 나와요. 단계 흐름은 회원 상세에서 볼 수 있어요.
          </p>
        </>
      )}
    </>
  );
}

function FragmentHead({ withDiff }) {
  return (
    <>
      <th className="num">폰</th>
      <th className="num hm-watch">워치</th>
      {withDiff && <th className="num">차이</th>}
    </>
  );
}
