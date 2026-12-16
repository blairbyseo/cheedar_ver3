from datetime import date as DateType
from datetime import datetime

from sqlalchemy import JSON, Boolean, Date, DateTime, ForeignKey, Integer, String, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class SleepEmptyNight(Base):
    """측정은 했지만 수면 결과가 나오지 않은 밤 — 원인 확인용(2026-12-16).

    daily_sleep 에 0분으로 넣으면 평균이 틀어지므로 따로 둔다.
    **회원 화면·채팅·리포트·구글시트 어디에도 쓰지 않는다.**

    - 한 줄 = (회원, 측정 시작 시각). 같은 측정을 다시 올리면 덮어쓴다.
    - 폰에서 측정이 아예 돌지 않은 밤은 폰에 남는 것이 없어 여기에도 없다.
    """

    __tablename__ = "sleep_empty_nights"
    __table_args__ = (
        UniqueConstraint("user_id", "started_at", name="uq_sleep_empty_user_started"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    day: Mapped[DateType] = mapped_column(Date, index=True)  # 일어났을 날짜(밤 9시 시작이면 다음 날)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # no_epochs 기록 없음 · stopped 앱이 2시간 이상 꺼져 있어 못 잼 · short_measure 화면 꺼진 시간이 2시간 미만 · awake 잠으로 본 시간이 2시간 미만
    # · split 잠으로 본 시간은 2시간 이상이지만 짧게 끊겨 있음
    reason: Mapped[str] = mapped_column(String(32))
    measured_minutes: Mapped[int] = mapped_column(Integer)  # 화면이 꺼져 있어 실제로 잰 시간
    candidate_minutes: Mapped[int] = mapped_column(Integer)  # 길이 규칙을 적용하기 전 잠으로 본 시간
    gap_minutes: Mapped[int] = mapped_column(Integer, default=0)  # 앱이 꺼져 못 잰 가장 긴 시간
    # 안드로이드가 남긴 앱 종료 이유("low_memory", "package_updated: …")와 시각. Android 10 이하·기록 없음은 NULL
    exit_reason: Mapped[str | None] = mapped_column(String(160), nullable=True)
    exit_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    interrupted: Mapped[bool] = mapped_column(Boolean, default=False)  # 앱 종료·마이크 문제로 끝남
    sensor_series: Mapped[dict | None] = mapped_column(
        JSON(none_as_null=True).with_variant(JSONB(none_as_null=True), "postgresql"), nullable=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
