"""스마트폰 건강 데이터(걸음수·수면) 수신.

- POST /api/health/steps  : 앱이 읽은 일별 걸음수를 올린다(같은 날은 덮어씀)
- POST /api/health/sleep  : 앱이 조각을 합쳐 만든 하룻밤 수면을 올린다(같은 날은 덮어씀)
- POST /api/health/sleep-empty : 측정은 했지만 결과가 없는 밤의 이유와 30초 기록(원인 확인용)
- POST /api/health/sleep-sessions : 워치 등 건강 앱의 수면 기록을 단계 구간째 올린다(참고 보관 —
  관리자 화면에서만 보고, 회원 화면·채팅·리포트에는 쓰지 않는다)
- GET  /api/health/status : 마지막으로 동기화된 날/값(설정 화면 표시용)
- GET  /api/health/greeting : 홈 인삿말 한 줄(services/health_greeting.py)
- GET  /api/health/sleep/week : 주간 리포트 '이번 주 수면' — 월~일 날짜별 수면(일어난 날 기준)

둘 다 포인트 적립에 쓰지 않는다. 저장만 하고, 맥락 변환은
services/steps_context.py · services/sleep_context.py 가 맡는다.
"""
from datetime import date as DateType
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.daily_sleep import DailySleep
from app.models.daily_steps import DailySteps
from app.models.sleep_empty_night import SleepEmptyNight
from app.models.sleep_reference import SleepReferenceSession
from app.models.step_reference import StepReferenceDay
from app.models.user import User
from app.schemas.health import (
    HealthGreetingOut,
    SLEEP_DETAIL_FIELDS,
    HealthStatusOut,
    SleepEmptyNightIn,
    SleepReferenceSyncIn,
    SleepReferenceSyncOut,
    SleepSyncIn,
    SleepWeekDayOut,
    SleepWeekOut,
    StepReferenceSyncIn,
    StepsSyncIn,
    StepsSyncOut,
)
from app.services.health_greeting import build_home_greeting
from app.services.motivation import eating_high_risk, latest_completed_survey
from app.services.record_dates import KST, kst_today
from app.services.sleep_context import (
    is_counted_night,
    sleep_source_rank,
    weekly_avg_sleep_minutes,
)

router = APIRouter(prefix="/api/health", tags=["health"])

# 너무 먼 과거/미래 날짜는 버린다(폰 시계 오류·잘못된 집계 방어).
_MAX_BACKFILL_DAYS = 31


