from datetime import date as DateType
from datetime import datetime
from typing import Literal

from pydantic import AwareDatetime, BaseModel, Field, field_validator


class DailyStepsIn(BaseModel):
    day: DateType
    steps: int = Field(ge=0, le=200_000)


class StepsSyncIn(BaseModel):
    """앱이 Health Connect/HealthKit 에서 읽은 최근 며칠치 일별 걸음수."""

    source: str = Field(default="health_connect", max_length=32)
    days: list[DailyStepsIn] = Field(min_length=1, max_length=31)


class StepReferenceSyncIn(BaseModel):
    """워치 등 건강 앱의 최근 며칠치 일별 걸음수 — 참고 기록(관리자 비교용)."""

    source: str = Field(default="health_connect", max_length=32)
    days: list[DailyStepsIn] = Field(min_length=1, max_length=31)


class StepsSyncOut(BaseModel):
    saved: int
    latest_day: DateType | None = None


SENSOR_SERIES_MAX_EPOCHS = 2_000  # 앱(SensorEpoch.MAX_SERIES_EPOCHS)과 같은 한도. 12시간 = 1,440칸
# 칸별 배열과 허용 범위. phase: -1 화면 켜짐(안 잼) · 0 깸 · 1 얕은 잠 · 2 깊은 잠 · 3 렘(소리 판정, 다듬기 전)
# lux: 평균 밝기 · move/peak: 움직임 RMS/최대(mm/s²) · face: 폰 자세(+100 화면 위, -100 엎어짐)
_SENSOR_SERIES_ARRAYS = {
    "t": (0, 48 * 3600, False),
    "phase": (-1, 3, False),
    "lux": (0, 100_000, True),
    "move": (0, 100_000, True),
    "peak": (0, 100_000, True),
    "face": (-100, 100, True),
}
# v2(2026-12-01)부터 함께 오는 소리 특징 — 판정에 쓰인 숫자이지 소리가 아니다. 화면 켜진 칸은 null.
# rms 평균 크기×1e6 · rms_sd 크기 표준편차×1e6 · speech 말소리 비율×1000 · breath_ms 숨 주기(ms) · breath_cv 숨 간격 변동×1000
_SENSOR_SERIES_SOUND_ARRAYS = {
    "rms": (0, 1_000_000, True),
    "rms_sd": (0, 1_000_000, True),
    "speech": (0, 1_000, True),
    "breath_ms": (0, 20_000, True),
    "breath_cv": (0, 10_000, True),
}


def clean_sensor_series(v: object) -> dict | None:
    """앱이 보낸 센서 묶음을 확인한다. 조금이라도 형식이 다르면 None(저장 안 함).

    여기서 오류를 내면 그 밤의 수면 기록까지 통째로 거절되므로, 오류 대신 버린다.
    """
    if not isinstance(v, dict) or v.get("v") not in (1, 2):
        return None
    version = v["v"]
    start = v.get("start_ms")
    if not isinstance(start, int) or isinstance(start, bool) or start <= 0:
        return None
    out: dict = {"v": version, "start_ms": start}
    length: int | None = None
    arrays = dict(_SENSOR_SERIES_ARRAYS)
    if version >= 2:
        arrays.update(_SENSOR_SERIES_SOUND_ARRAYS)
    for key, (lo, hi, nullable) in arrays.items():
        arr = v.get(key)
        if not isinstance(arr, list) or not 0 < len(arr) <= SENSOR_SERIES_MAX_EPOCHS:
            return None
        if length is None:
            length = len(arr)
        elif len(arr) != length:
            return None
        for x in arr:
            if x is None:
                if not nullable:
                    return None
            elif not isinstance(x, int) or isinstance(x, bool) or not lo <= x <= hi:
                return None
        out[key] = arr
    pick = _clean_pickups(v.get("pick"))
    if pick:
        out["pick"] = pick
    return out


SENSOR_SERIES_MAX_PICKUPS = 200


def _clean_pickups(v: object) -> list[list[int]] | None:
    """엎어 둔 폰을 집은 순간들 [[첫 칸부터 몇 초 뒤, 집은 뒤 3초 최대 밝기], …] (앱 2026-12-06+, 선택).

    형식이 다르면 이 항목만 버린다 — 나머지 센서 묶음은 그대로 저장한다.
    """
    if not isinstance(v, list) or not 0 < len(v) <= SENSOR_SERIES_MAX_PICKUPS:
        return None
    for p in v:
        if not isinstance(p, list) or len(p) != 2:
            return None
        if any(not isinstance(x, int) or isinstance(x, bool) for x in p):
            return None
        if not -60 <= p[0] <= 86_400 or not 0 <= p[1] <= 100_000:
            return None
    return v


class SleepNightIn(BaseModel):
    """하룻밤 수면. day 는 일어난 날짜, asleep_minutes 는 깬 구간을 뺀 실제 수면 분."""

    day: DateType
    asleep_minutes: int = Field(ge=0, le=24 * 60)
    bed_start: datetime | None = None
    wake_end: datetime | None = None
    # 소리 수면 측정 추가 지표(앱 versionCode 19+, 선택) — models/daily_sleep.py 참고
    deep_minutes: int | None = Field(default=None, ge=0, le=24 * 60)
    light_minutes: int | None = Field(default=None, ge=0, le=24 * 60)
    rem_minutes: int | None = Field(default=None, ge=0, le=24 * 60)
    awake_minutes: int | None = Field(default=None, ge=0, le=24 * 60)
    awakenings: int | None = Field(default=None, ge=0, le=1000)
    sleep_efficiency: int | None = Field(default=None, ge=0, le=100)
    breathing_rate: float | None = Field(default=None, ge=0, le=60)
    breathing_detected_pct: int | None = Field(default=None, ge=0, le=100)
    apnea_count: int | None = Field(default=None, ge=0, le=10_000)
    hypopnea_count: int | None = Field(default=None, ge=0, le=10_000)
    # 30초 칸별 밝기·움직임 센서 기록(기록 전용, 선택) — 형식이 어긋나면 이 값만 버리고 수면은 저장한다
    sensor_series: dict | None = None

    @field_validator("sensor_series", mode="before")
    @classmethod
    def _clean_sensor_series(cls, v: object) -> dict | None:
        return clean_sensor_series(v)


