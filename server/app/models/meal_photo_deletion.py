from datetime import datetime

from sqlalchemy import DateTime, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class MealPhotoDeletion(Base):
    """지워야 하는데 아직 못 지운 식단 사진 파일.

    식단 삭제·사진 교체와 같은 트랜잭션에 적고, 파일이 지워지면 행도 지운다.
    그래서 남아 있는 행 = 다시 시도할 파일이다(services/meal_photos, scripts/retry_photo_deletions).
    누구의 사진인지는 적지 않는다.
    """

    __tablename__ = "meal_photo_deletions"

    id: Mapped[int] = mapped_column(primary_key=True)
    image_path: Mapped[str] = mapped_column(String(255))
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    last_tried_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
