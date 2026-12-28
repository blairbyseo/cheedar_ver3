from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class MealPhotoDeletion(Base):
    """식단에서 떨어져 나왔지만 아직 파일이 남아 있는 식단 사진.

    식단 삭제·사진 교체·회원 탈퇴와 같은 트랜잭션에 적고, 파일이 지워지면 행도 지운다.
    남아 있는 행은 둘 중 하나다(services/meal_photos 가 구분한다).
    - 탈퇴하지 않은 회원의 것: 연구용으로 남겨 둔 사진. MEAL_PHOTO_DELETE_FILES 가 꺼져 있는 동안
      지우지 않는다.
    - 탈퇴한 회원의 것: 지우다 실패한 사진. 설정과 상관없이 다시 시도한다.
    """

    __tablename__ = "meal_photo_deletions"

    id: Mapped[int] = mapped_column(primary_key=True)
    # 사진 주인. 탈퇴할 때 그 회원이 남긴 사진을 찾는 데 쓴다.
    # None = 누구 것인지 모름(0040 이전 행 중 확인되지 않은 것) — 탈퇴로는 지워지지 않는다.
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    image_path: Mapped[str] = mapped_column(String(255))
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    last_tried_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
