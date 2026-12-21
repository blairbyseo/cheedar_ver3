/* 백엔드(FastAPI) 호출을 한 곳에 모은 얇은 래퍼.
 *
 * - 모든 요청은 쿠키 기반 인증(credentials: include) — 사용자 앱과 동일.
 * - /api 는 vite.config.js 의 프록시가 백엔드(8000)로 넘긴다.
 * - 실패하면 백엔드가 준 detail 메시지를 담은 Error 를 던진다(상태코드 포함).
 */

async function request(path, options = {}) {
  const res = await fetch(`/api${path}`, {
    credentials: "include",
    // 관리자 데이터는 항상 최신이어야 하고, CloudFront 가 API 404/403 을 index.html(200)로
    // 바꿔 보내는 설정이 있어 그 HTML 이 브라우저 캐시에 남으면 계속 깨진다 → 캐시 사용 안 함.
    cache: "no-store",
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });

  if (!res.ok) {
    const data = await res.json().catch(() => ({}));
    const err = new Error(data.detail || `요청에 실패했어요 (${res.status})`);
    err.status = res.status;
    throw err;
  }
  if (res.status === 204) return null;
  // JSON 대신 HTML(index.html)이 왔다 = 서버에 그 API 가 없음(CloudFront 가 404 를 가림)
  if (!(res.headers.get("content-type") || "").includes("application/json")) {
    const err = new Error("서버에 이 기능이 아직 없어요. 백엔드 배포 상태를 확인해 주세요.");
    err.status = 404;
    throw err;
  }
  return res.json();
}

function qs(params) {
  const sp = new URLSearchParams();
  Object.entries(params).forEach(([k, v]) => {
    if (v !== undefined && v !== null && v !== "") sp.append(k, v);
  });
  const s = sp.toString();
  return s ? `?${s}` : "";
}

