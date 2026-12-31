"""워치 수면 모니터링 구글시트용 읽기 전용 주소 — GET /api/sheet-sync/wearable.

워치 기록(sleep_reference_sessions · step_reference_days)이 참여자별로 잘 들어오는지 매일 보기 위한 것.
관리자 화면(/admin/health)은 그대로 두고, 같은 기록을 **연구 ID 로만** 시트에 내보낸다
(2026-12-31 사용자 결정 — 관리자 화면과 시트 둘 다).

운영팀의 '체다 사용자 데이터' 시트(/api/sheet-sync)와는 따로 둔다.
- 토큰이 따로다(SHEET_SYNC_WEARABLE_TOKEN). 비어 있으면 이 주소만 꺼진다(404).
- 시트도 따로 만든다 — 연구진만 공유한다.

시트에 나가는 것과 안 나가는 것
- 사람은 연구 ID(app/services/research_id.py, 서버 비밀값으로 만든 HMAC)로만 적는다.
  아이디·닉네임·이메일·users.id 는 넣지 않는다. 연구 ID ↔ 회원 대응은 관리자 회원 상세 화면에서만 본다.
- 기기가 보낸 글자(source_name·device_type)는 정해진 모양만 내보낸다 — '='로 시작하는 값이
  시트에서 수식으로 실행되지 않게(수식 주입 방지).
- 단계 구간 원본(stages JSON)은 넣지 않는다. 단계별 분 합계만.
- 기관 회원과 탈퇴 회원은 넣지 않는다(운영팀 시트와 같은 규칙).

표 세 개, 매번 통째로 다시 쓴다(워치 기록은 하루 한 사람 한두 줄이라 작다).
- participants: 한 사람 = 한 줄. 마지막 워치 기록, 끊긴 일수, 상태(정상·확인 필요·끊김)
- nights: 워치 수면 기록 하나 = 한 줄. 같은 날 휴대폰 측정이 있는지
- daily: 최근 30일, 하루 = 한 줄
"""

import re
import secrets
from datetime import date as DateType
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Header, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.core.scope import no_site_clause
from app.models.daily_sleep import DailySleep
from app.models.sleep_reference import SleepReferenceSession
from app.models.step_reference import StepReferenceDay
from app.models.user import User
from app.services.research_id import research_id
from app.services.sleep_reference_totals import reference_totals

router = APIRouter(prefix="/api/sheet-sync", tags=["sheet-sync"])

KST = timezone(timedelta(hours=9))
DAILY_DAYS = 30
# 마지막 워치 수면 기록이 오늘로부터 며칠 전인가 → 상태
CHECK_AFTER_DAYS = 2  # 이 이상이면 '확인 필요'
LOST_AFTER_DAYS = 7  # 이 이상이면 '끊김' (앱은 열 때 지난 7일만 다시 읽는다)

PARTICIPANTS_HEADER = [
    "연구 ID",
    "기기",
    "워치 기록 출처",
    "상태",
    "마지막 워치 수면 기록일",
    "끊긴 일수",
    "최근 7일 워치 수면 밤 수",
    "최근 7일 같은 밤 폰 측정 수",
    "단계 있는 기록 비율(%)",
    "워치 수면 기록 수(전체)",
    "첫 워치 수면 기록일",
    "마지막 워치 걸음 기록일",
    "마지막 업로드",
]
NIGHTS_HEADER = [
    "기상일",
    "연구 ID",
    "워치 기록 출처",
    "기기 종류",
    "잠든 시각",
    "일어난 시각",
    "워치 수면시간(분)",
    "깊은 수면(분)",
    "얕은 수면(분)",
    "렘수면(분)",
    "깬 시간(분)",
    "단계 있음",
    "같은 밤 폰 측정",
    "폰 수면시간(분)",
    "업로드 시각",
]
DAILY_HEADER = [
    "날짜(기상일)",
    "워치 수면 기록이 온 사람 수",
    "폰·워치 같은 밤 수",
    "단계 없는 기록 수",
    "워치 걸음 기록이 온 사람 수",
]

