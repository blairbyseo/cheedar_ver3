"""스마트폰 건강 데이터(걸음수·수면) 수신.

- POST /api/health/steps  : 앱이 읽은 일별 걸음수를 올린다(같은 날은 덮어씀)
- POST /api/health/sleep  : 앱이 조각을 합쳐 만든 하룻밤 수면을 올린다(같은 날은 덮어씀)
- POST /api/health/sleep-empty : 측정은 했지만 결과가 없는 밤의 이유와 30초 기록(원인 확인용)
- POST /api/health/sleep-sessions : 워치 등 건강 앱의 수면 기록을 단계 구간째 올린다(참고 보관 —
  관리자 화면에서만 보고, 회원 화면·채팅·리포트에는 쓰지 않는다)
- GET  /api/health/status : 마지막으로 동기화된 날/값(설정 화면 표시용)
- GET  /api/health/greeting : 홈 인삿말 한 줄(services/health_greeting.py)
- GET  /api/health/sleep/week : 주간 리포트 '이번 주 수면' — 월~일 날짜별 수면(일어난 날 기준)
- GET  /api/health/sleep/latest : 가장 최근 밤(홈 수면 카드)
- PUT/DELETE /api/health/sleep/{day}/times : 회원이 잠든·일어난 시각을 고침 / 앱 값으로 되돌림
- POST /api/health/sleep/{day}/confirm : 아침 확인 질문에 "맞아요"(앱이 잰 시각이 맞음)

둘 다 포인트 적립에 쓰지 않는다. 저장만 하고, 맥락 변환은
services/steps_context.py · services/sleep_context.py 가 맡는다.
"""
from datetime import date as DateType
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query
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
    SleepTimesIn,
    SleepWeekDayOut,
    SleepWeekOut,
    StepReferenceSyncIn,
    StepsSyncIn,
    StepsSyncOut,
)
from app.services.health_greeting import build_home_greeting, greeting_numbers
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
            and night.asleep_minutes
            < (row.app_asleep_minutes if row.edited_at is not None else row.asleep_minutes)
        ):
            # 소리 측정이 하루에 두 번 끝난 경우(끊김 뒤 다시 잼, 저녁 조각 등) 긴 쪽을 남긴다.
            # 2026-11-24: 아침 567분 기록이 같은 날 저녁 5분짜리에 덮어써졌다.
            # 회원이 고친 밤은 회원 값이 아니라 앱이 잰 원래 값과 견준다.
            continue
        if row.edited_at is not None:
            # 회원이 고친 밤 — 회원 값은 지키고 앱 판정값만 새로 받는다(2026-12-17)
            row.app_asleep_minutes = night.asleep_minutes
            row.app_bed_start = night.bed_start
            row.app_wake_end = night.wake_end
        else:
            if row.confirmed_at is not None and (
                _moved(row.bed_start, night.bed_start) or _moved(row.wake_end, night.wake_end)
            ):
                # 회원이 "맞아요"라고 한 값이 바뀌었으니 확인을 지운다 — 새 값으로 다시 묻는다
                row.confirmed_at = None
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
        ),
        **greeting_numbers(db, current_user.id, high_risk=high_risk),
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
        days.append(SleepWeekDayOut(day=day) if row is None else _sleep_day_out(row, today))
    return SleepWeekOut(
        start=monday,
        end=sunday,
        avg_minutes=weekly_avg_sleep_minutes(db, current_user.id, monday),
        days=days,
    )


# ── 회원이 다음 날 잠든·일어난 시각 고치기(2026-12-17) ──
# 고친 값은 asleep_minutes·bed_start·wake_end 에 넣고, 앱이 잰 원래 값은 app_* 에 옮겨 둔다.
# 그래서 리포트·채팅·관리자 화면은 따로 바꾸지 않아도 회원 값을 쓴다.

# 며칠 전 밤까지 고칠 수 있나(기억이 흐려지기 전) — 화면의 '수정' 버튼도 이 값(editable)을 따른다
SLEEP_EDIT_DAYS = 14
_EDIT_MIN_MINUTES = 30
_EDIT_MAX_MINUTES = 16 * 60


def _sleep_day_out(row: DailySleep, today: DateType) -> SleepWeekDayOut:
    edited = row.edited_at is not None
    return SleepWeekDayOut(
        day=row.day,
        asleep_minutes=row.asleep_minutes,
        bed_start=_as_utc(row.bed_start) if row.bed_start else None,
        wake_end=_as_utc(row.wake_end) if row.wake_end else None,
        counted=is_counted_night(row.asleep_minutes),
        source=row.source,
        editable=row.day >= today - timedelta(days=SLEEP_EDIT_DAYS),
        edited=edited,
        confirmed=row.confirmed_at is not None,
        app_asleep_minutes=row.app_asleep_minutes if edited else None,
        app_bed_start=_as_utc(row.app_bed_start) if edited and row.app_bed_start else None,
        app_wake_end=_as_utc(row.app_wake_end) if edited and row.app_wake_end else None,
    )