export const api = {
  // --- 인증 ---
  me: () => request("/auth/me"),
  login: (userId, password) =>
    request("/auth/login", {
      method: "POST",
      body: JSON.stringify({ user_id: userId, password }),
    }),
  logout: () => request("/auth/logout", { method: "POST" }),

  // --- 관리자 ---
  dashboard: () => request("/admin/stats/dashboard"),
  users: ({ q, sort, order, page, pageSize } = {}) =>
    request(`/admin/users${qs({ q, sort, order, page, page_size: pageSize })}`),
  // 현재 검색/정렬을 반영한 회원 전체를 CSV(blob)로 받아온다.
  exportUsers: async ({ q, sort, order } = {}) => {
    const res = await fetch(
      `/api/admin/users/export${qs({ q, sort, order })}`,
      { credentials: "include" }
    );
    if (!res.ok) {
      const data = await res.json().catch(() => ({}));
      const err = new Error(data.detail || `내보내기에 실패했어요 (${res.status})`);
      err.status = res.status;
      throw err;
    }
    const cd = res.headers.get("Content-Disposition") || "";
    const match = cd.match(/filename="?([^"]+)"?/);
    return { blob: await res.blob(), filename: match ? match[1] : "users.csv" };
  },
  // 사이드바 바로가기 주소(구글시트 등) — 관리자에게만 내려온다
  links: () => request("/admin/links"),
  user: (id) => request(`/admin/users/${id}`),
  // 회원 탈퇴(익명화) — 되돌릴 수 없음
  withdrawUser: (id) => request(`/admin/users/${id}/withdraw`, { method: "POST" }),
  userMeals: (id) => request(`/admin/users/${id}/meals`),
  userChat: (id) => request(`/admin/users/${id}/chat-messages`),
  userPoints: (id) => request(`/admin/users/${id}/points`),
  // 주 1회 동기 점검 — 기록(최신순) + 설문 때 답 + 다음 예정 시각
  userMotivation: (id) => request(`/admin/users/${id}/motivation`),
  // 최근 days일 걸음수·수면 (기록 없는 날도 빈 줄로 포함)
  // 건강 데이터 수집 현황 — 날짜별·출처별 + 회원별 마지막 수신
  healthOverview: ({ days } = {}) => request(`/admin/health/overview${qs({ days })}`),
  userHealth: (id, { days } = {}) => request(`/admin/users/${id}/health${qs({ days })}`),
  // 최근 days일 수면 원자료(30초 기록) 엑셀 — 관리자 전용
  exportSleepRaw: async (id, { days }) => {
    const res = await fetch(`/api/admin/users/${id}/sleep-raw${qs({ days })}`, {
      credentials: "include",
      cache: "no-store",
    });
    const type = res.headers.get("content-type") || "";
    // CloudFront 가 404 를 index.html(200)로 바꿔 보내므로 엑셀이 맞는지 본다
    if (!res.ok || !type.includes("spreadsheetml")) {
      const data = await res.json().catch(() => ({}));
      throw new Error(data.detail || `최근 ${days}일 동안 받은 수면 기록이 없거나 내려받지 못했어요.`);
    }
    const match = (res.headers.get("Content-Disposition") || "").match(/filename="?([^"]+)"?/);
    return { blob: await res.blob(), filename: match ? match[1] : "cheddar_sleep_raw.xlsx" };
  },
  // 워치(건강 앱) 수면 기록 — 단계 구간 포함. 소리 측정과 비교용 참고 기록
  userReferenceSleep: (id, { days } = {}) =>
    request(`/admin/users/${id}/reference-sleep${qs({ days })}`),
  // 설문 응답 원본 — 기본은 완료분만, includeInProgress 로 진행 중도 포함.
  userSurveyResponses: (id, { includeInProgress } = {}) =>
    request(
      `/admin/users/${id}/survey-responses${qs({
        include_in_progress: includeInProgress ? "true" : undefined,
      })}`,
    ),

  // --- 분석(대시보드 차트) ---
  analyticsActivityWeekly: ({ from, to } = {}) =>
    request(`/admin/analytics/activity-weekly${qs({ from, to })}`),
  analyticsRecordFrequency: ({ breakdown, from, to } = {}) =>
    request(`/admin/analytics/record-frequency${qs({ breakdown, from, to })}`),
  analyticsPageTime: ({ from, to } = {}) =>
    request(`/admin/analytics/page-time${qs({ from, to })}`),
  analyticsUserFlow: ({ from, to } = {}) =>
    request(`/admin/analytics/user-flow${qs({ from, to })}`),

  // --- 위험 신호 ---
  safetyEvents: ({ status, risk } = {}) =>
    request(`/admin/safety-events${qs({ status, risk })}`),
  userSafetyEvents: (id) => request(`/admin/users/${id}/safety-events`),
  resolveSafetyEvent: (id, status) =>
    request(`/admin/safety-events/${id}`, {
      method: "PATCH",
      body: JSON.stringify({ status }),
    }),

  // --- 문의하기 ---
  // status: open(미처리) | resolved(처리완료) | all. 미지정 시 백엔드 기본 open.
  inquiries: ({ status } = {}) => request(`/admin/inquiries${qs({ status })}`),
  resolveInquiry: (id, isResolved) =>
    request(`/admin/inquiries/${id}`, {
      method: "PATCH",
      body: JSON.stringify({ is_resolved: isResolved }),
    }),

  // --- 초대코드 ---
  // 가입 차단용 코드. 목록은 최신 발급 순.
  inviteCodes: () => request("/admin/invite-codes"),
  // code 를 비우면 서버가 무작위로 만들어 준다.
  // maxUses null = 무제한, expiresAt null = 무기한.
  createInviteCode: ({ code, label, maxUses, expiresAt }) =>
    request("/admin/invite-codes", {
      method: "POST",
      body: JSON.stringify({
        code: code || null,
        label: label || null,
        max_uses: maxUses ?? null,
        expires_at: expiresAt || null,
      }),
    }),
  // 보낸 필드만 바뀐다 — 유출 시 { isActive: false } 만 보내면 즉시 차단.
  updateInviteCode: (id, changes) => {
    const body = {};
    if ("label" in changes) body.label = changes.label;
    if ("maxUses" in changes) body.max_uses = changes.maxUses;
    if ("expiresAt" in changes) body.expires_at = changes.expiresAt;
    if ("isActive" in changes) body.is_active = changes.isActive;
    return request(`/admin/invite-codes/${id}`, {
      method: "PATCH",
      body: JSON.stringify(body),
    });
  },

  // --- 현금 보상 신청 ---
  // status 미지정 시 전체. 응답: { items, total, counts: {pending,paid,rejected} }
  rewardClaims: ({ status } = {}) =>
    request(`/admin/reward-claims${qs({ status })}`),
  // 신청 처리 — status 는 "paid"(지급완료) 또는 "rejected"(반려).
  updateRewardClaim: (id, status, adminNote) =>
    request(`/admin/reward-claims/${id}`, {
      method: "PATCH",
      body: JSON.stringify({ status, admin_note: adminNote ?? null }),
    }),
};
