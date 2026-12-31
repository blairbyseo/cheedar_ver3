from datetime import date, datetime

from pydantic import BaseModel


class DashboardStats(BaseModel):
    """관리자 대시보드 상단 요약 카드용 숫자들."""

    total_users: int          # 전체 회원 수
    admin_count: int          # 그중 관리자 수
    today_meals: int          # 오늘(KST) 기록된 식단 수
    today_chat_messages: int  # 오늘(KST) 오간 채팅 메시지 수
    total_chat_messages: int  # 누적 채팅 메시지 수
    total_points_awarded: int  # 누적 적립 포인트 합 (point_history.amount 합)
    unresolved_safety_count: int  # 아직 처리 안 된 위험 신호 수
    # 건강 데이터 수신 현황 — '잘 들어오고 있나' 확인용. 수면 day = 일어난 날(KST 오늘 = 어젯밤).
    sleep_last_night_users: int   # 어젯밤 수면 기록이 들어온 회원 수
    sleep_users_7d: int           # 최근 7일 안에 수면 기록이 한 번이라도 있는 회원 수
    steps_today_users: int        # 오늘 걸음수가 올라온 회원 수
    steps_users_7d: int           # 최근 7일 안에 걸음수가 한 번이라도 있는 회원 수


class SafetyEventOut(BaseModel):
    """위험 신호 한 건 — 관리자 화면용. 회원 표시 정보를 함께 담는다."""

    id: int
    user_id: int            # 내부 PK (상세 화면 이동용)
    account_id: str         # 로그인 아이디(user.user_id)
    nickname: str | None
    risk_level: str         # low | medium | high | critical
    detected_category: str  # 예: survey_suicide_acute
    source: str             # survey | chat
    description: str | None
    status: str             # unresolved | reviewing | resolved
    is_resolved: bool
    created_at: datetime


class SafetyEventResolveRequest(BaseModel):
    """위험 신호 처리 상태 변경 요청."""

    status: str  # unresolved | reviewing | resolved


class AdminSurveyResponseItem(BaseModel):
    """회원의 설문 응답 1건 — 관리자 화면용(원본 답안 + 채점 결과 포함).

    answers/derived_flags 를 가공 없이 그대로 내려준다. 자살·섭식 같은 민감
    신호가 들어 있으므로 이 엔드포인트는 관리자(get_current_admin) 전용이다.
    """

    id: int
    schema_version: str        # 어떤 설문 버전에 응답했는지
    kind: str                  # onboarding | recurring
    status: str                # in_progress | completed | abandoned
    current_section: str | None
    answers: dict              # question_id → 응답 원본
    derived_flags: dict        # 채점으로 파생된 위험/프로파일 플래그
    started_at: datetime
    updated_at: datetime
    completed_at: datetime | None


class AdminUserListItem(BaseModel):
    """회원 목록 표의 한 줄."""

    id: int
    user_id: str
    nickname: str | None
    email: str | None
    xp: int
    cp: int
    is_admin: bool
    # 소속 기관 코드. 기관 없는(기존) 회원이면 None. 기관 계정에게는 내려 주지 않는다.
    site_code: str | None = None
    meal_count: int       # 이 회원이 기록한 총 식단 수
    chat_count: int       # 이 회원이 직접 보낸 채팅(user 발화) 수
    last_platform: str | None = None  # 마지막 접속 기기: ios | android | web
    last_active_at: datetime | None = None  # 최근 사용 시각
    last_sleep_day: date | None = None  # 최근 수면 기록의 기상일
    last_asleep_minutes: int | None = None  # 최근 수면 시간(분)
    last_steps_day: date | None = None  # 최근 걸음 기록일
    last_steps: int | None = None  # 최근 걸음수
    created_at: datetime

    class Config:
        from_attributes = True


class AdminUserListResponse(BaseModel):
    items: list[AdminUserListItem]
    total: int       # 검색 조건에 맞는 전체 회원 수 (페이지네이션용)
    page: int
    page_size: int


