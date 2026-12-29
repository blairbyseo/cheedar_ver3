"""Gmail SMTP 발송 — 마음일기(api/patient/mail.py)에서 옮겼다. 지금은 위험 신호 알림에만 쓴다.

설정이 없거나 실패해도 예외를 던지지 않고 False 를 돌려준다. 메일 때문에 회원 요청이 실패하면 안 된다.
"""
import html
import logging
import re
import smtplib
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid

from app.core.config import get_settings

logger = logging.getLogger(__name__)


SENDER_NAME = "체다 알림"


def _plain(html_body: str) -> str:
    """HTML 본문의 일반 글 판. HTML 만 보낸 첫 시험이 스팸함으로 가서 함께 보낸다(2026-12-29)."""
    text = re.sub(r'<a href="([^"]+)">(.*?)</a>', r"\2: \1", html_body)
    text = re.sub(r"<br>|</p>", "\n", text)
    return html.unescape(re.sub(r"<[^>]+>", "", text)).strip() + "\n"


def send(to: list[str], subject: str, html_body: str) -> bool:
    s = get_settings()
    if not s.gmail_smtp_user or not s.gmail_smtp_password or not to:
        logger.warning("메일 설정이 없어 보내지 않음: subject=%r", subject)
        return False
    try:
        msg = EmailMessage()
        msg["From"] = formataddr((SENDER_NAME, s.gmail_smtp_user))
        msg["To"] = ", ".join(to)
        msg["Subject"] = subject
        msg["Date"] = formatdate(localtime=True)
        msg["Message-ID"] = make_msgid(domain="cheddar-care.com")
        msg.set_content(_plain(html_body))
        msg.add_alternative(f'<html lang="ko"><body>{html_body}</body></html>', subtype="html")
        with smtplib.SMTP("smtp.gmail.com", 587, timeout=20) as server:
            server.starttls()
            server.login(s.gmail_smtp_user, s.gmail_smtp_password)
            server.send_message(msg, s.gmail_smtp_user, to)
    except Exception as err:  # noqa: BLE001
        logger.error("메일 발송 실패: %s: %s", type(err).__name__, err)
        return False
    return True
