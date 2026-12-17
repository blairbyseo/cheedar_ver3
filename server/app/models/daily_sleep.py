from datetime import date as DateType
from datetime import datetime

from sqlalchemy import JSON, Date, DateTime, Float, ForeignKey, Integer, String, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class DailySleep(Base):
    """스마트폰 건강 데이터에서 받은 '하룻밤' 수면 (user, day 당 한 행).

    Health Connect/HealthKit 은 수면을 일별 합계가 아니라 '조각(세션·단계)' 목록으로
    주므로, 앱이 조각을 합쳐 밤 단위로 만들어 올린다(src/health/healthData.js).
    `day` 는 **일어난 날짜**(자정을 넘겨 자므로 잠든 날이 아니라 깬 날 기준).
    `asleep_minutes` 는 중간에 깬 구간을 뺀 실제 수면 분.

    걸음수(DailySteps)와 같은 원칙: 포인트 적립 X, 맥락(채팅·리포트·동기 점검)으로만.
    """

    __tablename__ = "daily_sleep"
    __table_args__ = (UniqueConstraint("user_id", "day", name="uq_daily_sleep_user_day"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    day: Mapped[DateType] = mapped_column(Date, index=True)
    asleep_minutes: Mapped[int] = mapped_column(Integer)
    bed_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    wake_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    source: Mapped[str] = mapped_column(String(32), default="health_connect")

    # ── 소리 수면 측정(phone_mic, 앱 versionCode 19+)만 채우는 추가 지표 — DeltaSleep 기반 추정값,
    # 실제 사람으로 검증 안 됨. 다른 출처·예전 앱이면 NULL. (2026-11-27, alembic 0029)
    deep_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    light_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    rem_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)  # 렘(추정)
    awake_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)  # 잠든~일어난 사이 깬 분
    awakenings: Mapped[int | None] = mapped_column(Integer, nullable=True)  # 1분 이상 깬 횟수
    sleep_efficiency: Mapped[int | None] = mapped_column(Integer, nullable=True)  # %
    breathing_rate: Mapped[float | None] = mapped_column(Float, nullable=True)  # 회/분 (중앙값)
    breathing_detected_pct: Mapped[int | None] = mapped_column(Integer, nullable=True)  # 숨 잡힌 잠 칸 %
    apnea_count: Mapped[int | None] = mapped_column(Integer, nullable=True)  # 무호흡 의심
    hypopnea_count: Mapped[int | None] = mapped_column(Integer, nullable=True)  # 저호흡 의심
    # ── 30초 칸별 밝기(조도센서)·움직임(가속도센서) 기록 + (v2) 소리 특징 숫자 — **기록 전용, 수면 판정에는 안 쓴다**.
    # 며칠치를 모아 본 뒤 규칙에 넣을지 정한다(2026-11-30, alembic 0030). 형식은 schemas/health.py.
    # 한 밤에 수십 KB 라 목록 조회 때는 읽지 않도록 deferred — 필요할 때만 꺼낸다.
    sensor_series: Mapped[dict | None] = mapped_column(
        JSON().with_variant(JSONB, "postgresql"), nullable=True, deferred=True
    )
    # ── 회원이 다음 날 고친 잠든·일어난 시각(2026-12-17, alembic 0037) ──
    # 고치면 위 asleep_minutes·bed_start·wake_end 에 회원 값을 넣고(화면·리포트·채팅이 그대로 따라감),
    # 앱이 잰 원래 값은 아래 app_* 에 옮겨 둔다(판정 알고리즘을 고칠 정답 자료). 안 고친 밤은 모두 NULL.
    # 고친 뒤 폰이 같은 밤을 다시 올리면 app_* 와 추가 지표만 바꾸고 회원 값은 지킨다(routers/health.py).
    app_asleep_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    app_bed_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    app_wake_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    edited_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # 아침 확인 질문에 회원이 "맞아요"라고 답한 때(2026-12-17). 앱이 잰 시각이 맞다는 정답 자료.
    # 폰이 시각을 바꿔 다시 올리면 지운다(확인한 값이 아니게 되므로).
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