class AdminUserDetail(BaseModel):
    """회원 상세 화면 상단 프로필 + 집계."""

    id: int
    user_id: str
    nickname: str | None
    email: str | None
    profile_image_path: str | None
    age: int | None
    height_cm: float | None
    weight_kg: float | None
    xp: int
    cp: int
    is_admin: bool
    # 소속 기관 코드. 기관 없는(기존) 회원이면 None. 기관 계정에게는 내려 주지 않는다.
    site_code: str | None = None
    last_platform: str | None = None  # 마지막 접속 기기: ios | android | web
    last_active_at: datetime | None = None  # 최근 사용 시각
    # 워치 모니터링 시트에 나오는 연구 ID(app/services/research_id.py) — 시트 ↔ 회원 대응은 여기서만 본다
    research_id: str | None = None
    created_at: datetime
    # 집계값 — 탭별 데이터 양을 미리 보여주는 데 쓴다.
    meal_count: int
    chat_count: int
    points_total: int
    deleted_at: datetime | None = None  # 탈퇴(익명화)된 회원이면 그 시각

    class Config:
        from_attributes = True


# ── 초대코드 관리 ─────────────────────────────────────────────────────


class AdminInviteCodeItem(BaseModel):
    """관리자 화면의 초대코드 목록 한 줄."""

    id: int
    code: str
    label: str | None
    max_uses: int | None
    used_count: int
    # 남은 인원. 무제한 코드면 None.
    remaining: int | None
    expires_at: datetime | None
    is_active: bool
    created_at: datetime
    # 지금 이 코드로 가입할 수 있는지 (정원·기간·활성 상태를 모두 반영)
    usable: bool
    # 기관 초대코드면 그 기관 코드 — 이 코드로 가입한 회원이 그 기관 소속이 된다.
    site_code: str | None = None


class AdminInviteCodeCreateRequest(BaseModel):
    """초대코드 발급 요청.

    code 를 비우면 서버가 헷갈리는 글자(O/0, I/1/l)를 뺀 무작위 코드를 만든다.
    max_uses 를 비우면 무제한, expires_at 을 비우면 무기한이다.
    """

    code: str | None = None
    label: str | None = None
    max_uses: int | None = None
    expires_at: datetime | None = None
    # 슈퍼 전용: 기관 코드를 주면 기관 초대코드가 된다.
    site_code: str | None = None


class AdminInviteCodeUpdateRequest(BaseModel):
    """초대코드 수정 — 보낸 필드만 바뀐다.

    유출된 코드를 급히 막을 때는 is_active=false 만 보내면 된다.
    이미 그 코드로 가입한 사용자는 영향을 받지 않는다.
    """

    label: str | None = None
    max_uses: int | None = None
    expires_at: datetime | None = None
    is_active: bool | None = None


class AdminHealthDay(BaseModel):
    """회원 건강 데이터 하루치 — 기록이 없는 날도 빈 값으로 한 줄(빠진 날이 보이도록)."""

    day: date
    steps: int | None = None
    steps_source: str | None = None       # phone_sensor | health_connect | healthkit
    watch_steps: int | None = None        # 워치 등 건강 앱 걸음수(참고 기록) — 없으면 None
    asleep_minutes: int | None = None
    bed_start: datetime | None = None     # 잠든 시각
    wake_end: datetime | None = None      # 일어난 시각
    sleep_source: str | None = None       # phone_mic | health_connect | healthkit
    sleep_updated_at: datetime | None = None
    # 회원 응답(2026-12-17): "edited"(시각을 고침) | "confirmed"("맞아요") | None(답 없음)
    # 고친 밤이면 위 잔 시간·시각은 회원 값이고, 앱이 잰 원래 값은 아래 app_* 에 있다
    sleep_check: str | None = None
    app_asleep_minutes: int | None = None
    app_bed_start: datetime | None = None
    app_wake_end: datetime | None = None
    # 소리 수면 측정 추가 지표(앱 1.0.18+, 추정값) — 없으면 None
    deep_minutes: int | None = None
    light_minutes: int | None = None
    rem_minutes: int | None = None
    awake_minutes: int | None = None
    awakenings: int | None = None
    sleep_efficiency: int | None = None
    breathing_rate: float | None = None
    breathing_detected_pct: int | None = None
    apnea_count: int | None = None
    hypopnea_count: int | None = None


class AdminUserHealth(BaseModel):
    """특정 회원의 최근 N일 걸음수·수면 + 요약."""

    days: list[AdminHealthDay]            # 최신 날짜부터
    steps_days: int                       # 걸음 기록이 있는 날 수
    sleep_days: int                       # 수면 기록이 있는 날 수
    avg_steps: int | None = None
    avg_asleep_minutes: int | None = None
    last_synced_at: datetime | None = None  # 걸음·수면 중 가장 최근 업로드 시각


