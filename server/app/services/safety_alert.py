"""위험 신호(SafetyEvent) 알림 메일 — 대화와 설문이 같이 쓴다.

담는 내용은 마음일기 위기 알림과 같다(2026-12-29 유빈): 누구인지(성별·나이), 정도, 그때까지의 대화.
체다에는 실명 칸이 없어 닉네임과 아이디를 쓴다. 대화가 세션으로 나뉘지 않아 최근 하루, 최대 20개만 싣는다.
받는 사람은 관리자 '기관 관리' 화면에 적어 둔 주소다. 기관 회원은 그 기관의 것, 기관 없는 회원은 '기관 없는 회원' 줄의 것.
주소를 적지 않은 기관의 알림이 다른 곳으로 넘어가지 않는다(기본 수신자 없음, 2026-12-29 유빈).
적어 둔 주소가 없으면 메일 없이 관리자 화면에만 남는다(mail=none).
보낸 결과는 이벤트 description 끝에 mail=sent|failed|none 으로 남겨 관리자 화면에서 보이게 한다.
"""
import html
import logging
import re
import time
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import SessionLocal
from app.models.app_setting import NO_SITE_ALERT_EMAILS, AppSetting
from app.models.chat import ChatMessage, ChatRole
from app.models.safety import RiskLevel, SafetyEvent
from app.models.site import Site, UserSite
from app.models.user import User
from app.services import mail
from app.services.motivation import latest_completed_survey
from app.services.record_dates import KST

logger = logging.getLogger(__name__)

RETRY_WAITS_S = (0, 5, 30)
# 이만큼 지나도 보낸 표시가 없으면 도중에 서버가 꺼진 것으로 본다(다시 시도하는 시간보다 길게)
_IN_FLIGHT = timedelta(minutes=3)

# 메일을 보내는 신호. 섭식·정신증 등 다른 설문 신호는 지금처럼 관리자 화면에만 뜬다.
ALERT_LABELS = {
    "chat_suicide_urgent": "대화 — 자살 방법·계획·시도 언급",
    "chat_suicide_concern": "대화 — 자살 사고 표현",
    "survey_suicide_acute": "설문 — 현재 자살 사고 있음으로 응답",
    "survey_suicide_screen": "설문 — 자살 선별 문항 양성",
}
TALK_WINDOW, TALK_MAX = timedelta(hours=24), 20
_GENDERS = {"male": "남", "female": "여"}  # 설문 A-2
_LEVEL_LABELS = {RiskLevel.CRITICAL: "위급", RiskLevel.HIGH: "높음"}
_LEVEL_COLORS = {RiskLevel.CRITICAL: "#b3261e", RiskLevel.HIGH: "#b45309"}
_TITLE = "자살 위험 신호 감지"
_NOTICE = "자동 판정에 따라 발송된 메일입니다. 실제 위험 여부는 담당자의 확인이 필요합니다."


def _age(event: SafetyEvent) -> timedelta:
    when = event.created_at
    return datetime.now(timezone.utc) - (when if when.tzinfo else when.replace(tzinfo=timezone.utc))


def is_unsent(event: SafetyEvent) -> bool:
    """알림 메일이 나가지 않은 신호인지. 지금 보내는 중일 수 있는 것은 아니라고 본다."""
    mark = event.description or ""
    if "mail=sent" in mark:
        return False
    return "mail=" in mark or _age(event) > _IN_FLIGHT  # 실패했거나, 그때는 받을 곳이 없었다


def resend_missed() -> None:
    """서버가 뜰 때 한 번: 최근 24시간에 보내지 못한 알림을 다시 보낸다(발송 도중 재시작·메일 장애)."""
    if not mail.is_configured():
        logger.error("위험 신호 알림 메일을 보내는 계정이 비어 있음 — 관리자 화면에만 남는다")
    try:
        with SessionLocal() as db:
            events = db.scalars(
                select(SafetyEvent).where(
                    SafetyEvent.detected_category.in_(ALERT_LABELS),
                    SafetyEvent.is_resolved.is_(False),
                    SafetyEvent.created_at >= datetime.now(timezone.utc) - timedelta(hours=24),
                )
            ).all()
            missed = [event.id for event in events if "mail=sent" not in (event.description or "")]
        for event_id in missed:
            send_alert(event_id)
    except Exception:  # noqa: BLE001 — 이것 때문에 서버가 못 뜨면 안 된다
        logger.exception("보내지 못한 알림을 다시 보내지 못함")


def _identity(db: Session, user: User) -> str:
    """"닉네임 (여 · 34세) · 아이디 kim". 모르는 값은 뺀다."""
    survey = latest_completed_survey(db, user.id)
    gender = _GENDERS.get((survey.answers or {}).get("A-2")) if survey else None
    known = " · ".join(v for v in (gender, f"{user.age}세" if user.age else None) if v)
    return f"{user.nickname or '닉네임 없음'}{f' ({known})' if known else ''} · 아이디 {user.user_id}"


