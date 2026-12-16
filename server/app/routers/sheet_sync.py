"""구글시트 '체다 사용자 데이터' 자동 동기화용 읽기 전용 주소.

시트에 붙인 Apps Script(docs/google_sheet_sync.gs)가 10분마다 호출해 세 시트를 덮어쓴다.
- 참여율: 아이디 · 닉네임 · XP (높은 순)
- 건강 데이터: 걸음·수면 요약 (건강 기록이 있는 회원만, 출처 열은 넣지 않음)
- 수면 기록: 하룻밤 = 한 줄, 지난 밤 전부 (DB 에 쌓인 것을 매번 통째로 다시 씀)
- 시트4(수면 30초 기록): 30초 = 한 줄, 누적. 바뀐 밤만 주고받는다(/sleep-raw, 2026-12-16)

보안: 관리자 로그인 대신 비밀 토큰(X-Sync-Token)으로 연다. 토큰은 시트 편집자에게 보일 수
있으므로, 이 주소는 **시트에 이미 보이는 값만** 돌려준다(이메일·채팅·설문 등은 절대 넣지 않는다).
"""

import secrets
from datetime import date as DateType
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Header, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import Text, cast, select, tuple_
from sqlalchemy.orm import Session, undefer

from app.core.config import get_settings
from app.core.database import get_db
from app.models.daily_sleep import DailySleep
from app.models.daily_steps import DailySteps
from app.models.sleep_empty_night import SleepEmptyNight
from app.models.user import User

router = APIRouter(prefix="/api/sheet-sync", tags=["sheet-sync"])

KST = timezone(timedelta(hours=9))
HEALTH_DAYS = 180
SLEEP_ODD_SHORT_MIN = 180  # 3시간 미만
SLEEP_ODD_LONG_MIN = 720  # 12시간 초과

PARTICIPATION_HEADER = ["아이디", "닉네임 (카카오아이디)", "XP (참여율 높은 순)"]
# 건강 기록이 있는 회원이 한 명도 없을 때 시트에 남길 머리글
_EMPTY_HEALTH_HEADER = ["아이디", "닉네임", "건강 기록 없음"]

SLEEP_LOG_HEADER = [
    "기상일",
    "아이디",
    "닉네임",
    "수면시간(분)",
    "수면시간",
    "잠든 시각",
    "일어난 시각",
    "깊은 수면(분)",
    "얕은 수면(분)",
    "렘수면(분, 추정)",
    "수면 중 깬 시간(분)",
    "수면 중 깬 횟수",
    "수면 효율(%)",
    "수면 중 호흡수(회/분)",
    "수면 중 숨 감지 비율(%)",
    "수면 무호흡 의심(회)",
    "수면 저호흡 의심(회)",
    "업로드 시각",
]


def _check_token(token: str | None) -> None:
    expected = get_settings().sheet_sync_token
    if not expected:
        # 꺼져 있으면 주소가 없는 것처럼
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not Found")
    if not token or not secrets.compare_digest(token, expected):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid sync token")


def _fmt_minutes(minutes: float | None) -> str:
    if minutes is None:
        return ""
    m = round(minutes)
    return f"{m // 60}시간 {m % 60}분"


def _fmt_dt(value: datetime | None) -> str:
    if value is None:
        return ""
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(KST).strftime("%Y-%m-%d %H:%M")