class AdminReferenceSleepSession(BaseModel):
    """워치 등 건강 앱이 기록한 수면 한 번(단계 구간 포함) — 소리 측정과 비교용 참고 기록.

    관리자 화면에서만 본다. 단계별 분은 stages 를 더한 값(단계 정보가 없으면 모두 0).
    """

    id: int
    day: date                              # 일어난 날짜
    start_at: datetime
    end_at: datetime
    source: str
    source_name: str | None = None         # 기록을 쓴 앱
    device_type: str | None = None         # watch | phone | ring …
    asleep_minutes: int                    # 깸·누워만 있던 시간을 뺀 잔 시간
    awake_minutes: int
    light_minutes: int
    deep_minutes: int
    rem_minutes: int
    has_stages: bool                       # 얕은/깊은/렘 구분이 있는 기록인지
    # [{"s": 시작(기록 시작부터 초), "e": 끝, "st": awake|light|deep|rem|asleep|inBed}]
    stages: list[dict]
    updated_at: datetime | None = None


class AdminReferenceSleep(BaseModel):
    sessions: list[AdminReferenceSleepSession]   # 최신 기록부터


class AdminHealthDailyRow(BaseModel):
    """건강 데이터 수집 현황 — 하루치 집계 (출처별 회원 수 포함)."""

    day: date
    steps_users: int
    steps_by_source: dict[str, int]       # {"phone_sensor": 12, "health_connect": 3}
    avg_steps: int | None = None
    sleep_users: int
    sleep_by_source: dict[str, int]       # {"phone_mic": 8, "health_connect": 2}
    avg_asleep_minutes: int | None = None
    odd_sleep_count: int                  # 3시간 미만·12시간 초과 수면 기록 수
    # 소리 수면 측정 추가 지표 — 그날 지표가 있는 기록(detail_users)만으로 평균
    sleep_detail_users: int = 0
    avg_sleep_efficiency: int | None = None
    avg_deep_minutes: int | None = None
    avg_light_minutes: int | None = None
    avg_rem_minutes: int | None = None
    avg_awake_minutes: int | None = None
    avg_awakenings: float | None = None
    avg_breathing_rate: float | None = None
    avg_breathing_detected_pct: int | None = None
    apnea_total: int = 0
    hypopnea_total: int = 0
    watch_users: int = 0                  # 그날 워치 수면 기록이 들어온 회원 수(참고 기록)
    watch_steps_users: int = 0            # 그날 건강 앱 걸음수(참고 기록)가 들어온 회원 수


class AdminHealthUserRow(BaseModel):
    """건강 데이터를 한 번이라도 보낸 회원별 수집 상태."""

    id: int
    user_id: str
    nickname: str | None = None
    last_steps_day: date | None = None
    last_steps_source: str | None = None
    steps_days_7d: int = 0
    last_sleep_day: date | None = None
    last_sleep_source: str | None = None
    sleep_days_7d: int = 0
    last_synced_at: datetime | None = None
    # 최근 걸음 값 / 최근 밤 수면 값 (수면 탭 회원별 표)
    last_steps: int | None = None
    last_asleep_minutes: int | None = None
    last_bed_start: datetime | None = None
    last_wake_end: datetime | None = None
    last_sleep_efficiency: int | None = None
    last_deep_minutes: int | None = None
    last_light_minutes: int | None = None
    last_rem_minutes: int | None = None
    last_awake_minutes: int | None = None
    last_awakenings: int | None = None
    last_breathing_rate: float | None = None
    last_breathing_detected_pct: int | None = None
    last_apnea_count: int | None = None
    last_hypopnea_count: int | None = None


class AdminSleepCompareRow(BaseModel):
    """같은 밤(회원·일어난 날)의 폰 마이크 측정과 워치 기록을 나란히 — 수면 탭 비교 표 한 줄.

    워치 기록이 있는 밤만 나온다. 그날 워치 기록이 여럿이면(낮잠 등) 가장 오래 잔 것 하나.
    phone_* 는 그날 폰 마이크(phone_mic) 기록이 없으면 None.
    """

    id: int                               # 회원 PK (상세 화면 이동용)
    user_id: str
    nickname: str | None = None
    day: date
    device_type: str | None = None
    watch_asleep_minutes: int
    watch_start_at: datetime
    watch_end_at: datetime
    watch_has_stages: bool
    watch_deep_minutes: int
    watch_light_minutes: int
    watch_rem_minutes: int
    watch_awake_minutes: int
    phone_asleep_minutes: int | None = None
    phone_bed_start: datetime | None = None
    phone_wake_end: datetime | None = None
    phone_deep_minutes: int | None = None
    phone_light_minutes: int | None = None
    phone_rem_minutes: int | None = None
    phone_awake_minutes: int | None = None


