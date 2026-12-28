"""현금 보상 내용을 이용자에게 보일지 — 읽고 바꾸는 유일한 곳.

꺼짐이 기본이다. 값이 없거나 읽지 못하면 꺼진 것으로 본다.
"""
import logging

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.models.reward_visibility import RewardVisibilityChange
from app.models.user import User

logger = logging.getLogger(__name__)
audit = logging.getLogger("cheddar.audit")


def list_changes(db: Session, limit: int = 20) -> list[RewardVisibilityChange]:
    """변경 이력, 최신순. 첫 행이 현재 값이다."""
    return list(
        db.scalars(
            select(RewardVisibilityChange)
            .order_by(RewardVisibilityChange.id.desc())
            .limit(limit)
        )
    )


def is_reward_visible(db: Session) -> bool:
    try:
        latest = list_changes(db, limit=1)
    except SQLAlchemyError:
        db.rollback()
        logger.exception("reward visibility read failed — treating as off")
        return False
    return bool(latest and latest[0].enabled)


def set_reward_visible(db: Session, enabled: bool, admin: User) -> None:
    """바꾸고 이력을 남긴다. 이미 그 값이면 아무것도 적지 않는다."""
    latest = list_changes(db, limit=1)
    if bool(latest and latest[0].enabled) == enabled:
        return
    db.add(
        RewardVisibilityChange(
            enabled=enabled, changed_by_id=admin.id, changed_by_login=admin.user_id
        )
    )
    db.commit()
    audit.info("reward.visibility enabled=%s by=%s", enabled, admin.user_id)
