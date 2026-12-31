from datetime import date as DateType
from datetime import datetime

from sqlalchemy import JSON, Date, DateTime, ForeignKey, String, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class SleepReferenceSession(Base):
    """워치 등 건강 앱(Health Connect)이 기록한 수면 한 번 — **단계 구간까지 그대로** 보관한다.

    용도는 연구·비교뿐이다: 휴대폰 소리 측정(daily_sleep, phone_mic)과 같은 밤을 나란히 놓고
    보기 위한 '참고 기록'. 그래서 daily_sleep 과 완전히 따로 두고,
    **회원 화면·채팅·리포트 어디에도 쓰지 않는다 — 관리자 화면과 연구용 워치 시트에서만 본다**(2026-12-01 사용자 결정).
      워치 시트(/api/sheet-sync/wearable)는 연구 ID 로만, 단계별 분 합계까지만 내보낸다(2026-12-31 사용자 결정).

    - 한 줄 = 건강 앱의 수면 기록 하나(밤잠·낮잠 구분 없음). 같은 회원의 같은 시작 시각은 덮어쓴다.
    - `day` 는 daily_sleep 과 같은 기준: **일어난 날짜**(기기 날짜).
    - `stages`: [{"s": 시작(기록 시작부터 몇 초 뒤), "e": 끝, "st": 단계}] — 단계는
      awake | light | deep | rem | asleep(단계 구분 없는 잠) | inBed. 단계 정보가 없는 기록이면 빈 목록.
    - 워치 단계도 추정값이다. '정답'이 아니라 '그 기기가 본 결과'.
    """

    __tablename__ = "sleep_reference_sessions"
    __table_args__ = (
        UniqueConstraint("user_id", "start_at", name="uq_sleep_reference_user_start"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    day: Mapped[DateType] = mapped_column(Date, index=True)
    start_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    end_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    source: Mapped[str] = mapped_column(String(32), default="health_connect")
    # 기록을 쓴 앱(예: com.sec.android.app.shealth)과 기기 종류(watch | phone | ring …) — 없을 수 있다
    source_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    device_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    stages: Mapped[list] = mapped_column(JSON().with_variant(JSONB, "postgresql"), default=list)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
