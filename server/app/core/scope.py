"""기관 분리 — "이 관리자 계정이 이 회원을 봐도 되는가"를 정하는 **유일한** 곳.

관리자 계정은 세 종류다 (kind()).

    site   기관 계정     자기 기관 회원만. 남의 회원은 주소를 알아도 404.
    staff  기존 운영팀   기관 회원은 기본으로 숨김. ?sites=ssg 처럼 고르면 함께 본다.
    super  슈퍼          운영팀과 같음 + 기관 관리.

지켜야 할 원칙
1. 범위 판정은 여기서만 한다. 라우트는 Scope.clause() / Scope.can_see() 만 쓴다.
   화면에서 메뉴를 숨기는 것은 편의일 뿐 경계가 아니다.
2. 기관 계정의 제한은 **보안 경계**, 운영팀의 '기본 숨김'은 **화면 정리**다.
   그래서 운영팀은 can_see() 가 언제나 참이고, 기관 계정은 어떤 경로로도 못 본다.
3. 남의 회원은 403 이 아니라 404 다 — 있다는 사실도 알려 주지 않는다.
4. 새 엔드포인트는 기본이 '닫힘'이다. 기관 계정에게 열 경로만 SITE_OPEN 에 적는다.
   적지 않은 /api/admin/* 경로는 site_gate 가 403 으로 막는다
   (tests/test_site_scope.py 의 전 라우트 순회 테스트가 이것을 강제한다).
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from fastapi import Depends, HTTPException, Query, Request, status
from sqlalchemy import or_, select, true
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import get_current_admin
from app.models.site import UserSite
from app.models.user import User
from app.services.reward_visibility import is_reward_visible

_SITE_CODE_RE = re.compile(r"^[a-z0-9_]+$")


def normalize_site_code(raw: str) -> str:
    """기관 코드를 저장·비교용 형태(소문자, 앞뒤 공백 없음)로. 형식이 틀리면 ValueError."""
    code = (raw or "").strip().lower()
    if not _SITE_CODE_RE.match(code) or len(code) > 40:
        raise ValueError("기관 코드는 영문 소문자·숫자·밑줄만 쓸 수 있어요.")
    return code


def kind(account: User) -> str:
    """계정 종류: 'site' | 'staff' | 'super'. 관리자 화면이 메뉴를 가를 때도 이 값을 읽는다."""
    return account.admin_kind


def _members(*site_codes: str):
    """그 기관(들)에 속한 회원 id 서브쿼리. 인자가 없으면 '어느 기관이든 속한 회원'."""
    stmt = select(UserSite.user_id)
    if site_codes:
        stmt = stmt.where(UserSite.site_code.in_(site_codes))
    return stmt


def no_site_clause(col=User.id):
    """기관에 속하지 않은(기존) 회원만 — 구글시트 동기화 등 화면 밖 경로가 쓴다."""
    return col.not_in(_members())


def peer_clause(db: Session, user: User, col=User.id):
    """회원 앱 쪽: 나와 같은 묶음(같은 기관, 또는 둘 다 기관 없음)의 회원만. 랭킹이 쓴다."""
    site_code = site_of(db, user.id)
    return col.in_(_members(site_code)) if site_code else no_site_clause(col)


def site_of(db: Session, user_id: int) -> str | None:
    return db.scalar(select(UserSite.site_code).where(UserSite.user_id == user_id))


@dataclass(frozen=True)
class Scope:
    """한 요청에서의 열람 범위. 라우트는 `scope: Scope = Depends(get_scope)` 로 받는다."""

    account: User
    # 운영팀·슈퍼가 "함께 보겠다"고 고른 기관 코드들 (?sites=ssg,kdj). 기관 계정에게는 뜻이 없다.
    include: tuple[str, ...] = ()

    @property
    def kind(self) -> str:
        return kind(self.account)

    def clause(self, col=User.id, *, unrestricted: bool = False):
        """목록·집계 쿼리에 붙일 조건. col 은 회원 id 가 든 열(User.id, Meal.user_id …).

        unrestricted=True 는 "대상을 이미 정한" 조회용 — 운영팀에게는 제한 없음.
        기관 계정에게는 그래도 자기 기관으로 제한된다(보안 경계는 풀리지 않는다).
        """
        if self.kind == "site":
            return col.in_(_members(self.account.admin_site_code))
        if unrestricted:
            return true()
        if self.include:
            return or_(no_site_clause(col), col.in_(_members(*self.include)))
        return no_site_clause(col)

    def can_see(self, db: Session, user_id: int) -> bool:
        """이 계정이 그 회원의 상세·하위 자원을 봐도 되는가. 운영팀·슈퍼는 언제나 참."""
        if self.kind != "site":
            return True
        return site_of(db, user_id) == self.account.admin_site_code

    def require(self, db: Session, user_id: int, detail: str = "Not found") -> None:
        """볼 수 없는 회원의 자원이면 404 (403 이 아니다 — 존재를 알려 주지 않는다)."""
        if not self.can_see(db, user_id):
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail)


def get_scope(
    sites: str | None = Query(
        default=None,
        description="운영팀·슈퍼 전용: 함께 볼 기관 코드(쉼표로 구분). 비우면 기관 회원은 숨긴다.",
    ),
    admin: User = Depends(get_current_admin),
) -> Scope:
    include: list[str] = []
    for raw in (sites or "").split(","):
        try:
            include.append(normalize_site_code(raw))
        except ValueError:
            continue  # 빈 칸·이상한 값은 무시 (없는 기관 코드는 아무도 안 걸릴 뿐이다)
    return Scope(account=admin, include=tuple(dict.fromkeys(include)))


# -- 기관 계정에게 여는 경로 (허용 목록) -------------------------------------
# (메서드, 라우트 경로 틀). 여기 없는 /api/admin/* 경로는 기관 계정에게 403.
# 여는 경로는 반드시 Scope.clause() 로 목록을 가르거나, {user_id} 를 site_gate 가 검사하거나,
# 다른 id 로 찾은 자원의 주인을 Scope.require() 로 검사해야 한다.
_A = "/api/admin"
SITE_OPEN: frozenset[tuple[str, str]] = frozenset(
    {
        # 대시보드·건강 모니터 (자기 기관 회원만으로 계산)
        # 내 계정 종류 (화면이 메뉴를 가르는 데 쓴다)
        ("GET", f"{_A}/scope"),
        ("GET", f"{_A}/stats/dashboard"),
        ("GET", f"{_A}/health/overview"),
        ("GET", f"{_A}/analytics/activity-weekly"),
        ("GET", f"{_A}/analytics/record-frequency"),
        ("GET", f"{_A}/analytics/page-time"),
        ("GET", f"{_A}/analytics/user-flow"),
        # 회원 관리·상세
        ("GET", f"{_A}/users"),
        ("GET", f"{_A}/users/export"),
        ("GET", f"{_A}/users/{{user_id}}"),
        ("GET", f"{_A}/users/{{user_id}}/meals"),
        ("GET", f"{_A}/users/{{user_id}}/chat-messages"),
        ("GET", f"{_A}/users/{{user_id}}/survey-responses"),
        ("GET", f"{_A}/users/{{user_id}}/health"),
        ("GET", f"{_A}/users/{{user_id}}/sleep-raw"),
        ("GET", f"{_A}/users/{{user_id}}/reference-sleep"),
        ("GET", f"{_A}/users/{{user_id}}/points"),
        ("GET", f"{_A}/users/{{user_id}}/motivation"),
        # 위험 알림
        ("GET", f"{_A}/safety-events"),
        ("GET", f"{_A}/users/{{user_id}}/safety-events"),
        ("PATCH", f"{_A}/safety-events/{{event_id}}"),
        # 리워드 신청(현금 보상 노출 스위치가 켜져 있을 때만 — site_gate)·문의
        ("GET", f"{_A}/reward-claims"),
        ("PATCH", f"{_A}/reward-claims/{{claim_id}}"),
        ("GET", f"{_A}/inquiries"),
        ("PATCH", f"{_A}/inquiries/{{inquiry_id}}"),
    }
)
# 일부러 닫아 둔 것: 회원 강제 탈퇴(POST users/{user_id}/withdraw — 되돌릴 수 없어 운영팀만),
# 초대코드, 구글시트 바로가기(/links), 기관 관리(/sites), 현금 보상 노출 스위치(/reward-visibility).


def shows_reward_claims(db: Session, account: User) -> bool:
    """이 계정에게 '현금 보상 신청' 화면을 여는가. 기관 계정에게는 보상을 보일 때만 연다."""
    return kind(account) != "site" or is_reward_visible(db)


def site_gate(
    request: Request,
    db: Session = Depends(get_db),
    admin: User = Depends(get_current_admin),
) -> None:
    """/api/admin/* 라우터 전체에 거는 문지기. 기관 계정일 때만 일한다.

    1) 허용 목록(SITE_OPEN)에 없는 경로 → 403
    2) 현금 보상 노출 스위치가 꺼져 있을 때의 보상 신청 경로 → 403
    3) 경로에 {user_id} 가 있는데 자기 기관 회원이 아님 → 404
    """
    if kind(admin) != "site":
        return
    route = request.scope.get("route")
    path = getattr(route, "path", None)
    if (request.method, path) not in SITE_OPEN:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not available for site accounts")
    if path.startswith(f"{_A}/reward-claims") and not shows_reward_claims(db, admin):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Not available for site accounts")
    raw_user_id = request.path_params.get("user_id")
    if raw_user_id is not None:
        try:
            user_id = int(raw_user_id)
        except (TypeError, ValueError):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found") from None
        Scope(account=admin).require(db, user_id, "User not found")


def require_staff(admin: User = Depends(get_current_admin)) -> User:
    """운영팀·슈퍼만 (기관 계정 403). 전 회원을 가로지르는 화면에 건다."""
    if kind(admin) == "site":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Staff only")
    return admin


def require_super(admin: User = Depends(get_current_admin)) -> User:
    """슈퍼만. 기관 관리처럼 범위 자체를 바꾸는 동작에 건다."""
    if kind(admin) != "super":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Super only")
    return admin