def edited_asleep_minutes(
    app_bed: datetime | None,
    app_wake: datetime | None,
    app_asleep: int,
    bed: datetime,
    wake: datetime,
) -> int:
    """고친 구간의 잔 시간(분).

    앱은 밤 전체의 깬 시간만 남기고 30초 칸별 최종 판정은 남기지 않는다. 그래서
    - 원래 구간과 겹치는 부분: 앱이 잰 '잔 비율'만큼 잠으로 친다
    - 원래 구간 밖으로 늘린 부분: 앱이 재지 않았으니 모두 잠으로 친다(회원이 잤다고 한 시간)
    """
    new_range = (wake - bed).total_seconds() / 60
    if app_bed is None or app_wake is None:
        return round(new_range)
    app_bed, app_wake = _as_utc(app_bed), _as_utc(app_wake)
    orig_range = (app_wake - app_bed).total_seconds() / 60
    if orig_range <= 0:
        return round(new_range)
    asleep_ratio = min(1.0, max(0.0, app_asleep / orig_range))
    overlap = max(0.0, (min(wake, app_wake) - max(bed, app_bed)).total_seconds() / 60)
    asleep = (new_range - overlap) + overlap * asleep_ratio
    return round(min(new_range, max(0.0, asleep)))


def _moved(old: datetime | None, new: datetime | None) -> bool:
    """폰이 다시 올린 시각이 저장된 시각과 1분 넘게 다른지."""
    if old is None or new is None:
        return old is not new
    return abs((_as_utc(old) - _as_utc(new)).total_seconds()) > 60


def _own_night(db: Session, user_id: int, day: DateType) -> DailySleep:
    row = db.execute(
        select(DailySleep).where(DailySleep.user_id == user_id, DailySleep.day == day)
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="이날은 수면 기록이 없어요")
    return row


@router.get("/sleep/latest", response_model=SleepWeekDayOut | None)
def sleep_latest(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> SleepWeekDayOut | None:
    """가장 최근 밤 하나 — 홈 수면 카드가 서버 값(회원이 고친 시각 포함)을 보여 주려고 쓴다."""
    row = db.execute(
        select(DailySleep)
        .where(DailySleep.user_id == current_user.id)
        .order_by(DailySleep.day.desc())
        .limit(1)
    ).scalar_one_or_none()
    return None if row is None else _sleep_day_out(row, kst_today())


@router.put("/sleep/{day}/times", response_model=SleepWeekDayOut)
def edit_sleep_times(
    day: DateType,
    payload: SleepTimesIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> SleepWeekDayOut:
    today = kst_today()
    if day < today - timedelta(days=SLEEP_EDIT_DAYS) or day > today + timedelta(days=1):
        raise HTTPException(status_code=400, detail=f"최근 {SLEEP_EDIT_DAYS}일 안의 밤만 고칠 수 있어요")
    row = _own_night(db, current_user.id, day)

    bed, wake = _as_utc(payload.bed_start), _as_utc(payload.wake_end)
    minutes = (wake - bed).total_seconds() / 60
    if minutes < _EDIT_MIN_MINUTES:
        raise HTTPException(status_code=422, detail="일어난 시각은 잠든 시각보다 30분 이상 뒤여야 해요")
    if minutes > _EDIT_MAX_MINUTES:
        raise HTTPException(status_code=422, detail="잔 시간이 16시간을 넘을 수는 없어요")
    if wake.astimezone(KST).date() != day:
        raise HTTPException(status_code=422, detail="일어난 시각은 그날 아침이어야 해요")
    if wake > datetime.now(KST) + timedelta(minutes=10):
        raise HTTPException(status_code=422, detail="아직 오지 않은 시각이에요")

    if row.edited_at is None:
        # 처음 고칠 때만 앱 값을 옮겨 둔다 — 두 번째부터는 이미 옮겨 둔 원래 값을 그대로 둔다
        row.app_asleep_minutes = row.asleep_minutes
        row.app_bed_start = row.bed_start
        row.app_wake_end = row.wake_end
    row.asleep_minutes = edited_asleep_minutes(
        row.app_bed_start, row.app_wake_end, row.app_asleep_minutes, bed, wake
    )
    row.bed_start = bed
    row.wake_end = wake
    row.edited_at = datetime.now(KST)
    db.commit()
    db.refresh(row)
    return _sleep_day_out(row, today)


@router.delete("/sleep/{day}/times", response_model=SleepWeekDayOut)
def reset_sleep_times(
    day: DateType,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> SleepWeekDayOut:
    """고친 시각을 지우고 앱이 잰 값으로 되돌린다."""
    row = _own_night(db, current_user.id, day)
    if row.edited_at is not None:
        row.asleep_minutes = row.app_asleep_minutes
        row.bed_start = row.app_bed_start
        row.wake_end = row.app_wake_end
        row.app_asleep_minutes = row.app_bed_start = row.app_wake_end = None
        row.edited_at = None
        db.commit()
        db.refresh(row)
    return _sleep_day_out(row, kst_today())


@router.post("/sleep/{day}/confirm", response_model=SleepWeekDayOut)
def confirm_sleep_times(
    day: DateType,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> SleepWeekDayOut:
    """아침 확인 질문에 "맞아요" — 앱이 잰 시각이 맞다고 기록한다(2026-12-17)."""
    today = kst_today()
    if day < today - timedelta(days=SLEEP_EDIT_DAYS) or day > today + timedelta(days=1):
        raise HTTPException(status_code=400, detail=f"최근 {SLEEP_EDIT_DAYS}일 안의 밤만 확인할 수 있어요")
    row = _own_night(db, current_user.id, day)
    if row.confirmed_at is None:
        row.confirmed_at = datetime.now(KST)
        db.commit()
        db.refresh(row)
    return _sleep_day_out(row, today)
