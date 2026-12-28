"""현금 보상 노출 스위치 — 바꾼 이력이 곧 설정이다.

가장 마지막 행의 enabled 가 현재 값이고, 행이 없으면 꺼짐이다. 고치거나 지우지 않고
쌓기만 하므로 '누가 언제 무엇으로 바꿨는지'와 현재 값이 어긋날 수 없다.
읽기·쓰기는 services/reward_visibility.py 에서만 한다.
"""
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class RewardVisibilityChange(Base):
    __tablename__ = "reward_visibility_changes"

    id: Mapped[int] = mapped_column(primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False)
    changed_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    # 계정이 지워지거나 아이디가 바뀌어도 이력이 남도록 당시 아이디를 함께 적는다.
    changed_by_login: Mapped[str] = mapped_column(String(255), nullable=False)
    changed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