SLEEP_DETAIL_FIELDS = (
    "deep_minutes",
    "light_minutes",
    "rem_minutes",
    "awake_minutes",
    "awakenings",
    "sleep_efficiency",
    "breathing_rate",
    "breathing_detected_pct",
    "apnea_count",
    "hypopnea_count",
)


class SleepEmptyNightIn(BaseModel):
    """측정은 했지만 수면 결과가 나오지 않은 밤 하나(앱이 이유와 30초 기록을 보낸다)."""

    day: DateType
    started_at: AwareDatetime
    ended_at: AwareDatetime
    reason: str = Field(min_length=1, max_length=32)
    measured_minutes: int = Field(ge=0, le=48 * 60)
    candidate_minutes: int = Field(ge=0, le=48 * 60)
    gap_minutes: int = Field(default=0, ge=0, le=48 * 60)
    exit_reason: str | None = Field(default=None, max_length=160)
    exit_at: AwareDatetime | None = None
    interrupted: bool = False
    sensor_series: dict | None = None

    @field_validator("sensor_series", mode="before")
    @classmethod
    def _clean_sensor_series(cls, v: object) -> dict | None:
        return clean_sensor_series(v)


class SleepSyncIn(BaseModel):
    source: str = Field(default="health_connect", max_length=32)
    nights: list[SleepNightIn] = Field(min_length=1, max_length=31)


# ── 워치 등 건강 앱의 수면 기록(단계 구간 포함) — 참고 보관용, 관리자 화면에서만 본다 ──

SleepStageName = Literal["awake", "light", "deep", "rem", "asleep", "inBed"]


class SleepStageIn(BaseModel):
    start: datetime
    end: datetime
    stage: SleepStageName


class SleepReferenceSessionIn(BaseModel):
    """건강 앱의 수면 기록 하나. day 는 일어난 날짜(기기 날짜)."""

    day: DateType
    start: datetime
    end: datetime
    source_name: str | None = Field(default=None, max_length=128)
    device_type: str | None = Field(default=None, max_length=32)
    stages: list[SleepStageIn] = Field(default_factory=list, max_length=2_000)


class SleepReferenceSyncIn(BaseModel):
    source: str = Field(default="health_connect", max_length=32)
    sessions: list[SleepReferenceSessionIn] = Field(min_length=1, max_length=100)


class SleepReferenceSyncOut(BaseModel):
    saved: int


class HealthStatusOut(BaseModel):
    """설정 화면 '마지막 동기화' 표시용 — 걸음수·수면 각각 가장 최근 날."""

    latest_day: DateType | None = None
    latest_steps: int | None = None
    updated_at: datetime | None = None
    sleep_latest_day: DateType | None = None
    sleep_latest_minutes: int | None = None


class SleepWeekDayOut(BaseModel):
    """주간 리포트 '이번 주 수면' 시트의 하루(일어난 날 기준). 기록 없으면 asleep_minutes=None."""

    day: DateType
    asleep_minutes: int | None = None
    bed_start: datetime | None = None
    wake_end: datetime | None = None
    # False 면 너무 짧게 잡힌 밤 — 평균에서 빠지고 화면에선 흐리게('부정확할 수 있음')
    counted: bool = False
    source: str | None = None
    # 회원이 잠든·일어난 시각을 고칠 수 있는 밤인지(기록이 있고 최근 SLEEP_EDIT_DAYS 일 안)
    editable: bool = False
    # 회원이 고친 밤이면 True — 위 값이 회원 값이고, 앱이 잰 원래 값은 app_* 에 있다
    edited: bool = False
    confirmed: bool = False  # 아침 확인 질문에 "맞아요"라고 답한 밤
    app_asleep_minutes: int | None = None
    app_bed_start: datetime | None = None
    app_wake_end: datetime | None = None


class SleepTimesIn(BaseModel):
    """PUT /api/health/sleep/{day}/times — 회원이 고친 잠든·일어난 시각."""

    bed_start: datetime
    wake_end: datetime


class SleepWeekOut(BaseModel):
    """GET /api/health/sleep/week — 월~일 7칸 + 그 주 밤 평균(주간 리포트 카드와 같은 계산)."""

    start: DateType
    end: DateType
    avg_minutes: int | None = None
    days: list[SleepWeekDayOut]


class HealthGreetingOut(BaseModel):
    """홈 인삿말 한 줄. 쓸 건강 데이터가 없으면 text=None → 홈은 기존 인사말 사용."""

    text: str | None = None
    # 2026-12-17: 홈이 시간대(아침=수면, 오후·밤=걸음)에 맞춰 직접 문장을 만든다. text 는 예전 앱용.
    last_night_minutes: int | None = None
    steps_today: int | None = None