# Health Connect / HealthKit 이 알려 주는 기록 앱 이름 → 사람이 읽는 이름
_SOURCE_NAMES = {
    "com.sec.android.app.shealth": "삼성 헬스",
    "com.google.android.apps.fitness": "구글 피트",
    "com.fitbit.FitbitMobile": "핏빗",
    "com.garmin.android.apps.connectmobile": "가민",
    "com.ouraring.oura": "오우라",
}
_PLATFORMS = {"android": "안드로이드", "ios": "아이폰"}


def _check_token(token: str | None) -> None:
    expected = get_settings().sheet_sync_wearable_token
    if not expected:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not Found")
    if not token or not secrets.compare_digest(token, expected):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid sync token")


_DEVICE_TYPES = {"watch", "phone", "ring", "scale", "chest_strap", "fitness_band", "head_mounted", "unknown"}
_PACKAGE_RE = re.compile(r"^[A-Za-z][A-Za-z0-9._-]{0,127}$")


def _source(name: str | None) -> str:
    """기록 앱 이름. 아는 앱은 한글 이름, 모르는 앱은 패키지 모양일 때만 그대로, 나머지는 '기타'."""
    if not name:
        return ""
    if name in _SOURCE_NAMES:
        return _SOURCE_NAMES[name]
    if name.startswith("com.apple."):
        return "애플 건강"
    return name if _PACKAGE_RE.match(name) else "기타"


def _device(kind: str | None) -> str:
    if not kind:
        return ""
    return kind if kind in _DEVICE_TYPES else "기타"


def _fmt_dt(value: datetime | None) -> str:
    """KST 'YYYY-MM-DD HH:MM'. 기기가 보낸 이상한 시각 하나로 표 전체가 깨지지 않게, 못 바꾸면 빈칸."""
    if value is None:
        return ""
    try:
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(KST).strftime("%Y-%m-%d %H:%M")
    except (OverflowError, ValueError, OSError):
        return ""


def _status(gap: int | None) -> str:
    if gap is None:
        return "수면 기록 없음"
    if gap >= LOST_AFTER_DAYS:
        return "끊김"
    if gap >= CHECK_AFTER_DAYS:
        return "확인 필요"
    return "정상"