@router.post("/steps", response_model=StepsSyncOut)
def sync_steps(
    payload: StepsSyncIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> StepsSyncOut:
    today = kst_today()
    oldest = today - timedelta(days=_MAX_BACKFILL_DAYS)
    # 같은 날짜가 두 번 오면 마지막 값만 쓴다.
    wanted = {
        d.day: d.steps
        for d in payload.days
        if oldest <= d.day <= today + timedelta(days=1)  # 폰 시간대가 KST 보다 앞설 수 있어 +1일 허용
    }
    if not wanted:
        return StepsSyncOut(saved=0, latest_day=None)

    existing = {
        row.day: row
        for row in db.execute(
            select(DailySteps).where(
                DailySteps.user_id == current_user.id,
                DailySteps.day.in_(list(wanted)),
            )
        ).scalars()
    }
    for day, steps in wanted.items():
        row = existing.get(day)
        if row is None:
            db.add(
                DailySteps(
                    user_id=current_user.id, day=day, steps=steps, source=payload.source
                )
            )
        else:
            row.steps = steps
            row.source = payload.source
    db.commit()
    return StepsSyncOut(saved=len(wanted), latest_day=max(wanted))


@router.post("/sleep", response_model=StepsSyncOut)
def sync_sleep(
    payload: SleepSyncIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> StepsSyncOut:
    today = kst_today()
    oldest = today - timedelta(days=_MAX_BACKFILL_DAYS)
    wanted = {
        n.day: n
        for n in payload.nights
        if oldest <= n.day <= today + timedelta(days=1)
    }
    if not wanted:
        return StepsSyncOut(saved=0, latest_day=None)

    existing = {
        row.day: row
        for row in db.execute(
            select(DailySleep).where(
                DailySleep.user_id == current_user.id,
                DailySleep.day.in_(list(wanted)),
            )
        ).scalars()
    }
    incoming_rank = sleep_source_rank(payload.source)
    for day, night in wanted.items():
        row = existing.get(day)
        if row is None:
            row = DailySleep(user_id=current_user.id, day=day)
            db.add(row)
        elif sleep_source_rank(row.source) > incoming_rank:
            # 직접 잰 소리 수면 측정(phone_mic)이 있는 날은 건강 앱 기록이 덮어쓰지 않는다
            continue
        elif (
            payload.source == "phone_mic"
            and row.source == "phone_mic"
            and night.asleep_minutes < row.asleep_minutes
        ):
            # 소리 측정이 하루에 두 번 끝난 경우(끊김 뒤 다시 잼, 저녁 조각 등) 긴 쪽을 남긴다.
            # 2026-11-24: 아침 567분 기록이 같은 날 저녁 5분짜리에 덮어써졌다.
            continue
        row.asleep_minutes = night.asleep_minutes
        row.bed_start = night.bed_start
        row.wake_end = night.wake_end
        row.source = payload.source
        # 추가 지표는 이번 기록 것으로 통째로 바꾼다(없으면 NULL) — 다른 출처 값이 섞여 남지 않게
        for field in SLEEP_DETAIL_FIELDS:
            setattr(row, field, getattr(night, field))
        row.sensor_series = night.sensor_series  # 밝기·움직임 기록(판정에는 안 씀). 없으면 NULL
    db.commit()
    return StepsSyncOut(saved=len(wanted), latest_day=max(wanted))


@router.post("/sleep-empty", response_model=StepsSyncOut)
def sync_sleep_empty(
    payload: SleepEmptyNightIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> StepsSyncOut:
    """수면 결과가 없는 밤을 따로 보관한다. daily_sleep(회원에게 보이는 수면)은 건드리지 않는다."""
    today = kst_today()
    if not (today - timedelta(days=_MAX_BACKFILL_DAYS) <= payload.day <= today + timedelta(days=1)):
        return StepsSyncOut(saved=0, latest_day=None)

    started_at = _as_utc(payload.started_at)
    row = db.execute(
        select(SleepEmptyNight).where(
            SleepEmptyNight.user_id == current_user.id,
            SleepEmptyNight.started_at == started_at,
        )
    ).scalar_one_or_none()
    if row is None:
        row = SleepEmptyNight(user_id=current_user.id, started_at=started_at)
        db.add(row)
    row.day = payload.day
    row.ended_at = _as_utc(payload.ended_at)
    row.reason = payload.reason
    row.measured_minutes = payload.measured_minutes
    row.candidate_minutes = payload.candidate_minutes
    row.gap_minutes = payload.gap_minutes
    row.exit_reason = payload.exit_reason
    row.exit_at = _as_utc(payload.exit_at) if payload.exit_at else None
    row.interrupted = payload.interrupted
    row.sensor_series = payload.sensor_series
    db.commit()
    return StepsSyncOut(saved=1, latest_day=payload.day)


_MAX_REFERENCE_SESSION = timedelta(hours=24)


@router.post("/sleep-sessions", response_model=SleepReferenceSyncOut)
def sync_sleep_reference(
    payload: SleepReferenceSyncIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> SleepReferenceSyncOut:
    """워치 등 건강 앱의 수면 기록(단계 구간 포함)을 참고용으로 보관한다.

    daily_sleep(회원에게 보이는 수면)은 건드리지 않는다. 같은 시작 시각의 기록은 덮어쓴다 —
    건강 앱이 나중에 단계를 채우거나 고친 기록을 다시 올려도 한 줄로 남는다.
    """
    today = kst_today()
    oldest = today - timedelta(days=_MAX_BACKFILL_DAYS)
    wanted = {}
    for s in payload.sessions:
        if not (oldest <= s.day <= today + timedelta(days=1)):
            continue
        if s.start.tzinfo is None or s.end.tzinfo is None:
            continue
        if not (timedelta(0) < s.end - s.start <= _MAX_REFERENCE_SESSION):
            continue
        wanted[s.start] = s
    if not wanted:
        return SleepReferenceSyncOut(saved=0)

    existing = {
        _as_utc(row.start_at): row
        for row in db.execute(
            select(SleepReferenceSession).where(
                SleepReferenceSession.user_id == current_user.id,
                SleepReferenceSession.start_at.in_(list(wanted)),
            )
        ).scalars()
    }
    for start, s in wanted.items():
        row = existing.get(_as_utc(start))
        if row is None:
            row = SleepReferenceSession(user_id=current_user.id, start_at=start)
            db.add(row)
        row.day = s.day
        row.end_at = s.end
        row.source = payload.source
        row.source_name = s.source_name
        row.device_type = s.device_type
        # 기록 시작부터 몇 초 뒤인지로 줄여 담는다. 기록 범위를 벗어나거나 뒤집힌 구간은 버린다
        length = (s.end - s.start).total_seconds()
        stages = []
        for st in sorted(s.stages, key=lambda x: x.start):
            if st.start.tzinfo is None or st.end.tzinfo is None:
                continue
            a = max(0, round((st.start - s.start).total_seconds()))
            b = min(round(length), round((st.end - s.start).total_seconds()))
            if b > a:
                stages.append({"s": a, "e": b, "st": st.stage})
        row.stages = stages
    db.commit()
    return SleepReferenceSyncOut(saved=len(wanted))


@router.post("/steps-reference", response_model=StepsSyncOut)
def sync_steps_reference(
    payload: StepReferenceSyncIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> StepsSyncOut:
    """워치 등 건강 앱의 일별 걸음수를 참고용으로 보관한다(2026-12-06).

    daily_steps(회원에게 보이는 걸음수 — 휴대폰 센서)는 건드리지 않는다. (회원, 날짜, 출처)마다 한 줄,
    같은 날은 덮어쓴다 — 건강 앱이 늦게 채워 넣은 값을 앱이 다시 올리기 때문.
    """
    today = kst_today()
    oldest = today - timedelta(days=_MAX_BACKFILL_DAYS)
    wanted = {
        d.day: d.steps
        for d in payload.days
        if oldest <= d.day <= today + timedelta(days=1)  # 폰 시간대가 KST 보다 앞설 수 있어 +1일 허용
    }
    if not wanted:
        return StepsSyncOut(saved=0, latest_day=None)

    existing = {
        row.day: row
        for row in db.execute(
            select(StepReferenceDay).where(
                StepReferenceDay.user_id == current_user.id,
                StepReferenceDay.source == payload.source,
                StepReferenceDay.day.in_(list(wanted)),
            )
        ).scalars()
    }
    for day, steps in wanted.items():
        row = existing.get(day)
        if row is None:
            row = StepReferenceDay(user_id=current_user.id, day=day, source=payload.source)
            db.add(row)
        row.steps = steps
    db.commit()
    return StepsSyncOut(saved=len(wanted), latest_day=max(wanted))


def _as_utc(dt: datetime) -> datetime:
    """시간대 없는 값(SQLite 테스트)은 UTC 로 보고, 있으면 UTC 로 맞춘다 — 같은 시각끼리 비교하려고."""
    from datetime import timezone

    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


@router.get("/status", response_model=HealthStatusOut)
def health_status(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> HealthStatusOut:
    steps = db.execute(
        select(DailySteps)
        .where(DailySteps.user_id == current_user.id)
        .order_by(DailySteps.day.desc())
        .limit(1)
    ).scalar_one_or_none()
    sleep = db.execute(
        select(DailySleep)
        .where(DailySleep.user_id == current_user.id)
        .order_by(DailySleep.day.desc())
        .limit(1)
    ).scalar_one_or_none()
    out = HealthStatusOut()
    if steps is not None:
        out.latest_day, out.latest_steps, out.updated_at = steps.day, steps.steps, steps.updated_at
    if sleep is not None:
        out.sleep_latest_day, out.sleep_latest_minutes = sleep.day, sleep.asleep_minutes
    return out


@router.get("/greeting", response_model=HealthGreetingOut)
def health_greeting(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> HealthGreetingOut:
    high_risk = eating_high_risk(latest_completed_survey(db, current_user.id))
    return HealthGreetingOut(
        text=build_home_greeting(
            db, current_user.id, hour=datetime.now(KST).hour, high_risk=high_risk
        )
    )


# 주간 리포트에서 거슬러 볼 수 있는 범위(주간 비교 그래프와 같은 8주).
_SLEEP_WEEK_BACK = 8


@router.get("/sleep/week", response_model=SleepWeekOut)
def sleep_week(
    start: DateType | None = Query(default=None, description="그 주의 아무 날(생략하면 이번 주)"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> SleepWeekOut:
    """월~일 7칸의 수면. 평균은 주간 리포트 카드(weekly_avg_sleep_minutes)와 같은 계산이라
    카드 숫자와 시트 점선이 어긋나지 않는다. 이번 주보다 미래거나 8주보다 먼 과거는 범위 안으로 당긴다."""
    today = kst_today()
    this_monday = today - timedelta(days=today.weekday())
    base = start or today
    monday = base - timedelta(days=base.weekday())
    monday = min(monday, this_monday)
    monday = max(monday, this_monday - timedelta(weeks=_SLEEP_WEEK_BACK - 1))
    sunday = monday + timedelta(days=6)

    rows = {
        r.day: r
        for r in db.execute(
            select(DailySleep).where(
                DailySleep.user_id == current_user.id,
                DailySleep.day >= monday,
                DailySleep.day <= sunday,
            )
        ).scalars()
    }
    days: list[SleepWeekDayOut] = []
    for i in range(7):
        day = monday + timedelta(days=i)
        row = rows.get(day)
        if row is None:
            days.append(SleepWeekDayOut(day=day))
            continue
        days.append(
            SleepWeekDayOut(
                day=day,
                asleep_minutes=row.asleep_minutes,
                bed_start=_as_utc(row.bed_start) if row.bed_start else None,
                wake_end=_as_utc(row.wake_end) if row.wake_end else None,
                counted=is_counted_night(row.asleep_minutes),
            )
        )
    return SleepWeekOut(
        start=monday,
        end=sunday,
        avg_minutes=weekly_avg_sleep_minutes(db, current_user.id, monday),
        days=days,
    )