def _talk(db: Session, message_id: int) -> list[tuple[str, str]]:
    """신호가 잡힌 말까지의 대화 [(누가, 말)]. 맨 끝이 신호가 잡힌 말이다. 그 뒤의 말과 답은 넣지 않는다."""
    last = db.get(ChatMessage, message_id)
    if last is None:
        return []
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
    return [("회원" if m.role == ChatRole.user else "체다", m.text) for m in reversed(rows)]


def _render(level: str, color: str, rows: list[tuple[str, str]], talk: list[tuple[str, str]], url: str) -> tuple[str, str]:
    """(HTML, 일반 글). 메일 앱은 <style> 을 버리는 곳이 많아 모양을 태그마다 적는다."""
    e = lambda v: html.escape(v).replace("\n", "<br>")  # noqa: E731
    quote = talk[-1][1] if talk else ""
    parts = [
        '<div style="max-width:560px;margin:0 auto;padding:8px 4px 24px;color:#222;line-height:1.6;word-break:keep-all;overflow-wrap:anywhere;'
        "font-family:-apple-system,'Apple SD Gothic Neo','Malgun Gothic',sans-serif;font-size:15px\">",
        f'<div style="display:inline-block;background:{color};color:#fff;font-size:13px;font-weight:700;'
        f'border-radius:4px;padding:2px 10px">{e(level)}</div>',
        f'<div style="font-size:20px;font-weight:700;line-height:1.4;margin:10px 0 12px">{_TITLE}</div>',
        '<table style="border-collapse:collapse;font-size:14px;line-height:1.6">',
        *(
            f'<tr><td style="color:#888;padding:2px 20px 2px 0;vertical-align:top;white-space:nowrap">{k}</td>'
            f'<td style="padding:2px 0">{e(v)}</td></tr>'
            for k, v in rows
        ),
        "</table>",
    ]
    if quote:
        parts.append(
            '<div style="color:#888;font-size:13px;margin-top:18px">해당 발화</div>'
            f'<div style="border-left:4px solid {color};background:#f7f5f0;padding:12px 16px;margin:6px 0 18px;'
            f'font-size:16px">{e(quote)}</div>'
        )
    parts.append(
        f'<div style="margin:20px 0"><a href="{url}" style="display:inline-block;background:#222;color:#fff;'
        'text-decoration:none;font-weight:700;border-radius:6px;padding:10px 18px">관리자 화면에서 확인</a></div>'
    )
    if len(talk) > 1:
        parts.append(
            '<div style="border-top:1px solid #e3e0d8;padding-top:16px;margin-top:24px;font-weight:700">'
            "최근 24시간 대화 내역</div>"
        )
        for who, said in talk:
            parts.append(
                f'<div style="margin-top:10px"><div style="color:#888;font-size:12px">{who}</div>'
                f"<div>{e(said)}</div></div>"
            )
    parts.append(f'<div style="color:#888;font-size:13px;margin-top:28px">{_NOTICE}</div></div>')

    text = [f"[{level}] {_TITLE}", *(f"{k}: {v}" for k, v in rows), ""]
    if quote:
        text += [f'해당 발화: "{quote}"', ""]
    text += [f"관리자 화면에서 확인: {url}", ""]
    if len(talk) > 1:
        text += ["최근 24시간 대화 내역", *(f"{who}: {said}" for who, said in talk), ""]
    return "".join(parts), "\n".join([*text, _NOTICE, ""])


def _send_with_retry(to: list[str], subject: str, body: str, text: str) -> bool:
    for wait in RETRY_WAITS_S if mail.is_configured() else (0,):
        time.sleep(wait)
        if mail.send(to, subject, body, text):
            return True
    return False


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
            when_text = when.astimezone(KST).strftime("%Y-%m-%d %H:%M")
            rows = [("구분", ALERT_LABELS[event.detected_category]), ("회원", _identity(db, user))]
            if site:
                rows.append(("기관", site.name))
            rows.append(("일시", when_text))
            body, text = _render(
                level,
                _LEVEL_COLORS.get(event.risk_level, "#666"),
                rows,
                _talk(db, event.message_id) if event.message_id else [],
                f"{settings.admin_url}/users/{user.id}",
            )
            no_site = None if site else db.get(AppSetting, NO_SITE_ALERT_EMAILS)
            saved = site.alert_emails if site else no_site.value if no_site else ""
            to = [e for e in saved.split(",") if e]
            where = f"[{site.name}] " if site else ""
            # 제목이 같으면 Gmail 이 앞 메일과 묶고 겹치는 대화를 접어 버린다 — 시각을 넣어 따로 뜨게 한다
            subject = f"{where}[체다] 위험 신호 알림 ({level}) {when_text[5:]}"
        # 보내는 동안(길면 1분 남짓)은 DB 연결을 잡고 있지 않는다
        result = "none" if not to else "sent" if _send_with_retry(to, subject, body, text) else "failed"
        with SessionLocal() as db:
            event = db.get(SafetyEvent, event_id)
            if event is not None:  # 그사이 탈퇴했으면 없다
                rest = re.sub(r"; mail=\w+", "", event.description or "")
                event.description = f"{rest}; mail={result}"
                db.commit()
    except Exception:  # noqa: BLE001
        logger.exception("위험 신호 알림 실패: event_id=%s", event_id)