class AdminStepsCompareRow(BaseModel):
    """같은 날(회원·날짜)의 휴대폰 센서 걸음수와 건강 앱(워치 포함) 걸음수 — 걸음수 탭 비교 표 한 줄.

    건강 앱 기록이 있는 날만 나온다. phone_steps 는 그날 휴대폰 걸음 기록이 없으면 None.
    """

    id: int                               # 회원 PK (상세 화면 이동용)
    user_id: str
    nickname: str | None = None
    day: date
    watch_source: str                     # health_connect | healthkit
    watch_steps: int
    phone_steps: int | None = None
    phone_source: str | None = None


class AdminHealthOverview(BaseModel):
    today: date                           # KST 오늘 — 프론트가 '며칠째 끊김' 계산할 기준
    daily: list[AdminHealthDailyRow]      # 최신 날짜부터
    users: list[AdminHealthUserRow]       # 가장 오래 끊긴 회원부터
    # 워치 기록이 있는 밤 — 최신 날짜부터. 폰 마이크 측정이 잘 되는지 견주어 보는 용도
    sleep_compare: list[AdminSleepCompareRow] = []
    # 건강 앱 걸음수가 있는 날 — 최신 날짜부터. 휴대폰 센서 걸음수와 견주어 보는 용도
    steps_compare: list[AdminStepsCompareRow] = []


class AdminMotivationCheckItem(BaseModel):
    """동기 점검 1회 응답."""

    id: int
    importance: int                       # 0~10
    confidence: int                       # 0~10
    weight_kg: float | None = None
    created_at: datetime

    class Config:
        from_attributes = True


class AdminMotivationBaseline(BaseModel):
    """첫 사전설문 때 답한 중요도·자신감(B-2-1·B-2-2)·몸무게(B-1) — 변화의 출발점."""

    importance: int | None = None
    confidence: int | None = None
    weight_kg: float | None = None
    answered_at: datetime | None = None


class AdminMotivationHistory(BaseModel):
    survey_completed: bool                # False 면 동기 점검 창이 뜨지 않는다
    eating_high_risk: bool                # True 면 몸무게 칸을 숨긴다
    next_due_at: datetime | None = None   # 다음에 창이 뜰 수 있는 시각(이후 첫 앱 실행 때)
    baseline: AdminMotivationBaseline | None = None
    checks: list[AdminMotivationCheckItem]  # 최신순


# -- 기관 분리 --------------------------------------------------------------

class AdminSiteBrief(BaseModel):
    code: str
    name: str


class AdminScopeOut(BaseModel):
    """로그인한 관리자 계정의 종류와 범위 — 관리자 화면이 메뉴를 가르는 데 쓴다."""

    kind: str  # site | staff | super
    # 기관 계정이면 자기 기관. 운영팀·슈퍼면 None.
    site: AdminSiteBrief | None = None
    # 운영팀·슈퍼가 "함께 보기"로 고를 수 있는 기관들. 기관 계정에게는 빈 목록.
    sites: list[AdminSiteBrief] = []
    # '현금 보상 신청' 메뉴를 보일지. 기관 계정은 현금 보상 노출 스위치가 켜져 있을 때만 참.
    show_reward_claims: bool


class AdminSiteItem(BaseModel):
    code: str
    name: str
    member_count: int
    admin_accounts: list[str]  # 이 기관 관리자 계정의 아이디
    invite_codes: list[str]  # 이 기관 초대코드
    alert_emails: list[str]  # 위험 신호 알림을 받을 메일. 비어 있으면 메일이 가지 않는다
    created_at: datetime


class AdminSiteCreateRequest(BaseModel):
    code: str
    name: str


class AdminNoSiteOut(BaseModel):
    """기관 없는 회원 — 기관 관리 화면의 첫 줄."""

    member_count: int
    alert_emails: list[str]


class AdminAlertEmailsRequest(BaseModel):
    alert_emails: list[str]


class AdminSiteUpdateRequest(BaseModel):
    """보내지 않은 칸은 그대로 둔다."""

    name: str | None = None
    alert_emails: list[str] | None = None


class AdminSiteMemberRequest(BaseModel):
    # 옮길 기관 코드. None 이면 기관에서 뗀다(기존 회원으로 돌아간다).
    site_code: str | None = None


class AdminSiteMemberOut(BaseModel):
    id: int
    user_id: str
    site_code: str | None
