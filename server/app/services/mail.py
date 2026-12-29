"""Gmail SMTP 발송 — 마음일기(api/patient/mail.py)에서 옮겼다. 지금은 위험 신호 알림에만 쓴다.

설정이 없거나 실패해도 예외를 던지지 않고 False 를 돌려준다. 메일 때문에 회원 요청이 실패하면 안 된다.
"""
import logging
import smtplib
from email.mime.text import MIMEText

from app.core.config import get_settings

logger = logging.getLogger(__name__)


def send(to: list[str], subject: str, html_body: str) -> bool:
    s = get_settings()
    if not s.gmail_smtp_user or not s.gmail_smtp_password or not to:
        logger.warning("메일 설정이 없어 보내지 않음: subject=%r", subject)
        return False
    msg = MIMEText(html_body, "html", _charset="utf-8")
    msg["From"] = s.gmail_smtp_user
    msg["To"] = ", ".join(to)
    msg["Subject"] = subject
    try:
        with smtplib.SMTP("smtp.gmail.com", 587, timeout=20) as server:
            server.starttls()
            server.login(s.gmail_smtp_user, s.gmail_smtp_password)
            server.sendmail(s.gmail_smtp_user, to, msg.as_string())
    except Exception as err:  # noqa: BLE001
        logger.error("메일 발송 실패: %s: %s", type(err).__name__, err)
        return False
    return True
