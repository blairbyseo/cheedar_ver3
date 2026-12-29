"""화면에서 바꾸는 설정 값(이름 → 값). 지금은 '기관 없는 회원'의 알림 메일 하나뿐이다."""
from sqlalchemy import String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base

NO_SITE_ALERT_EMAILS = "no_site_alert_emails"  # 쉼표 구분. 기관마다의 주소는 sites.alert_emails


class AppSetting(Base):
    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(60), primary_key=True)
    value: Mapped[str] = mapped_column(Text, nullable=False)