def _avg(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def _avg_clock(times: list[datetime], pivot_hour: int) -> str:
    """시각(KST)의 평균 — 자정을 넘나드는 잠든 시각을 위해 pivot_hour 를 하루의 시작으로 본다.

    예) pivot 12시: 23:00 과 01:00 의 평균은 00:00 (12:00 기준 660분·780분 → 720분).
    """
    if not times:
        return ""
    offsets = []
    for t in times:
        if t.tzinfo is None:
            t = t.replace(tzinfo=timezone.utc)
        k = t.astimezone(KST)
        offsets.append(((k.hour - pivot_hour) % 24) * 60 + k.minute)
    mean = round(sum(offsets) / len(offsets))
    total = (mean + pivot_hour * 60) % (24 * 60)
    return f"{total // 60:02d}:{total % 60:02d}"


def _v(row, field: str):
    """행의 값 그대로, 행이 없거나 값이 NULL 이면 빈칸."""
    value = getattr(row, field, None) if row is not None else None
    return "" if value is None else value


def _round(v: float | None) -> int | str:
    return round(v) if v is not None else ""


@router.get("")
def sheet_sync(
    x_sync_token: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> dict:
    _check_token(x_sync_token)

    today = datetime.now(KST).date()
    start = today - timedelta(days=HEALTH_DAYS - 1)
    d7 = today - timedelta(days=6)
    d30 = today - timedelta(days=29)

    users = db.execute(
        select(User)
        .where(User.deleted_at.is_(None))
        .order_by(User.xp.desc(), User.id.asc())
    ).scalars().all()
    by_id = {u.id: u for u in users}

    participation = [PARTICIPATION_HEADER] + [
        [u.user_id, u.nickname or "", u.xp] for u in users
    ]

    steps: dict[int, list[DailySteps]] = {}
    for r in db.execute(
        select(DailySteps).where(DailySteps.day >= start, DailySteps.day <= today)
    ).scalars():
        if r.user_id in by_id:
            steps.setdefault(r.user_id, []).append(r)
    sleep: dict[int, list[DailySleep]] = {}
    for r in db.execute(
        select(DailySleep).where(DailySleep.day >= start, DailySleep.day <= today)
    ).scalars():
        if r.user_id in by_id:
            sleep.setdefault(r.user_id, []).append(r)

    def _latest_day(uid: int) -> DateType:
        days = [r.day for r in steps.get(uid, []) + sleep.get(uid, [])]
        return max(days) if days else DateType.min

    health_header: list[str] = []
    health_rows = []
    for uid in sorted(set(steps) | set(sleep), key=lambda i: (_latest_day(i), -i), reverse=True):
        u = by_id[uid]
        st = sorted(steps.get(uid, []), key=lambda r: r.day, reverse=True)
        sl = sorted(sleep.get(uid, []), key=lambda r: r.day, reverse=True)
        st_last = st[0] if st else None
        sl_last = sl[0] if sl else None
        st7 = [r.steps for r in st if r.day >= d7]
        st30 = [r.steps for r in st if r.day >= d30]
        sl7 = [r.asleep_minutes for r in sl if r.day >= d7]
        sl30 = [r for r in sl if r.day >= d30]
        avg_sleep_all = _avg([r.asleep_minutes for r in sl])
        odd = sum(
            1
            for r in sl
            if r.asleep_minutes < SLEEP_ODD_SHORT_MIN or r.asleep_minutes > SLEEP_ODD_LONG_MIN
        )
        uploaded = [r.updated_at for r in st + sl if r.updated_at]

        # (머리글, 값) 쌍 — 걸음 열끼리, 수면 열끼리 모아 둔다(시트에서 머리글 색으로 구분).
        cols = [
            ("아이디", u.user_id),
            ("닉네임", u.nickname or ""),
            # 걸음
            ("최근 걸음 기록일", st_last.day.isoformat() if st_last else ""),
            ("최근 걸음수", st_last.steps if st_last else ""),
            ("최근 7일 평균 걸음수", _round(_avg(st7))),
            ("최근 30일 평균 걸음수", _round(_avg(st30))),
            ("평균 걸음수(180일)", _round(_avg([r.steps for r in st]))),
            ("최근 7일 걸음 기록일수", len(st7)),
            ("걸음 기록일수(180일)", len(st)),
            # 수면 (최근 = 기상일이 가장 늦은 하룻밤)
            ("최근 수면 기록일(기상일)", sl_last.day.isoformat() if sl_last else ""),
            ("수면시간(분)", sl_last.asleep_minutes if sl_last else ""),
            ("수면시간", _fmt_minutes(sl_last.asleep_minutes) if sl_last else ""),
            ("잠든 시각", _fmt_dt(sl_last.bed_start) if sl_last else ""),
            ("일어난 시각", _fmt_dt(sl_last.wake_end) if sl_last else ""),
            # 최근 밤 추가 지표 — 소리 수면 측정(앱 versionCode 19+)만 값이 있음, 추정값
            ("깊은 수면(분)", _v(sl_last, "deep_minutes")),
            ("얕은 수면(분)", _v(sl_last, "light_minutes")),
            ("렘수면(분, 추정)", _v(sl_last, "rem_minutes")),
            ("수면 중 깬 시간(분)", _v(sl_last, "awake_minutes")),
            ("수면 중 깬 횟수", _v(sl_last, "awakenings")),
            ("수면 효율(%)", _v(sl_last, "sleep_efficiency")),
            ("수면 중 호흡수(회/분)", _v(sl_last, "breathing_rate")),
            ("수면 중 숨 감지 비율(%)", _v(sl_last, "breathing_detected_pct")),
            ("수면 무호흡 의심(회)", _v(sl_last, "apnea_count")),
            ("수면 저호흡 의심(회)", _v(sl_last, "hypopnea_count")),
            ("최근 7일 평균 수면시간", _fmt_minutes(_avg(sl7))),
            ("최근 30일 평균 수면시간", _fmt_minutes(_avg([r.asleep_minutes for r in sl30]))),
            ("평균 수면시간(분, 180일)", _round(avg_sleep_all)),
            ("평균 수면시간(180일)", _fmt_minutes(avg_sleep_all)),
            ("평균 잠든 시각(30일)", _avg_clock([r.bed_start for r in sl30 if r.bed_start], pivot_hour=12)),
            ("평균 일어난 시각(30일)", _avg_clock([r.wake_end for r in sl30 if r.wake_end], pivot_hour=0)),
            ("최근 7일 수면 기록일수", len(sl7)),
            ("수면 기록일수(180일)", len(sl)),
            ("이상 수면 기록 수(180일, 3시간 미만·12시간 초과)", odd),
            # 공통
            ("마지막 건강정보 업로드", _fmt_dt(max(uploaded)) if uploaded else ""),
        ]
        health_header = [name for name, _ in cols]
        health_rows.append([value for _, value in cols])

    # 수면 기록(누적) — 하룻밤 = 한 줄. '건강 데이터' 시트는 회원당 가장 최근 밤만 보여 주므로
    # 지난 밤들은 여기서 본다. 기간 제한 없이 전부(기상일 최신순).
    sleep_log = [SLEEP_LOG_HEADER]
    for r in db.execute(
        select(DailySleep).order_by(DailySleep.day.desc(), DailySleep.user_id.asc())
    ).scalars():
        u = by_id.get(r.user_id)
        if u is None:  # 탈퇴 회원
            continue
        sleep_log.append(
            [
                r.day.isoformat(),
                u.user_id,
                u.nickname or "",
                r.asleep_minutes,
                _fmt_minutes(r.asleep_minutes),
                _fmt_dt(r.bed_start),
                _fmt_dt(r.wake_end),
                _v(r, "deep_minutes"),
                _v(r, "light_minutes"),
                _v(r, "rem_minutes"),
                _v(r, "awake_minutes"),
                _v(r, "awakenings"),
                _v(r, "sleep_efficiency"),
                _v(r, "breathing_rate"),
                _v(r, "breathing_detected_pct"),
                _v(r, "apnea_count"),
                _v(r, "hypopnea_count"),
                _fmt_dt(r.updated_at),
            ]
        )

    return {
        "updated_at": datetime.now(KST).strftime("%Y-%m-%d %H:%M"),
        "participation": participation,
        "health": [health_header or _EMPTY_HEALTH_HEADER] + health_rows,
        "sleep_log": sleep_log,
    }


# -- 시트4: 수면 30초 기록 (누적) ---------------------------------------------------
# 시트가 매번 20만 줄을 다시 받지 않게, 목록(밤마다 버전)을 먼저 보고 바뀐 밤만 받아 간다.
# 밤 하나 = (아이디, 일어난 날). 결과가 없는 밤의 기록도 같은 날로 합친다.
# 관리자 엑셀과 같은 항목 — 소리·숨 항목과 폰 집은 순간은 넣지 않는다(사용자 결정).

SLEEP_RAW_HEADER = [
    "아이디",
    "날짜(일어난 날)",
    "시각(30초 칸의 끝)",
    "그 순간의 판정",
    "밝기(럭스)",
    "움직임 평균(mm/s²)",
    "움직임 최대(mm/s²)",
    "폰 자세(+100 화면 위, -100 엎음)",
]
SLEEP_RAW_MAX_NIGHTS = 40  # 한 번에 받아 갈 수 있는 밤 수
_PHASES = {-1: "화면 켜짐(안 잼)", 0: "깸", 1: "얕은 잠", 2: "깊은 잠", 3: "렘"}


def _raw_nights(db: Session, pairs: list[tuple[int, DateType]] | None = None, with_series: bool = False):
    """(user_id, day) → [기록 행…]. 탈퇴 회원·30초 기록이 없는 밤은 뺀다."""
    out: dict[tuple[int, DateType], list] = {}
    for model in (DailySleep, SleepEmptyNight):
        stmt = (
            select(model)
            .join(User, User.id == model.user_id)
            .where(
                User.deleted_at.is_(None),
                model.sensor_series.is_not(None),
                # JSON 안의 null 로 저장된 밤(예전 앱)도 기록이 없는 밤이다
                cast(model.sensor_series, Text) != "null",
            )
        )
        if with_series:
            stmt = stmt.options(undefer(model.sensor_series))
        if pairs is not None:
            stmt = stmt.where(tuple_(model.user_id, model.day).in_(pairs))
        for row in db.execute(stmt).scalars():
            out.setdefault((row.user_id, row.day), []).append(row)
    return out


def _utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _version(rows) -> str:
    return max(_utc(r.updated_at) for r in rows).isoformat()


class SleepRawNight(BaseModel):
    uid: int
    day: DateType


class SleepRawRequest(BaseModel):
    nights: list[SleepRawNight] = Field(min_length=1, max_length=SLEEP_RAW_MAX_NIGHTS)


@router.get("/sleep-raw")
def sleep_raw_list(
    x_sync_token: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> dict:
    """시트4 에 있어야 할 밤 목록과 버전. 시트는 버전이 바뀐 밤만 지우고 다시 받는다."""
    _check_token(x_sync_token)
    users = {u.id: u.user_id for u in db.execute(select(User).where(User.deleted_at.is_(None))).scalars()}
    nights = [
        {"key": f"{users[uid]}|{day.isoformat()}", "uid": uid, "day": day.isoformat(), "ver": _version(rows)}
        for (uid, day), rows in sorted(_raw_nights(db).items(), key=lambda kv: (kv[0][1], kv[0][0]))
    ]
    return {"header": SLEEP_RAW_HEADER, "nights": nights}


@router.post("/sleep-raw")
def sleep_raw_rows(
    body: SleepRawRequest,
    x_sync_token: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> dict:
    """요청한 밤들의 30초 기록 행. 시각은 한국 시간."""
    _check_token(x_sync_token)
    pairs = list({(n.uid, n.day) for n in body.nights})
    found = _raw_nights(db, pairs, with_series=True)
    users = {u.id: u.user_id for u in db.execute(select(User).where(User.id.in_([p[0] for p in pairs]))).scalars()}
    out = []
    for n in body.nights:
        rows = found.get((n.uid, n.day))
        if not rows:  # 그사이 지워진 밤(탈퇴 등) — 시트가 목록에서 뺀다
            continue
        label = users[n.uid]
        epochs = []
        for r in rows:
            series = r.sensor_series
            if not isinstance(series, dict) or not series.get("t"):
                continue
            start = series["start_ms"]
            # 예전 형식(v1)에는 움직임 최대·폰 자세가 없다 → 빈칸
            cols = [series.get(k) or [] for k in ("lux", "move", "peak", "face")]
            phases = series.get("phase") or []
            for i, t in enumerate(series["t"]):
                ms = start + t * 1000
                epochs.append(
                    (
                        ms,
                        [
                            label,
                            n.day.isoformat(),
                            datetime.fromtimestamp(ms / 1000, KST).strftime("%Y-%m-%d %H:%M:%S"),
                            _PHASES.get(phases[i], "") if i < len(phases) else "",
                        ]
                        + ["" if i >= len(c) or c[i] is None else c[i] for c in cols],
                    )
                )
        epochs.sort(key=lambda e: e[0])
        out.append(
            {
                "key": f"{label}|{n.day.isoformat()}",
                "ver": _version(rows),
                "rows": [row for _, row in epochs],
            }
        )
    return {"nights": out}
