from datetime import date as DateType
from datetime import datetime

from sqlalchemy import Date, DateTime, ForeignKey, Integer, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class StepReferenceDay(Base):
    """워치 등 건강 앱(Health Connect / HealthKit)이 센 하루 걸음수 — **참고 기록**(2026-12-06 사용자 결정).

    회원에게 보이는 걸음수(daily_steps)는 지금처럼 휴대폰 센서 값이고, 이 표는 같은 날을 나란히 놓고
    비교하기 위한 연구용이다. 수면의 sleep_reference_sessions 와 같은 원칙으로
    **회원 화면·채팅·리포트 어디에도 쓰지 않는다 — 관리자 화면과 연구용 워치 시트에서만 본다.**
      워치 시트(/api/sheet-sync/wearable)는 연구 ID 로만, 단계별 분 합계까지만 내보낸다(2026-12-31 사용자 결정).

    - 한 줄 = (회원, 날짜, 출처). 같은 날은 덮어쓴다(건강 앱이 늦게 채워 넣은 값을 다시 올리므로).
    - 값은 그 건강 앱의 하루 합계다. 휴대폰과 워치가 함께 센 걸음은 건강 앱이 중복 없이 합친 값이다
      (워치만의 걸음이 아니다).
    """

    __tablename__ = "step_reference_days"
    __table_args__ = (
        UniqueConstraint("user_id", "day", "source", name="uq_step_reference_user_day_source"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    day: Mapped[DateType] = mapped_column(Date, index=True)
    steps: Mapped[int] = mapped_column(Integer)
    source: Mapped[str] = mapped_column(String(32), default="health_connect")  # health_connect | healthkit
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
