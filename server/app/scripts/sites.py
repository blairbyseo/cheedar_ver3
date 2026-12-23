"""기관 분리 운영 도구 — 화면 없이도 기관·계정·소속을 다룬다.

사용법 (Docker 환경): docker exec cheddar-backend python -m app.scripts.sites <명령> …

    list-sites
    add-site ssg "신세계병원"
    set-site ssg --name "신세계병원 정신건강의학과"
    add-invite ssg [--code SSG123] [--label "신세계병원 환자"] [--max-uses 50]
    add-admin ssg_admin --site ssg        기관 관리자 계정을 새로 만든다 (비밀번호 1회 표시)
    add-admin boss --role super           슈퍼 계정을 새로 만든다
    set-admin <아이디> --site ssg          있는 계정을 기관 관리자로
    set-admin <아이디> --role super|staff  있는 계정을 슈퍼/운영팀으로 (기관은 뗀다)
    tag-user <아이디> --site ssg           회원을 기관에 붙인다
    tag-user <아이디> --none               회원을 기관에서 뗀다

비밀번호는 add-admin 이 만들 때 **한 번만** 나온다. --password-file 로 받으면 화면에
찍지 않고 그 파일에만 쓴다(그 파일은 git 에 올리지 말 것).
"""
from __future__ import annotations

import argparse
import secrets
import sys
from pathlib import Path

from sqlalchemy import func, select

from app.core.database import SessionLocal
from app.core.scope import normalize_site_code
from app.core.security import hash_password
from app.models.invite_code import InviteCode, normalize_code
from app.models.site import Site, UserSite
from app.models.user import User
from app.routers.site_admin import set_user_site


class Fail(Exception):
    pass


def _user(db, user_id: str) -> User:
    user = (
        db.execute(select(User).where(func.lower(User.user_id) == user_id.lower()))
        .scalars()
        .first()
    )
    if user is None or user.deleted_at is not None:
        raise Fail(f"계정을 찾지 못했습니다: {user_id!r}")
    return user


def _site(db, raw: str) -> Site:
    try:
        code = normalize_site_code(raw)
    except ValueError as e:
        raise Fail(str(e)) from None
    site = db.get(Site, code)
    if site is None:
        raise Fail(f"없는 기관입니다: {code!r} (먼저 add-site)")
    return site


def list_sites(db, args) -> None:
    sites = db.execute(select(Site).order_by(Site.created_at, Site.code)).scalars().all()
    if not sites:
        print("기관이 없습니다.")
    for s in sites:
        members = db.scalar(
            select(func.count()).select_from(UserSite).where(UserSite.site_code == s.code)
        )
        admins = db.execute(
            select(User.user_id).where(User.admin_site_code == s.code, User.is_admin.is_(True))
        ).scalars().all()
        codes = db.execute(
            select(InviteCode.code).where(InviteCode.site_code == s.code)
        ).scalars().all()
        print(f"{s.code}\t{s.name}\t회원 {members}명")
        print(f"  관리자 계정: {', '.join(admins) or '-'}")
        print(f"  초대코드:   {', '.join(codes) or '-'}")
    supers = db.execute(
        select(User.user_id).where(
            User.is_admin.is_(True), User.admin_role == "super", User.admin_site_code.is_(None)
        )
    ).scalars().all()
    print(f"슈퍼 계정: {', '.join(supers) or '-'}")


def add_site(db, args) -> None:
    try:
        code = normalize_site_code(args.code)
    except ValueError as e:
        raise Fail(str(e)) from None
    if db.get(Site, code) is not None:
        raise Fail(f"이미 있는 기관 코드입니다: {code!r}")
    db.add(Site(code=code, name=args.name.strip()))
    db.commit()
    print(f"기관을 만들었습니다: {code} ({args.name.strip()})")


def set_site(db, args) -> None:
    site = _site(db, args.code)
    site.name = args.name.strip()
    db.commit()
    print(f"기관 이름을 바꿨습니다: {site.code} → {site.name}")