@router.get("/wearable")
def sheet_sync_wearable(
    x_sync_token: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> dict:
    _check_token(x_sync_token)

    today = datetime.now(KST).date()
    d7 = today - timedelta(days=6)
    daily_start = today - timedelta(days=DAILY_DAYS - 1)

    users = {
        u.id: u
        for u in db.execute(
            select(User).where(User.deleted_at.is_(None), no_site_clause())
        ).scalars()
    }

    sessions = [
        r
        for r in db.execute(
            select(SleepReferenceSession).order_by(
                SleepReferenceSession.day.desc(), SleepReferenceSession.user_id.asc(),
                SleepReferenceSession.start_at.asc(),
            )
        ).scalars()
        if r.user_id in users
    ]
    steps = [
        r for r in db.execute(select(StepReferenceDay)).scalars() if r.user_id in users
    ]
    watch_users = {r.user_id for r in sessions} | {r.user_id for r in steps}

    # 같은 사람·같은 기상일의 휴대폰 측정(daily_sleep) — 폰·워치 짝 맞추기
    phone: dict[tuple[int, DateType], int] = {}
    if sessions:
        first_day = min(r.day for r in sessions)
        for uid, day, minutes in db.execute(
            select(DailySleep.user_id, DailySleep.day, DailySleep.asleep_minutes).where(
                DailySleep.day >= first_day, DailySleep.user_id.in_(watch_users)
            )
        ):
            phone[(uid, day)] = minutes

    def _safe_totals(r: SleepReferenceSession) -> dict:
        try:
            return reference_totals(r)
        except (KeyError, TypeError, ValueError, OverflowError):
            # 단계 목록 모양이 깨진 기록 — 그 줄만 0으로
            return {"asleep_minutes": 0, "awake_minutes": 0, "light_minutes": 0,
                    "deep_minutes": 0, "rem_minutes": 0, "has_stages": False}

    totals = {r.id: _safe_totals(r) for r in sessions}

    # ── 밤별
    nights = [NIGHTS_HEADER]
    for r in sessions:
        t = totals[r.id]
        has_phone = (r.user_id, r.day) in phone
        nights.append(
            [
                r.day.isoformat(),
                research_id(r.user_id),
                _source(r.source_name),
                _device(r.device_type),
                _fmt_dt(r.start_at),
                _fmt_dt(r.end_at),
                t["asleep_minutes"],
                t["deep_minutes"],
                t["light_minutes"],
                t["rem_minutes"],
                t["awake_minutes"],
                "예" if t["has_stages"] else "아니요",
                "예" if has_phone else "아니요",
                phone[(r.user_id, r.day)] if has_phone else "",
                _fmt_dt(r.updated_at),
            ]
        )

    # ── 참여자별
    by_user: dict[int, list[SleepReferenceSession]] = {}
    for r in sessions:
        by_user.setdefault(r.user_id, []).append(r)
    steps_last: dict[int, DateType] = {}
    for r in steps:
        if r.user_id not in steps_last or r.day > steps_last[r.user_id]:
            steps_last[r.user_id] = r.day
    uploads: dict[int, datetime] = {}
    for r in [*sessions, *steps]:
        if r.updated_at is None:
            continue
        cur = uploads.get(r.user_id)
        ts = r.updated_at if r.updated_at.tzinfo else r.updated_at.replace(tzinfo=timezone.utc)
        if cur is None or ts > cur:
            uploads[r.user_id] = ts

    rows = []
    for uid in watch_users:
        sl = by_user.get(uid, [])
        days = sorted({r.day for r in sl})
        last = days[-1] if days else None
        gap = (today - last).days if last else None
        days7 = [d for d in days if d >= d7]
        sources = sorted({_source(r.source_name) for r in sl if r.source_name})
        with_stages = sum(1 for r in sl if totals[r.id]["has_stages"])
        rows.append(
            (
                gap if gap is not None else 10**6,
                uid,
                [
                    research_id(uid),
                    _PLATFORMS.get(users[uid].last_platform or "", users[uid].last_platform or ""),
                    ", ".join(sources),
                    _status(gap),
                    last.isoformat() if last else "",
                    gap if gap is not None else "",
                    len(days7),
                    sum(1 for d in days7 if (uid, d) in phone),
                    round(with_stages * 100 / len(sl)) if sl else "",
                    len(sl),
                    days[0].isoformat() if days else "",
                    steps_last[uid].isoformat() if uid in steps_last else "",
                    _fmt_dt(uploads.get(uid)),
                ],
            )
        )
    # 오래 끊긴 사람이 위로 — 연락할 사람부터 보이게
    rows.sort(key=lambda x: (-x[0], x[1]))
    participants = [PARTICIPANTS_HEADER] + [r for _, _, r in rows]

    # ── 일별 (최근 30일)
    daily = [DAILY_HEADER]
    for i in range(DAILY_DAYS):
        day = today - timedelta(days=i)
        if day < daily_start:
            break
        on_day = [r for r in sessions if r.day == day]
        people = {r.user_id for r in on_day}
        daily.append(
            [
                day.isoformat(),
                len(people),
                sum(1 for uid in people if (uid, day) in phone),
                sum(1 for r in on_day if not totals[r.id]["has_stages"]),
                len({r.user_id for r in steps if r.day == day}),
            ]
        )

    return {
        "updated_at": datetime.now(KST).strftime("%Y-%m-%d %H:%M"),
        "participants": participants,
        "nights": nights,
        "daily": daily,
    }
