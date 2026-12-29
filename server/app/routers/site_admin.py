"""기관 분리 — 계정 범위 조회(/api/admin/scope)와 기관 관리(/api/admin/sites, 슈퍼 전용).

기관 관리자 계정을 만드는 일은 여기 없다 — 비밀번호가 한 번만 표시되므로 터미널
(app/scripts/sites.py)에 남겨 두었다. 바꾸는 동작마다 감사 로그 한 줄을 남긴다.
"""
import logging
import re

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import get_current_admin
from app.core.scope import (
    kind,
    no_site_clause,
    normalize_site_code,
    require_super,
    shows_reward_claims,
    site_gate,
)
from app.models.app_setting import NO_SITE_ALERT_EMAILS, AppSetting
from app.models.invite_code import InviteCode
from app.models.site import Site, UserSite
from app.models.user import User
from app.schemas.admin import (
    AdminAlertEmailsRequest,
    AdminNoSiteOut,
    AdminScopeOut,
    AdminSiteBrief,
    AdminSiteCreateRequest,
    AdminSiteItem,
    AdminSiteMemberOut,
    AdminSiteMemberRequest,
    AdminSiteUpdateRequest,
)

audit = logging.getLogger("cheddar.audit")

router = APIRouter(
    prefix="/api/admin",
    tags=["admin-sites"],
    dependencies=[Depends(get_current_admin), Depends(site_gate)],
)


@router.get("/scope", response_model=AdminScopeOut)
def my_scope(
    db: Session = Depends(get_db), admin: User = Depends(get_current_admin)
) -> AdminScopeOut:
    """로그인한 관리자 계정의 종류 — 화면이 메뉴와 '○○ 포함' 체크박스를 그리는 데 쓴다.

    기관 계정에게는 자기 기관만 알려 준다(다른 기관이 있다는 것도 알려 주지 않는다).
    """
    k = kind(admin)
    if k == "site":
        site = db.get(Site, admin.admin_site_code)
        return AdminScopeOut(
            kind=k,
            site=AdminSiteBrief(code=site.code, name=site.name),
            show_reward_claims=shows_reward_claims(db, admin),
        )
    sites = db.execute(select(Site).order_by(Site.created_at, Site.code)).scalars()
    return AdminScopeOut(
        kind=k,
        sites=[AdminSiteBrief(code=s.code, name=s.name) for s in sites],
        show_reward_claims=True,
    )


def _clean_emails(emails: list[str]) -> list[str]:
    out = list(dict.fromkeys(e.strip() for e in emails if e.strip()))
    for e in out:
        if not re.fullmatch(r"[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>]+", e):
            raise HTTPException(status.HTTP_400_BAD_REQUEST, f"메일 주소가 아니에요: {e}")
    if len(",".join(out)) > 500:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "메일 주소가 너무 많아요.")
    return out


def _site_item(db: Session, site: Site) -> AdminSiteItem:
    member_count = db.scalar(
        select(func.count())
        .select_from(UserSite)
        .join(User, User.id == UserSite.user_id)
        .where(UserSite.site_code == site.code, User.deleted_at.is_(None))
    ) or 0
    admins = db.execute(
        select(User.user_id)
        .where(User.admin_site_code == site.code, User.is_admin.is_(True))
        .order_by(User.id)
    ).scalars()
    codes = db.execute(
        select(InviteCode.code)
        .where(InviteCode.site_code == site.code)
        .order_by(InviteCode.id)
    ).scalars()
    return AdminSiteItem(
        code=site.code,
        name=site.name,
        member_count=member_count,
        admin_accounts=list(admins),
        invite_codes=list(codes),
        alert_emails=[e for e in site.alert_emails.split(",") if e],
        created_at=site.created_at,
    )


@router.get(
    "/sites", response_model=list[AdminSiteItem], dependencies=[Depends(require_super)]
)
def list_sites(db: Session = Depends(get_db)) -> list[AdminSiteItem]:
    sites = db.execute(select(Site).order_by(Site.created_at, Site.code)).scalars().all()
    return [_site_item(db, s) for s in sites]