def add_invite(db, args) -> None:
    site = _site(db, args.site)
    code = normalize_code(args.code or f"{site.code}-{secrets.token_hex(3)}")
    if not 4 <= len(code) <= 40:
        raise Fail("코드는 4~40자여야 합니다.")
    if db.execute(select(InviteCode.id).where(InviteCode.code == code)).first():
        raise Fail(f"이미 있는 초대코드입니다: {code}")
    db.add(
        InviteCode(
            code=code,
            label=args.label or f"{site.name} 가입용",
            max_uses=args.max_uses,
            site_code=site.code,
        )
    )
    db.commit()
    print(f"기관 초대코드를 만들었습니다: {code} → {site.code} ({site.name})")


def _apply_admin(db, user: User, args) -> str:
    """--site / --role 을 계정에 반영하고, 바뀐 뒤의 종류를 사람이 읽을 말로 돌려준다."""
    if args.site:
        site = _site(db, args.site)
        user.admin_site_code = site.code
        user.admin_role = "staff"
        label = f"기관 계정 ({site.code}, {site.name})"
    else:
        user.admin_site_code = None
        user.admin_role = args.role
        label = "슈퍼" if args.role == "super" else "운영팀(staff)"
    user.is_admin = True
    return label


def add_admin(db, args) -> None:
    exists = db.execute(
        select(User.id).where(func.lower(User.user_id) == args.user_id.lower())
    ).first()
    if exists:
        raise Fail(f"이미 있는 아이디입니다: {args.user_id!r} (있는 계정이면 set-admin)")
    password = secrets.token_urlsafe(12)
    user = User(user_id=args.user_id, password_hash=hash_password(password), onboarded=True)
    label = _apply_admin(db, user, args)
    db.add(user)
    db.commit()
    print(f"관리자 계정을 만들었습니다: {user.user_id} — {label}")
    if args.password_file:
        path = Path(args.password_file)
        path.write_text(f"{user.user_id}\t{password}\n", encoding="utf-8")
        path.chmod(0o600)
        print(f"비밀번호는 {path} 에만 썼습니다. 다시 볼 수 없습니다.")
    else:
        print(f"비밀번호(지금 한 번만 표시): {password}")


def set_admin(db, args) -> None:
    user = _user(db, args.user_id)
    label = _apply_admin(db, user, args)
    db.commit()
    print(f"{user.user_id} → {label}")


def tag_user(db, args) -> None:
    user = _user(db, args.user_id)
    site_code = None if args.none else _site(db, args.site).code
    before = set_user_site(db, user.id, site_code)
    db.commit()
    print(f"{user.user_id}: 기관 {before or '없음'} → {site_code or '없음'}")


def _admin_target(p: argparse.ArgumentParser) -> None:
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--site", help="이 기관의 관리자 계정으로")
    g.add_argument("--role", choices=["staff", "super"], help="운영팀 또는 슈퍼로")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="기관 분리 운영 도구")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("list-sites").set_defaults(func=list_sites)

    p = sub.add_parser("add-site")
    p.add_argument("code")
    p.add_argument("name")
    p.set_defaults(func=add_site)

    p = sub.add_parser("set-site")
    p.add_argument("code")
    p.add_argument("--name", required=True)
    p.set_defaults(func=set_site)

    p = sub.add_parser("add-invite")
    p.add_argument("site")
    p.add_argument("--code")
    p.add_argument("--label")
    p.add_argument("--max-uses", type=int)
    p.set_defaults(func=add_invite)

    p = sub.add_parser("add-admin")
    p.add_argument("user_id")
    _admin_target(p)
    p.add_argument("--password-file")
    p.set_defaults(func=add_admin)

    p = sub.add_parser("set-admin")
    p.add_argument("user_id")
    _admin_target(p)
    p.set_defaults(func=set_admin)

    p = sub.add_parser("tag-user")
    p.add_argument("user_id")
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--site")
    g.add_argument("--none", action="store_true")
    p.set_defaults(func=tag_user)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    with SessionLocal() as db:
        try:
            args.func(db, args)
        except Fail as e:
            print(f"[오류] {e}", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
