"""기관 분리 — 기관(Site)과 회원 ↔ 기관 연결(UserSite).

한 서비스(DB·서버 하나)를 여러 기관이 같이 쓰되 관리자 화면에서 서로의 회원이
섞이지 않게 하는 장치다. 범위 판정은 전부 app/core/scope.py 한 곳에서 한다.

- Site      기관 1곳. code 는 'ssg' 같은 짧은 영문 키.
- UserSite  회원이 어느 기관 소속인지. **행이 없으면 '기관 없음(기존 회원)'** 이다.
            users 표에 열을 더하지 않고 따로 둔 이유가 이것이다.

회원은 가입할 때 쓴 초대코드(invite_codes.site_code)로 기관에 붙는다.
관리자 계정의 종류는 users.admin_role / users.admin_site_code 가 정한다.
"""
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class Site(Base):
    __tablename__ = "sites"

    # 소문자·숫자·밑줄만 (마이그레이션 0038 의 CHECK 와 scope.normalize_site_code 가 강제)
    code: Mapped[str] = mapped_column(String(40), primary_key=True)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    # 이 기관 회원의 위험 신호 알림을 받을 메일(쉼표 구분). 비어 있으면 기본 수신자에게 간다
    alert_emails: Mapped[str] = mapped_column(String(500), nullable=False, default="", server_default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class UserSite(Base):
    __tablename__ = "user_sites"

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    site_code: Mapped[str] = mapped_column(
        ForeignKey("sites.code"), nullable=False, index=True
    )
    tagged_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
