"""보상(현금) API 라우터 — 사용자 본인용.

노출 스위치(services/reward_visibility.py)가 꺼져 있으면 현황·규정은 404, 신청은 409 다.
이미 설치된 앱도 현황 조회가 실패하면 보상 자막과 카드를 그리지 않으므로 함께 사라진다.

엔드포인트(규정 말고는 인증 필요):
  GET  /api/rewards/rules               공개 규정 본문(public/reward-rules.html 이 부른다)
  GET  /api/rewards/final-level         최종 레벨 보상 현황(자격·금액·내 신청)
  POST /api/rewards/final-level/claim   보상 신청(자격 있고 미신청일 때만)

실제 송금/지급완료 처리는 관리자 라우터(routers/admin.py)에서 한다.
"""
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db
from app.core.deps import get_current_user
from app.models.user import User
from app.schemas.rewards import RewardClaimOut, RewardStatusOut
from app.services.reward_visibility import is_reward_visible
from app.services.rewards import (
    RewardError,
    claim_final_level_reward,
    current_level,
    get_final_level_claim,
    is_eligible,
)

router = APIRouter(prefix="/api/rewards", tags=["rewards"])
settings = get_settings()

_RULES_FILE = Path(__file__).resolve().parents[1] / "static" / "reward_rules.html"
_NO_STORE = {"Cache-Control": "no-store"}  # 끄자마자 사라지도록 어디에도 저장하지 않게 한다


def require_reward_visible(response: Response, db: Session = Depends(get_db)) -> None:
    if not is_reward_visible(db):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found", headers=_NO_STORE)
    response.headers.update(_NO_STORE)


@router.get("/rules", dependencies=[Depends(require_reward_visible)])
def reward_rules() -> dict[str, str]:
    """현금 보상 규정 본문(로그인 불필요)."""
    return {"html": _RULES_FILE.read_text(encoding="utf-8")}


@router.get(
    "/final-level",
    response_model=RewardStatusOut,
    dependencies=[Depends(require_reward_visible)],
)
def final_level_status(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> RewardStatusOut:
    """최종 레벨 현금 보상 현황 — 화면이 진행도와 버튼 상태를 그릴 때 쓴다."""
    claim = get_final_level_claim(db, current_user)
    return RewardStatusOut(
        final_level=settings.final_level,
        current_level=current_level(current_user),
        eligible=is_eligible(current_user, settings),
        reward_amount=settings.final_level_reward_amount,
        claim=RewardClaimOut.model_validate(claim) if claim else None,
    )


@router.post("/final-level/claim", response_model=RewardClaimOut)
def claim_final_level(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> RewardClaimOut:
    """최종 레벨 보상을 신청한다 → pending 1건 생성.

    자격 미달이면 403(not_eligible), 이미 신청했으면 409(already_claimed),
    노출 스위치가 꺼져 있으면 409(reward_closed).
    """
    try:
        claim = claim_final_level_reward(db, current_user, settings)
    except RewardError as exc:
        if exc.code == "not_eligible":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN, detail=exc.code
            ) from exc
        # already_claimed, reward_closed
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=exc.code
        ) from exc
    return RewardClaimOut.model_validate(claim)