def _no_site(db: Session) -> AdminNoSiteOut:
    count = db.scalar(
        select(func.count()).select_from(User).where(User.deleted_at.is_(None), no_site_clause())
    ) or 0
    saved = db.get(AppSetting, NO_SITE_ALERT_EMAILS)
    return AdminNoSiteOut(member_count=count, alert_emails=[e for e in (saved.value if saved else "").split(",") if e])


@router.get("/no-site", response_model=AdminNoSiteOut, dependencies=[Depends(require_super)])
def no_site(db: Session = Depends(get_db)) -> AdminNoSiteOut:
    return _no_site(db)


@router.put("/no-site/alert-emails", response_model=AdminNoSiteOut)
def set_no_site_alert_emails(
    body: AdminAlertEmailsRequest,
    db: Session = Depends(get_db),
    admin: User = Depends(require_super),
) -> AdminNoSiteOut:
    """기관 없는 회원의 위험 신호 알림을 받을 메일. 기관 회원의 알림은 여기로 오지 않는다."""
    emails = _clean_emails(body.alert_emails)
    db.merge(AppSetting(key=NO_SITE_ALERT_EMAILS, value=",".join(emails)))
    db.commit()
    audit.info("no_site.alert_emails count=%s by=%s", len(emails), admin.user_id)
    return _no_site(db)


@router.post(
    "/sites", response_model=AdminSiteItem, status_code=status.HTTP_201_CREATED
)
def create_site(
    body: AdminSiteCreateRequest,
    db: Session = Depends(get_db),
    admin: User = Depends(require_super),
) -> AdminSiteItem:
    try:
        code = normalize_site_code(body.code)
    except ValueError as e:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e)) from None
    name = body.name.strip()
    if not name:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "기관 이름을 입력해 주세요.")
    if db.get(Site, code) is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "이미 있는 기관 코드예요.")
    site = Site(code=code, name=name)
    db.add(site)
    db.commit()
    db.refresh(site)
    audit.info("site.create code=%s name=%s by=%s", code, name, admin.user_id)
    return _site_item(db, site)


@router.patch("/sites/{code}", response_model=AdminSiteItem)
def update_site(
    code: str,
    body: AdminSiteUpdateRequest,
    db: Session = Depends(get_db),
    admin: User = Depends(require_super),
) -> AdminSiteItem:
    site = db.get(Site, code)
    if site is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Site not found")
    # 보내지 않은 칸(None)은 그대로 둔다
    if body.name is not None:
        name = body.name.strip()
        if not name:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "기관 이름을 입력해 주세요.")
        site.name = name
        audit.info("site.rename code=%s name=%s by=%s", code, name, admin.user_id)
    if body.alert_emails is not None:
        emails = _clean_emails(body.alert_emails)
        site.alert_emails = ",".join(emails)
        audit.info("site.alert_emails code=%s count=%s by=%s", code, len(emails), admin.user_id)
    db.commit()
    db.refresh(site)
    return _site_item(db, site)


@router.put("/sites/members/{member_id}", response_model=AdminSiteMemberOut)
def set_member_site(
    member_id: int,
    body: AdminSiteMemberRequest,
    db: Session = Depends(get_db),
    admin: User = Depends(require_super),
) -> AdminSiteMemberOut:
    """회원을 다른 기관으로 옮기거나(site_code) 기관에서 뗀다(None)."""
    user = db.get(User, member_id)
    if user is None or user.deleted_at is not None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found")
    site_code = None
    if body.site_code:
        try:
            site_code = normalize_site_code(body.site_code)
        except ValueError as e:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e)) from None
        if db.get(Site, site_code) is None:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "없는 기관이에요.")
    before = set_user_site(db, user.id, site_code)
    db.commit()
    audit.info(
        "site.member user=%s(%s) %s -> %s by=%s",
        user.id, user.user_id, before, site_code, admin.user_id,
    )
    return AdminSiteMemberOut(id=user.id, user_id=user.user_id, site_code=site_code)


def set_user_site(db: Session, user_id: int, site_code: str | None) -> str | None:
    """회원의 기관을 바꾼다(커밋은 부르는 쪽). 이전 기관 코드를 돌려준다."""
    row = db.get(UserSite, user_id)
    before = row.site_code if row else None
    if site_code is None:
        if row is not None:
            db.delete(row)
    elif row is None:
        db.add(UserSite(user_id=user_id, site_code=site_code))
    else:
        row.site_code = site_code
    return before
