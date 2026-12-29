"""위험 신호(SafetyEvent) 알림 메일 — 대화와 설문이 같이 쓴다.

메일에는 회원 이름·출처·정도·시각만 넣는다. 대화 내용과 설문 답은 넣지 않는다.
보낸 결과는 이벤트 description 끝에 mail=sent|failed 로 남겨 관리자 화면에서 보이게 한다.
"""
import html
import logging

from sqlalchemy import select

from app.core.config import get_settings
from app.core.database import SessionLocal
from app.models.safety import RiskLevel, SafetyEvent
from app.models.site import Site, UserSite
from app.models.user import User
from app.services import mail
from app.services.record_dates import KST

logger = logging.getLogger(__name__)

# 메일을 보내는 신호. 섭식·정신증 등 다른 설문 신호는 지금처럼 관리자 화면에만 뜬다.
ALERT_LABELS = {
    "chat_suicide_urgent": "대화 — 자살 방법·계획·시도 언급",
    "chat_suicide_concern": "대화 — 죽고 싶다는 표현",
    "survey_suicide_acute": "설문 — 지금도 자살 생각이 있다고 답함",
    "survey_suicide_screen": "설문 — 자살 관련 문항에 '예'",
}
_LEVEL_LABELS = {RiskLevel.CRITICAL: "위급", RiskLevel.HIGH: "높음"}


def send_alert(event_id: int) -> None:
    """이벤트 한 건의 메일을 보낸다. 요청이 끝난 뒤 따로 돌므로 DB 세션을 새로 연다."""
    try:
        with SessionLocal() as db:
            event = db.get(SafetyEvent, event_id)
            if event is None or event.detected_category not in ALERT_LABELS:
                return
            user = db.get(User, event.user_id)
            site = db.scalar(
                select(Site.name)
                .join(UserSite, UserSite.site_code == Site.code)
                .where(UserSite.user_id == event.user_id)
            )
            settings = get_settings()
            level = _LEVEL_LABELS.get(event.risk_level, event.risk_level.value)
            name = html.escape(f"{user.nickname or '이름 없음'} ({user.user_id})")
            when = event.created_at
            if when.tzinfo is not None:
                when = when.astimezone(KST)
            rows = [
                ("회원", name),
                ("기관", html.escape(site) if site else "없음"),
                ("내용", ALERT_LABELS[event.detected_category]),
                ("정도", level),
                ("시각", when.strftime("%Y-%m-%d %H:%M")),
            ]
            body = "".join(f"<p>{k}: {v}</p>" for k, v in rows)
            body += f'<p><a href="{settings.admin_url}/users/{user.id}">관리자 화면에서 보기</a></p>'
            body += "<p>자동으로 판정한 결과라 실제와 다를 수 있습니다.</p>"
            sent = mail.send(settings.safety_alert_recipients, f"[체다] 위험 신호 알림 ({level})", body)
            event.description = f"{event.description or ''}; mail={'sent' if sent else 'failed'}"
            db.commit()
    except Exception:  # noqa: BLE001
        logger.exception("위험 신호 알림 실패: event_id=%s", event_id)
