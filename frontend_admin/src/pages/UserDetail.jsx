import { AlertTriangle, ArrowLeft, Download, UserX } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";

import { api } from "../api/api";
import { useAuth } from "../auth/AuthContext";
import PlatformBadge from "../components/PlatformBadge";
import SiteChip from "../sites/SiteChip";
import { categoryLabel, riskMeta, STATUS_LABELS } from "../safety";

const MEAL_LABELS = {
  breakfast: "아침",
  lunch: "점심",
  dinner: "저녁",
  snack: "간식",
};

const TABS = [
  { key: "meals", label: "식단" },
  { key: "activity", label: "채팅 · 포인트" },
  { key: "health", label: "걸음 · 수면" },
  { key: "survey", label: "설문" },
  { key: "motivation", label: "동기 점검" },
  { key: "safety", label: "위험 신호" },
];

// 설문 트리거 유형 라벨
const SURVEY_KIND_LABELS = {
  onboarding: "온보딩",
  recurring: "정기",
};

// 응답 상태 라벨
const SURVEY_STATUS_LABELS = {
  completed: "완료",
  in_progress: "진행 중",
  abandoned: "폐기",
};

// derived_flags 중 '값이 켜졌을 때' 위험/특이 신호로 강조할 boolean 플래그.
// 키 → 한국어 라벨. (수치형/문자형 플래그는 아래 SCORE_FLAG_LABELS 에서 따로 표시)
const RISK_FLAG_LABELS = {
  suicide_acute: "자살 위험(급성)",
  suicide_screen: "자살 선별 양성",
  purging_flag: "제거행동(purging)",
  anorexia_candidate: "신경성 식욕부진 의심",
  bed_candidate: "폭식장애 의심",
  psychosis_positive: "정신증 의심",
  mania_positive: "조증 의심",
  depression_positive: "우울 양성",
  anxiety_positive: "불안 양성",
  panic_positive: "공황 양성",
  social_phobia_positive: "사회불안 양성",
  ocd_positive: "강박 양성",
  adhd_positive: "ADHD 양성",
  ptsd_positive: "PTSD 양성",
  compensatory_exercise_flag: "보상운동",
  weight_control_tier2: "체중조절 행동",
  body_dissatisfaction_severe: "심한 신체 불만족",
};

// 수치/구간/문자형으로 그대로 보여줄 플래그.
const SCORE_FLAG_LABELS = {
  bmi: "BMI",
  bmi_category: "BMI 구간",
  phq2_sum: "PHQ-2(우울)",
  gad_sum: "GAD(불안)",
  adhd_sum: "ADHD 점수",
  readiness_stage: "변화 준비도",
  importance: "변화 중요도",
  confidence: "변화 자신감",
};

