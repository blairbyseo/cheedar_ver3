"""위험 신호(SafetyEvent) 알림 메일 — 대화와 설문이 같이 쓴다.

담는 내용은 마음일기 위기 알림과 같다(2026-12-29 유빈): 누구인지(성별·나이), 정도, 그때까지의 대화.
체다에는 실명 칸이 없어 닉네임과 아이디를 쓴다. 대화가 세션으로 나뉘지 않아 최근 하루, 최대 20개만 싣는다.
받는 사람도 마음일기와 같다: 기관 회원이면 그 기관에 적어 둔 주소, 없으면 기본 수신자.
보낸 결과는 이벤트 description 끝에 mail=sent|failed 로 남겨 관리자 화면에서 보이게 한다.
"""
import html
import logging
from datetime import timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import SessionLocal
from app.models.chat import ChatMessage, ChatRole
from app.models.safety import RiskLevel, SafetyEvent
from app.models.site import Site, UserSite
from app.models.user import User
from app.services import mail
from app.services.motivation import latest_completed_survey
from app.services.record_dates import KST

logger = logging.getLogger(__name__)

# 메일을 보내는 신호. 섭식·정신증 등 다른 설문 신호는 지금처럼 관리자 화면에만 뜬다.
ALERT_LABELS = {
    "chat_suicide_urgent": "대화 — 자살 방법·계획·시도 언급",
    "chat_suicide_concern": "대화 — 죽고 싶다는 표현",
    "survey_suicide_acute": "설문 — 지금도 자살 생각이 있다고 답함",
    "survey_suicide_screen": "설문 — 자살 관련 문항에 '예'",
}
TALK_WINDOW, TALK_MAX = timedelta(hours=24), 20
_GENDERS = {"male": "남", "female": "여"}  # 설문 A-2
_LEVEL_LABELS = {RiskLevel.CRITICAL: "위급", RiskLevel.HIGH: "높음"}


def _identity(db: Session, user: User) -> str:
    """"닉네임 (여 · 34세) · 아이디: kim". 모르는 값은 뺀다."""
    survey = latest_completed_survey(db, user.id)
    gender = _GENDERS.get((survey.answers or {}).get("A-2")) if survey else None
    known = " · ".join(v for v in (gender, f"{user.age}세" if user.age else None) if v)
    name = f"{user.nickname or '닉네임 없음'}{f' ({known})' if known else ''} · 아이디: {user.user_id}"
    return html.escape(name)


def _talk(db: Session, message_id: int) -> str:
    """신호가 잡힌 말까지의 대화. 그 뒤의 말과 답은 넣지 않는다."""
    last = db.get(ChatMessage, message_id)
    if last is None:
        return ""
    rows = db.scalars(
        select(ChatMessage)
        .where(
            ChatMessage.user_id == last.user_id,
            ChatMessage.id <= last.id,
            ChatMessage.created_at >= last.created_at - TALK_WINDOW,
        )
        .order_by(ChatMessage.id.desc())
        .limit(TALK_MAX)
    ).all()
    lines = (f"{'회원' if m.role == ChatRole.user else '체다'}: {html.escape(m.text)}" for m in reversed(rows))
    return "<br>".join(line.replace("\n", "<br>") for line in lines)


def send_alert(event_id: int) -> None:
    """이벤트 한 건의 메일을 보낸다. 요청이 끝난 뒤 따로 돌므로 DB 세션을 새로 연다."""
    try:
        with SessionLocal() as db:
            event = db.get(SafetyEvent, event_id)
            if event is None or event.detected_category not in ALERT_LABELS:
                return
            user = db.get(User, event.user_id)
            site = db.scalar(
                select(Site)
                .join(UserSite, UserSite.site_code == Site.code)
                .where(UserSite.user_id == event.user_id)
            )
            settings = get_settings()
            level = _LEVEL_LABELS.get(event.risk_level, event.risk_level.value)
            when = event.created_at
            if when.tzinfo is None:
                when = when.replace(tzinfo=timezone.utc)
            rows = [
                ("회원", _identity(db, user)),
                ("기관", html.escape(site.name) if site else "없음"),
                ("내용", ALERT_LABELS[event.detected_category]),
                ("정도", level),
                ("시각", when.astimezone(KST).strftime("%Y-%m-%d %H:%M")),
            ]
            body = "".join(f"<p>{k}: {v}</p>" for k, v in rows)
            talk = _talk(db, event.message_id) if event.message_id else ""
            if talk:
                body += f"<p>{talk}</p>"
            body += f'<p><a href="{settings.admin_url}/users/{user.id}">관리자 화면에서 보기</a></p>'
            body += "<p>자동으로 판정한 결과라 실제와 다를 수 있습니다.</p>"
            # 기관 회원이면 그 기관의 수신자에게만. 기관이 정해 두지 않았으면 기본 수신자에게 — 알림을 버리지 않는다
            to = [e for e in site.alert_emails.split(",") if e] if site else []
            where = f"[{site.name}] " if site else ""
            sent = mail.send(to or settings.safety_alert_recipients, f"{where}[체다] 위험 신호 알림 ({level})", body)
            event.description = f"{event.description or ''}; mail={'sent' if sent else 'failed'}"
            db.commit()
    except Exception:  # noqa: BLE001
        logger.exception("위험 신호 알림 실패: event_id=%s", event_id)