export default function UserDetail() {
  const { userId } = useParams();
  const navigate = useNavigate();

  const [user, setUser] = useState(null);
  const [tab, setTab] = useState("meals");
  const [error, setError] = useState("");
  const [withdrawing, setWithdrawing] = useState(false);
  const { admin, scope } = useAuth();

  const load = () => api.user(userId).then(setUser).catch((e) => setError(e.message));
  useEffect(() => {
    setError("");
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [userId]);

  const isSelf = admin && user && admin.id === user.id;

  // 회원 탈퇴(익명화) — 확인 한 번 후 처리하고, 탈퇴 회원은 목록에서 빠지므로 목록으로 돌아간다.
  const withdraw = async () => {
    if (
      !window.confirm(
        `${user.user_id} 회원을 정말 탈퇴시키겠습니까?\n\n되돌릴 수 없으며, 회원 목록에서 사라집니다.`
      )
    )
      return;
    setWithdrawing(true);
    setError("");
    try {
      await api.withdrawUser(user.id);
      navigate("/users", { replace: true });
    } catch (e) {
      setError(e.message);
      setWithdrawing(false);
    }
  };

  return (
    <div className="page">
      <div className="detail-topbar">
        <button className="back-btn" onClick={() => navigate(-1)}>
          <ArrowLeft size={16} /> 회원 목록
        </button>
        {/* 회원 탈퇴는 되돌릴 수 없어 운영팀·슈퍼만 한다 (기관 계정은 서버가 403) */}
        {user && !user.deleted_at && !isSelf && scope?.kind !== "site" && (
          <button className="btn-danger-ghost" onClick={withdraw} disabled={withdrawing}>
            <UserX size={15} /> 회원 탈퇴
          </button>
        )}
      </div>

      {error && <p className="error-banner">{error}</p>}

      {user && (
        <>
          <header className="detail-header">
            <div className="detail-avatar">
              {user.profile_image_path ? (
                <img src={user.profile_image_path} alt="" />
              ) : (
                <span>{user.user_id.slice(0, 1).toUpperCase()}</span>
              )}
            </div>
            <div className="detail-id">
              <h1>
                {user.user_id}
                {user.is_admin && <span className="badge-admin">관리자</span>}
                <SiteChip code={user.site_code} />
                {user.deleted_at && <span className="badge-withdrawn">탈퇴</span>}
              </h1>
              <p className="detail-meta">
                {user.nickname || "닉네임 없음"} · {user.email || "이메일 없음"}
              </p>
              <p className="detail-meta">
                가입일 {new Date(user.created_at).toLocaleDateString("ko-KR")}
                {" · 최근 사용 "}
                {user.last_active_at
                  ? new Date(user.last_active_at).toLocaleString("ko-KR")
                  : "기록 없음"}
                {user.age != null && ` · ${user.age}세`}
                {user.height_cm != null && ` · ${user.height_cm}cm`}
                {user.weight_kg != null && ` · ${user.weight_kg}kg`}
                {user.last_platform && (
                  <>
                    {" · "}
                    <PlatformBadge platform={user.last_platform} />
                  </>
                )}
                {user.research_id && (
                  <span title="워치 수면 모니터링 시트에 나오는 연구 ID">
                    {" · 연구 ID "}
                    {user.research_id}
                  </span>
                )}
              </p>
              {user.deleted_at && (
                <p className="detail-meta withdrawn-meta">
                  {new Date(user.deleted_at).toLocaleString("ko-KR")}에 탈퇴(익명화)된 회원이에요.
                </p>
              )}
            </div>
            <div className="detail-stats">
              <Stat label="식단" value={user.meal_count} />
              <Stat label="채팅" value={user.chat_count} />
              <Stat label="XP" value={user.xp} />
              <Stat label="CP" value={user.cp} />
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

          {tab === "meals" && <MealsTab userId={userId} />}
          {tab === "activity" && <ActivityTab userId={userId} />}
          {tab === "health" && <HealthTab userId={userId} />}
          {tab === "survey" && <SurveyTab userId={userId} />}
          {tab === "motivation" && <MotivationTab userId={userId} />}
          {tab === "safety" && <SafetyTab userId={userId} />}
        </>
      )}
    </div>
  );
}

function Stat({ label, value }) {
  return (
    <div className="mini-stat">
      <span className="mini-stat-value">{value?.toLocaleString?.() ?? value}</span>
      <span className="mini-stat-label">{label}</span>
    </div>
  );
}

// --- 식단 탭 ---------------------------------------------------------------

// 식단 사진 촬영 시각 표시. taken_at 은 시간대 없는 기기 현지 시각("YYYY-MM-DDTHH:mm:ss")이라
// Date 로 바꾸지 않고 글자 그대로 잘라 쓴다. 기록 날짜와 다른 날 찍은 사진이면 날짜도 붙인다.
function formatTakenAt(takenAt, eatenOn) {
  const time = takenAt.slice(11, 16);
  if (takenAt.slice(0, 10) === eatenOn) return `촬영 ${time}`;
  return `촬영 ${Number(takenAt.slice(5, 7))}/${Number(takenAt.slice(8, 10))} ${time}`;
}

function MealsTab({ userId }) {
  const [meals, setMeals] = useState(null);
  const [error, setError] = useState("");

  useEffect(() => {
    api.userMeals(userId).then(setMeals).catch((e) => setError(e.message));
  }, [userId]);

  // 사진 주소는 1시간쯤 뒤 만료된다. 화면을 오래 켜 둬서 사진이 안 뜨면 새 주소를 받아온다.
  // (다른 이유로 계속 실패할 때 요청이 되풀이되지 않게 1분에 한 번만)
  const photoRefreshedAt = useRef(0);
  const refreshPhotos = () => {
    if (Date.now() - photoRefreshedAt.current < 60_000) return;
    photoRefreshedAt.current = Date.now();
    api.userMeals(userId).then(setMeals).catch(() => {});
  };

  if (error) return <p className="error-banner">{error}</p>;
  if (!meals) return <p className="muted">불러오는 중…</p>;
  if (meals.length === 0) return <p className="muted">기록된 식단이 없어요.</p>;

  return (
    <div className="meal-list">
      {meals.map((m) => (
        <div className="meal-card" key={m.id}>
          {m.image_path && (
            <div className="meal-thumb-col">
              <img className="meal-thumb" src={m.image_path} alt="" onError={refreshPhotos} />
              {m.taken_at && (
                <span className="meal-taken-at">{formatTakenAt(m.taken_at, m.eaten_on)}</span>
              )}
            </div>
          )}
          <div className="meal-info">
            <div className="meal-top">
              <span className="meal-type">{MEAL_LABELS[m.meal_type] || m.meal_type}</span>
              <span className="meal-date">
                {new Date(m.eaten_on).toLocaleDateString("ko-KR")}
              </span>
            </div>
            {m.menu && <p className="meal-menu">{m.menu}</p>}
            <div className="meal-macros">
              {m.calories != null && <span>{m.calories}kcal</span>}
              {m.protein_g != null && <span>단백 {m.protein_g}g</span>}
              {m.carbs_g != null && <span>탄수 {m.carbs_g}g</span>}
              {m.fat_g != null && <span>지방 {m.fat_g}g</span>}
            </div>
            {m.ai_comment && <p className="meal-ai">💬 {m.ai_comment}</p>}
          </div>
        </div>
      ))}
    </div>
  );
}

// --- 채팅 · 포인트 탭 ------------------------------------------------------

function ActivityTab({ userId }) {
  const [chat, setChat] = useState(null);
  const [points, setPoints] = useState(null);
  const [error, setError] = useState("");

  useEffect(() => {
    Promise.all([api.userChat(userId), api.userPoints(userId)])
      .then(([c, p]) => {
        setChat(c);
        setPoints(p);
      })
      .catch((e) => setError(e.message));
  }, [userId]);

  if (error) return <p className="error-banner">{error}</p>;

  return (
    <div className="activity-grid">
      <section className="activity-col">
        <h3 className="col-title">채팅 내역</h3>
        {!chat ? (
          <p className="muted">불러오는 중…</p>
        ) : chat.length === 0 ? (
          <p className="muted">채팅 내역이 없어요.</p>
        ) : (
          <div className="chat-log">
            {chat.map((m) => (
              <div key={m.id} className={`chat-bubble ${m.role}`}>
                <span className="chat-role">{m.role === "ai" ? "AI" : "회원"}</span>
                <p className="chat-text">{m.text}</p>
                <span className="chat-time">
                  {new Date(m.created_at).toLocaleString("ko-KR")}
                </span>
              </div>
            ))}
          </div>
        )}
      </section>

      <section className="activity-col">
        <h3 className="col-title">포인트 적립 내역</h3>
        {!points ? (
          <p className="muted">불러오는 중…</p>
        ) : points.length === 0 ? (
          <p className="muted">적립 내역이 없어요.</p>
        ) : (
          <ul className="point-log">
            {points.map((p) => (
              <li key={p.id} className="point-row">
                <div>
                  <span className="point-label">{p.label}</span>
                  <span className="point-date">
                    {new Date(p.created_at).toLocaleDateString("ko-KR")}
                  </span>
                </div>
                <span className="point-amount">+{p.amount}</span>
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}

// --- 걸음 · 수면 탭 -------------------------------------------------------
// 측정이 '잘 돌아가는지' 확인용: 빠진 날은 빈칸, 이상해 보이는 값은 강조.
// 수면 날짜는 '일어난 날' 기준(11/9 줄 = 11/8 밤에 잔 잠).

const STEPS_SOURCE_LABELS = {
  phone_sensor: "폰 센서",
  health_connect: "Health Connect",
  healthkit: "HealthKit",
};
const SLEEP_SOURCE_LABELS = {
  phone_mic: "폰 마이크",
  health_connect: "Health Connect",
  healthkit: "HealthKit",
};
const HEALTH_RANGES = [7, 30, 90];
const SLEEP_RAW_DAYS = 3; // 원자료 내려받기 범위(오늘 포함)
const SLEEP_SHORT_MIN = 180; // 3시간 미만 — 측정이 중간에 끊겼을 가능성
const SLEEP_LONG_MIN = 720; // 12시간 초과 — 깨어 있던 시간이 잠으로 잡혔을 가능성

function fmtMinutes(min) {
  if (min == null) return "";
  return `${Math.floor(min / 60)}시간 ${min % 60}분`;
}

/** 회원 확인 칸 — 고침이면 배지 + 앱이 잰 원래 값, 맞음이면 배지만, 답이 없으면 빈칸. */
function SleepCheck({ day }) {
  if (day.sleep_check === "confirmed") return <span className="badge-sleep-check is-confirmed">맞음</span>;
  if (day.sleep_check !== "edited") return null;
  const app = `${fmtClock(day.app_bed_start)} ~ ${fmtClock(day.app_wake_end)}`;
  return (
    <span className="sleep-check-edited" title={`앱이 잰 값: ${app} · ${fmtMinutes(day.app_asleep_minutes)}`}>
      <span className="badge-sleep-check is-edited">고침</span>
      <span className="sleep-check-app">
        앱 {app}
        <br />
        {fmtMinutes(day.app_asleep_minutes)}
      </span>
    </span>
  );
}

function fmtClock(iso) {
  if (!iso) return "";
  return new Date(iso).toLocaleTimeString("ko-KR", {
    hour: "2-digit",
    minute: "2-digit",
    timeZone: "Asia/Seoul",
  });
}

function fmtDay(day) {
  // "2026-11-09" → "11/9 (월)" — 문자열을 직접 나눠 시간대 밀림 없음
  const [y, m, d] = day.split("-").map(Number);
  const wd = "일월화수목금토"[new Date(Date.UTC(y, m - 1, d)).getUTCDay()];
  return `${m}/${d} (${wd})`;
}

function HealthTab({ userId }) {
  const [days, setDays] = useState(30);
  const [data, setData] = useState(null);
  const [error, setError] = useState("");

  const [reference, setReference] = useState(null);
  const [downloading, setDownloading] = useState(false);
  const [downloadError, setDownloadError] = useState("");

  async function downloadSleepRaw() {
    setDownloading(true);
    setDownloadError("");
    try {
      const { blob, filename } = await api.exportSleepRaw(userId, { days: SLEEP_RAW_DAYS });
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = filename;
      document.body.appendChild(link);
      link.click();
      link.remove();
      URL.revokeObjectURL(url);
    } catch (e) {
      setDownloadError(e.message);
    } finally {
      setDownloading(false);
    }
  }

  useEffect(() => {
    setData(null);
    setReference(null);
    setError("");
    api.userHealth(userId, { days }).then(setData).catch((e) => setError(e.message));
    // 워치 기록은 없어도 되는 참고 자료 — 실패해도 위 표는 그대로 보여준다
    api.userReferenceSleep(userId, { days }).then(setReference).catch(() => setReference({ sessions: [] }));
  }, [userId, days]);

  if (error) return <p className="error-banner">{error}</p>;

  return (
    <div className="health-tab">
      <div className="health-toolbar">
        <div className="health-ranges">
          {HEALTH_RANGES.map((n) => (
            <button
              key={n}
              className={`health-range${days === n ? " active" : ""}`}
              onClick={() => setDays(n)}
            >
              최근 {n}일
            </button>
          ))}
        </div>
        {data && (
          <span className="muted">
            마지막 업로드{" "}
            {data.last_synced_at
              ? new Date(data.last_synced_at).toLocaleString("ko-KR")
              : "없음"}
          </span>
        )}
        <button className="btn-ghost btn-export" onClick={downloadSleepRaw} disabled={downloading}>
          <Download size={15} />
          {downloading ? "만드는 중…" : `최근 ${SLEEP_RAW_DAYS}일 수면 원자료 받기`}
        </button>
      </div>
      {downloadError && <p className="error-banner">{downloadError}</p>}

      {!data ? (
        <p className="muted">불러오는 중…</p>
      ) : (
        <>
          <div className="health-summary">
            <Stat label={`수면 기록 (${days}일 중)`} value={`${data.sleep_days}일`} />
            <Stat label="평균 수면" value={fmtMinutes(data.avg_asleep_minutes) || "—"} />
            <Stat label={`걸음 기록 (${days}일 중)`} value={`${data.steps_days}일`} />
            <Stat label="평균 걸음" value={data.avg_steps?.toLocaleString() ?? "—"} />
          </div>

          <div className="table-wrap table-scroll">
            <table className="data-table health-table sleep-table">
              <thead>
                <tr>
                  <th>날짜</th>
                  <th className="num">걸음수</th>
                  <th>걸음 출처</th>
                  <th className="num">워치(건강 앱) 걸음</th>
                  <th className="num">잔 시간</th>
                  <th>잠든 시각</th>
                  <th>일어난 시각</th>
                  <th title="아침 확인 질문에 회원이 답한 것 — 고침이면 왼쪽 값은 회원 값, 아래 작은 글씨가 앱이 잰 값">회원 확인</th>
                  <th>수면 출처</th>
                  <th className="num">효율</th>
                  <th className="num">깊은</th>
                  <th className="num">얕은</th>
                  <th className="num">렘(추정)</th>
                  <th className="num">깬 시간(횟수)</th>
                  <th className="num">호흡수</th>
                  <th className="num">숨 감지</th>
                  <th className="num">무호흡/저호흡</th>
                </tr>
              </thead>
              <tbody>
                {data.days.map((d) => {
                  const m = d.asleep_minutes;
                  const odd = m != null && (m < SLEEP_SHORT_MIN || m > SLEEP_LONG_MIN);
                  return (
                    <tr key={d.day}>
                      <td>{fmtDay(d.day)}</td>
                      <td className="num">
                        {d.steps != null ? d.steps.toLocaleString() : <span className="health-missing">—</span>}
                      </td>
                      <td className="health-source">
                        {STEPS_SOURCE_LABELS[d.steps_source] || d.steps_source || ""}
                      </td>
                      <td className="num">
                        {d.watch_steps != null ? d.watch_steps.toLocaleString() : <span className="health-missing">—</span>}
                      </td>
                      <td
                        className={`num${odd ? " health-odd" : ""}`}
                        title={odd ? "3시간 미만이거나 12시간 초과 — 측정 확인 필요" : undefined}
                      >
                        {m != null ? fmtMinutes(m) : <span className="health-missing">—</span>}
                      </td>
                      <td>{fmtClock(d.bed_start)}</td>
                      <td>{fmtClock(d.wake_end)}</td>
                      <td>
                        <SleepCheck day={d} />
                      </td>
                      <td className="health-source">
                        {SLEEP_SOURCE_LABELS[d.sleep_source] || d.sleep_source || ""}
                      </td>
                      {d.sleep_efficiency == null ? (
                        <td colSpan={8} className="health-missing num" />
                      ) : (
                        <>
                          <td className="num cell-strong">{d.sleep_efficiency}%</td>
                          <td className="num">{fmtMinutes(d.deep_minutes)}</td>
                          <td className="num">{fmtMinutes(d.light_minutes)}</td>
                          <td className="num">{fmtMinutes(d.rem_minutes)}</td>
                          <td className="num">
                            {d.awake_minutes}분 ({d.awakenings ?? 0}회)
                          </td>
                          <td className="num">{d.breathing_rate == null ? "—" : `${d.breathing_rate}회/분`}</td>
                          <td className="num">{d.breathing_detected_pct == null ? "—" : `${d.breathing_detected_pct}%`}</td>
                          <td className="num">
                            {d.apnea_count ?? 0} / {d.hypopnea_count ?? 0}
                          </td>
                        </>
                      )}
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          <p className="muted health-note">
            수면 날짜는 일어난 날 기준이에요. 빨간 값은 3시간 미만·12시간 초과로, 측정이 끊겼거나
            깨어 있던 시간이 잠으로 잡혔을 수 있어요. 효율부터 오른쪽 지표는 앱 1.0.18 이상의 소리 측정에서만 나오는
            추정값이에요 — 숨 감지가 낮은 밤은 호흡수·무호흡·렘을 믿기 어려워요.
          </p>
          <ReferenceSleep reference={reference} phoneDays={data.days} />
        </>
      )}
    </div>
  );
}

// 워치(건강 앱) 수면 기록 — 소리 측정과 같은 밤을 비교하기 위한 참고 기록. 관리자 화면에만 있다.
const STAGE_COLORS = {
  awake: "#e8a33d",
  inBed: "#e8a33d",
  light: "#9db8e8",
  asleep: "#9db8e8",
  deep: "#34508f",
  rem: "#a57fd6",
};
const DEVICE_LABELS = { watch: "워치", phone: "휴대폰", ring: "반지", fitnessBand: "밴드" };

function StageBar({ session }) {
  const total = (new Date(session.end_at) - new Date(session.start_at)) / 1000;
  if (!session.stages.length || !(total > 0)) return <span className="health-missing">단계 없음</span>;
  return (
    <div className="stage-bar" title="주황 깸 · 하늘 얕은 잠 · 남색 깊은 잠 · 보라 렘">
      {session.stages.map((st, i) => (
        <span
          key={i}
          style={{
            left: `${(st.s / total) * 100}%`,
            width: `${((st.e - st.s) / total) * 100}%`,
            background: STAGE_COLORS[st.st] || "#ccc",
          }}
        />
      ))}
    </div>
  );
}

function ReferenceSleep({ reference, phoneDays }) {
  if (!reference) return null;
  const phoneByDay = new Map(phoneDays.map((d) => [d.day, d]));
  return (
    <div className="reference-sleep">
      <h4 className="reference-sleep-title">워치 수면 기록 (참고 · 관리자 전용)</h4>
      {reference.sessions.length === 0 ? (
        <p className="muted">
          이 기간에 받은 워치 수면 기록이 없어요. 회원이 앱 설정에서 '워치 수면 기록 보내기'를 켜야 들어와요.
        </p>
      ) : (
        <>
          <div className="table-wrap table-scroll">
            <table className="data-table health-table sleep-table">
              <thead>
                <tr>
                  <th>날짜</th>
                  <th>기기</th>
                  <th>잠든 시각</th>
                  <th>일어난 시각</th>
                  <th className="num">잔 시간</th>
                  <th className="num">깊은</th>
                  <th className="num">얕은</th>
                  <th className="num">렘</th>
                  <th className="num">깬 시간</th>
                  <th>단계 흐름</th>
                  <th className="num">폰 마이크 잔 시간</th>
                  <th className="num">차이</th>
                </tr>
              </thead>
              <tbody>
                {reference.sessions.map((s) => {
                  const phone = phoneByDay.get(s.day);
                  const phoneMin = phone?.sleep_source === "phone_mic" ? phone.asleep_minutes : null;
                  const diff = phoneMin == null ? null : phoneMin - s.asleep_minutes;
                  return (
                    <tr key={s.id}>
                      <td>{fmtDay(s.day)}</td>
                      <td className="health-source" title={s.source_name || undefined}>
                        {DEVICE_LABELS[s.device_type] || s.device_type || s.source_name || ""}
                      </td>
                      <td>{fmtClock(s.start_at)}</td>
                      <td>{fmtClock(s.end_at)}</td>
                      <td className="num cell-strong">{fmtMinutes(s.asleep_minutes)}</td>
                      {s.has_stages ? (
                        <>
                          <td className="num">{fmtMinutes(s.deep_minutes)}</td>
                          <td className="num">{fmtMinutes(s.light_minutes)}</td>
                          <td className="num">{fmtMinutes(s.rem_minutes)}</td>
                          <td className="num">{s.awake_minutes}분</td>
                        </>
                      ) : (
                        <td colSpan={4} className="health-missing num" />
                      )}
                      <td className="stage-bar-cell">
                        <StageBar session={s} />
                      </td>
                      <td className="num">
                        {phoneMin == null ? <span className="health-missing">—</span> : fmtMinutes(phoneMin)}
                      </td>
                      <td className="num">
                        {diff == null ? "" : `${diff > 0 ? "+" : ""}${diff}분`}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          <p className="muted health-note">
            워치(건강 앱)가 기록한 수면을 단계 구간째 받은 참고 기록이에요. 회원 화면·채팅·리포트에는 쓰이지 않아요.
            한 줄이 건강 앱의 수면 기록 하나라 낮잠도 따로 나와요. '차이'는 같은 날(일어난 날) 폰 마이크 잔 시간 − 워치
            잔 시간이에요. 워치 단계도 추정값이라 정답이 아니라 비교 기준이에요.
          </p>
        </>
      )}
    </div>
  );
}

// --- 동기 점검 탭 ----------------------------------------------------------
// 주 1회 홈에서 묻는 중요도·자신감(0~10) + 선택 몸무게.
// 첫 사전설문 때 답도 한 줄 넣는다 — 변화의 출발점(재설문 값은 자동 복사라 쓰지 않음).

function fmtDateTime(iso) {
  if (!iso) return "—";
  return new Date(iso).toLocaleString("ko-KR", {
    year: "numeric", month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit",
  });
}

// 직전 값 대비 변화 — ▲2 / ▼1 / –
// neutral: 체중처럼 늘고 주는 게 좋고 나쁨이 아닌 값 — 색을 입히지 않는다
function Delta({ now, prev, neutral = false }) {
  if (now == null || prev == null) return null;
  const d = Math.round((now - prev) * 10) / 10;
  if (d === 0) return <span className="mc-delta">–</span>;
  const tone = neutral ? "" : d > 0 ? " up" : " down";
  return <span className={`mc-delta${tone}`}>{d > 0 ? `▲${d}` : `▼${-d}`}</span>;
}

// 첫 기록부터 지금까지 '92 → 90.5 → 90kg' 로 한 줄에
function ChangeFlow({ label, values, unit = "", neutral = false }) {
  if (values.length === 0) return null;
  const now = values[values.length - 1];
  return (
    <div className="mc-flow">
      <span className="mc-flow-label">{label}</span>
      <span className="mc-flow-values">
        {values.slice(0, -1).map((v, i) => <span key={i}>{v} → </span>)}
        <strong>{now}{unit}</strong>
      </span>
      {values.length > 1 && (
        <span className="mc-flow-total">
          처음 대비 <Delta now={now} prev={values[0]} neutral={neutral} />
        </span>
      )}
    </div>
  );
}

function MotivationTab({ userId }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState("");

  useEffect(() => {
    setData(null);
    setError("");
    api.userMotivation(userId).then(setData).catch((e) => setError(e.message));
  }, [userId]);

  if (error) return <p className="error-banner">{error}</p>;
  if (!data) return <p className="muted">불러오는 중…</p>;

  const checks = data.checks;
  const base = data.baseline;
  // 점검 + 설문 때 답을 최신순으로 — 각 줄의 변화는 바로 아래(더 오래된) 줄과 비교
  const rows = [
    ...checks.map((c) => ({ ...c, kind: "check", at: c.created_at })),
    ...(base ? [{ ...base, id: "survey", kind: "survey", at: base.answered_at }] : []),
  ].sort((a, b) => new Date(b.at) - new Date(a.at));
  const last = checks[0];
  // 누적 흐름(오래된 순) — 안 적은 값은 건너뛴다
  const flowOf = (key) => rows.map((r) => r[key]).filter((v) => v != null).reverse();
  const weights = flowOf("weight_kg");
  // 몸무게는 비운 주가 많아, 바로 아래 줄이 아니라 '마지막으로 적은 값'과 비교한다
  const prevWeight = (i) => rows.slice(i + 1).find((r) => r.weight_kg != null)?.weight_kg;
  const nextDue = data.next_due_at ? new Date(data.next_due_at) : null;

  return (
    <div className="health-tab">
      <div className="health-summary">
        <Stat label="응답 횟수" value={`${checks.length}회`} />
        <Stat label="마지막 응답" value={last ? new Date(last.created_at).toLocaleDateString("ko-KR") : "—"} />
        <Stat
          label="다음 예정"
          value={
            !data.survey_completed
              ? "설문 미완료"
              : nextDue <= new Date()
                ? "지금 뜰 차례"
                : nextDue.toLocaleDateString("ko-KR")
          }
        />
        <Stat label="최근 중요도 · 자신감" value={last ? `${last.importance} · ${last.confidence}` : "—"} />
        <Stat
          label="체중 변화 (처음 대비)"
          value={
            weights.length > 1
              ? `${(weights[weights.length - 1] - weights[0]).toLocaleString("ko-KR", {
                  maximumFractionDigits: 1, signDisplay: "exceptZero",
                })}kg`
              : "—"
          }
        />
      </div>

      {rows.length > 0 && (
        <div className="mc-flows">
          <ChangeFlow label="중요도" values={flowOf("importance")} />
          <ChangeFlow label="자신감" values={flowOf("confidence")} />
          <ChangeFlow label="몸무게" values={weights} unit="kg" neutral />
        </div>
      )}

      {!data.survey_completed && (
        <p className="muted health-note">사전설문을 완료하지 않아 동기 점검 창이 뜨지 않아요.</p>
      )}
      {data.eating_high_risk && (
        <p className="muted health-note">섭식 고위험군이라 몸무게 칸은 보이지 않아요.</p>
      )}

      {rows.length === 0 ? (
        <p className="muted">동기 점검 기록이 없어요.</p>
      ) : (
        <div className="table-wrap table-scroll">
          <table className="data-table health-table">
            <thead>
              <tr>
                <th>응답 시각</th>
                <th className="num">중요도</th>
                <th className="num">자신감</th>
                <th className="num">몸무게</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r, i) => {
                const prev = rows[i + 1];
                return (
                  <tr key={r.id} className={r.kind === "survey" ? "mc-baseline" : undefined}>
                    <td>
                      {fmtDateTime(r.at)}
                      {r.kind === "survey" && <span className="muted"> (첫 사전설문)</span>}
                    </td>
                    <td className="num">{r.importance ?? "—"} <Delta now={r.importance} prev={prev?.importance} /></td>
                    <td className="num">{r.confidence ?? "—"} <Delta now={r.confidence} prev={prev?.confidence} /></td>
                    <td className="num">
                      {r.weight_kg != null ? `${r.weight_kg}kg` : "—"}{" "}
                      <Delta now={r.weight_kg} prev={prevWeight(i)} neutral />
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      <p className="muted health-note">
        창은 마지막 응답(없으면 설문 완료) 7일 뒤부터 앱을 켜거나 앱으로 돌아올 때 떠요. '나중에'를 누른 기록은 남지 않아요.
      </p>
    </div>
  );
}

// --- 설문 탭 --------------------------------------------------------------

function SurveyTab({ userId }) {
  const [responses, setResponses] = useState(null);
  const [includeInProgress, setIncludeInProgress] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    setResponses(null);
    setError("");
    api
      .userSurveyResponses(userId, { includeInProgress })
      .then(setResponses)
      .catch((e) => setError(e.message));
  }, [userId, includeInProgress]);

  if (error) return <p className="error-banner">{error}</p>;

  return (
    <div className="survey-list">
      <label className="survey-toggle">
        <input
          type="checkbox"
          checked={includeInProgress}
          onChange={(e) => setIncludeInProgress(e.target.checked)}
        />
        진행 중(미완료) 응답도 보기
      </label>

      {!responses ? (
        <p className="muted">불러오는 중…</p>
      ) : responses.length === 0 ? (
        <p className="muted">제출된 설문이 없어요.</p>
      ) : (
        responses.map((r) => <SurveyResponseCard key={r.id} response={r} />)
      )}
    </div>
  );
}

function SurveyResponseCard({ response: r }) {
  const when = r.completed_at || r.started_at;
  // derived_flags 를 (위험 boolean / 수치·구간 / 기타) 로 분류해 보여준다.
  const flags = r.derived_flags || {};
  const riskFlags = Object.keys(RISK_FLAG_LABELS).filter((k) => flags[k]);
  const scoreFlags = Object.keys(SCORE_FLAG_LABELS).filter(
    (k) => flags[k] !== undefined && flags[k] !== null && flags[k] !== "",
  );
  const answerCount = Object.keys(r.answers || {}).length;

  return (
    <div className="survey-card">
      <div className="survey-card-top">
        <span className="survey-kind">
          {SURVEY_KIND_LABELS[r.kind] || r.kind}
        </span>
        <span className="survey-version">{r.schema_version}</span>
        <span className={`survey-status survey-status-${r.status}`}>
          {SURVEY_STATUS_LABELS[r.status] || r.status}
        </span>
        <span className="survey-date">
          {new Date(when).toLocaleString("ko-KR")}
        </span>
      </div>

      {riskFlags.length > 0 && (
        <div className="survey-flags">
          {riskFlags.map((k) => (
            <span key={k} className="survey-flag-risk">
              <AlertTriangle size={12} /> {RISK_FLAG_LABELS[k]}
            </span>
          ))}
        </div>
      )}

      {scoreFlags.length > 0 && (
        <div className="survey-scores">
          {scoreFlags.map((k) => (
            <span key={k} className="survey-score">
              <span className="survey-score-label">{SCORE_FLAG_LABELS[k]}</span>
              <span className="survey-score-value">{String(flags[k])}</span>
            </span>
          ))}
        </div>
      )}

      <details className="survey-raw">
        <summary>응답 원본 보기 ({answerCount}문항)</summary>
        <pre className="survey-json">
          {JSON.stringify(r.answers, null, 2)}
        </pre>
        {Object.keys(flags).length > 0 && (
          <>
            <p className="survey-raw-title">derived_flags (채점 결과 전체)</p>
            <pre className="survey-json">
              {JSON.stringify(flags, null, 2)}
            </pre>
          </>
        )}
      </details>
    </div>
  );
}

// --- 위험 신호 탭 ----------------------------------------------------------

function SafetyTab({ userId }) {
  const [events, setEvents] = useState(null);
  const [error, setError] = useState("");

  useEffect(() => {
    api.userSafetyEvents(userId).then(setEvents).catch((e) => setError(e.message));
  }, [userId]);

  if (error) return <p className="error-banner">{error}</p>;
  if (!events) return <p className="muted">불러오는 중…</p>;
  if (events.length === 0) return <p className="muted">감지된 위험 신호가 없어요.</p>;

  return (
    <div className="safety-list">
      {events.map((ev) => {
        const risk = riskMeta(ev.risk_level);
        return (
          <div className="safety-card" key={ev.id} style={{ borderLeftColor: risk.color }}>
            <div className="safety-main">
              <div className="safety-top">
                <span className="risk-badge" style={{ color: risk.color, background: risk.bg }}>
                  <AlertTriangle size={13} /> {risk.label}
                </span>
                <span className="safety-category">{categoryLabel(ev.detected_category)}</span>
                <span className="safety-source">{ev.source === "survey" ? "설문" : "채팅"}</span>
              </div>
              <p className="safety-meta">
                {new Date(ev.created_at).toLocaleString("ko-KR")} ·{" "}
                {STATUS_LABELS[ev.status] || ev.status}
              </p>
            </div>
          </div>
        );
      })}
    </div>
  );
}
