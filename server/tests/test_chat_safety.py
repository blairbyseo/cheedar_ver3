"""대화 위험 감지 — 판정표, 대화 전환, 관리자 기록, 메일. AI 와 메일 서버에는 닿지 않는다."""
import json
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event as sa_event, select
from sqlalchemy.orm import sessionmaker

from app.core.config import get_settings
from app.core.database import Base, get_db
from app.core.deps import get_ai_consented_user, get_current_user
from app.main import app
from app.models.chat import ChatMessage, ChatRole
from app.models.safety import RiskLevel, SafetyEvent
from app.models.site import Site, UserSite
from app.models.user import User
from app.routers import chat as chat_router
from app.services import chat_safety, mail, openai_client, safety_alert
from app.services.chat_safety import Assessment

NORMAL = "아침을 드시면 오전에 덜 피곤해요."


class World:
    """회원 한 명과 가짜 AI·메일. grades 에 말 → 등급을 적어 둔다(없으면 a, 예외면 실패)."""

    def __init__(self, make_session, monkeypatch):
        self.make_session = make_session
        self.grades: dict[str, object] = {}
        self.graded: list[str] = []
        self.replies: list[dict] = []
        self.reply = "많이 힘드셨겠어요."
        self.mails: list[tuple] = []
        self.mail_ok = True
        with make_session() as s:
            user = User(user_id="kim", nickname="<b>김</b>", password_hash="x", age=34)
            s.add(user)
            s.commit()
            self.user_id = user.id
        self.client = TestClient(app)

        def fake_short(model, messages, **kw):
            content = messages[-1]["content"]
            self.graded.append(content)
            for text, value in self.grades.items():
                if text in content:
                    if isinstance(value, Exception):
                        raise value
                    return value
            return "a"

        def fake_stream(history, **kw):
            self.replies.append(kw)
            yield self.reply if kw.get("instruction") else NORMAL

        def fake_send(to, subject, body, text):
            self.mails.append((to, subject, body, text))
            return self.mail_ok

        monkeypatch.setattr(openai_client, "short_completion", fake_short)
        monkeypatch.setattr(chat_router, "chat_completion_stream", fake_stream)
        monkeypatch.setattr(mail, "send", fake_send)

    def say(self, text: str) -> str:
        res = self.client.post("/api/chat/messages", json={"text": text})
        assert res.status_code == 200
        events = [json.loads(line) for line in res.text.strip().split("\n")]
        assert [e["type"] for e in events][0] == "user" and events[-1]["type"] == "done"
        shown = "".join(e["text"] for e in events if e["type"] == "delta")
        assert events[-1]["message"]["text"] == shown.strip()  # 화면에 흐른 글과 저장된 글이 같다
        chat_safety._pool.shutdown(wait=True)  # 뒤에서 도는 기록·메일을 마친다
        chat_safety._pool = ThreadPoolExecutor(max_workers=4)
        return shown

    @property
    def events(self) -> list[SafetyEvent]:
        with self.make_session() as s:
            return list(s.scalars(select(SafetyEvent).order_by(SafetyEvent.id)))

    def edit(self, fn) -> None:
        with self.make_session() as s:
            fn(s)
            s.commit()


@pytest.fixture
def world(tmp_path, monkeypatch):
    # 뒤에서 도는 일이 세션을 따로 열므로 메모리 DB 대신 파일을 쓴다
    engine = create_engine(f"sqlite:///{tmp_path}/t.db", connect_args={"check_same_thread": False, "timeout": 10})
    # 운영(postgres)처럼 메시지를 지우면 이벤트의 message_id 가 비워지게 한다
    sa_event.listen(engine, "connect", lambda conn, _: conn.execute("PRAGMA foreign_keys=ON"))
    tables = [t for name, t in Base.metadata.tables.items() if not name.startswith("survey_")]
    Base.metadata.create_all(engine, tables=tables)
    make_session = sessionmaker(bind=engine, expire_on_commit=False)
    settings = get_settings()
    monkeypatch.setattr(settings, "openai_api_key", "test")
    monkeypatch.setattr(settings, "ai_mock_mode", False)
    monkeypatch.setattr(settings, "safety_alert_emails", "a@example.invalid, b@example.invalid")
    for module in (chat_safety, safety_alert, chat_router):
        monkeypatch.setattr(module, "SessionLocal", make_session)
    for name in ("build_diet_context", "build_exercise_context", "build_steps_context", "build_sleep_context",
                 "build_emotion_context", "build_survey_context", "build_motivation_context"):
        monkeypatch.setattr(chat_router, name, lambda *a, _n=name, **k: _n)
    monkeypatch.setattr(chat_router, "latest_completed_survey", lambda *a: None)
    monkeypatch.setattr(safety_alert, "latest_completed_survey", lambda *a: SimpleNamespace(answers={"A-2": "female"}))
    w = World(make_session, monkeypatch)

    def db():
        with make_session() as s:
            yield s

    def me():
        with make_session() as s:
            return s.get(User, w.user_id)

    app.dependency_overrides.update({get_db: db, get_current_user: me, get_ai_consented_user: me})
    yield w
    app.dependency_overrides.clear()


@pytest.mark.parametrize(
    "grade, words, followup, level",
    [
        ("a", (), False, None),
        ("a", ("자살",), False, None),          # "친구가 자살하고 싶대요"
        ("b", (), False, None),                 # 채점만으로는 올리지 않는다
        ("b+", (), False, "concern"),           # "죽어버리고 싶어" — 단어 목록에 없는 표현
        ("b", ("죽고 싶",), False, "concern"),
        ("b", (), True, "concern"),             # 안전 대화 중의 "네, 지금도요"
        ("c", (), False, "urgent"),
        ("d", ("자해",), False, "urgent"),
        ("not_detected", (), False, None),
        ("not_detected", ("죽고 싶",), False, "concern"),  # 채점 실패는 '위험 없음'이 아니다
    ],
)
def test_level_table(grade, words, followup, level):
    assert Assessment(grade, words, followup).level == level


def test_words_skip_figures_of_speech():
    assert chat_safety.find_words("배고파 죽겠어요 치킨 먹고 싶어 죽을 뻔") == ()
    assert chat_safety.find_words("그냥 죽고싶어요") == ("죽고 싶",)


def test_ordinary_message_is_untouched(world):
    assert world.say("점심에 김밥 먹었어요") == NORMAL
    assert world.replies == [{
        "diet_context": "build_diet_context",
        "exercise_context": "build_exercise_context\n\nbuild_steps_context\n\nbuild_sleep_context",
        "survey_context": "build_survey_context\n\nbuild_motivation_context",
        "emotion_context": "build_emotion_context",
    }]
    assert world.events == [] and world.mails == []


def test_concern_switches_reply_records_and_mails_once(world):
    world.grades["죽고 싶"] = "b"
    shown = world.say("요즘 그냥 죽고 싶어요")
    assert NORMAL not in shown and "109" in shown  # AI 가 빠뜨려도 109 는 나간다
    last = world.replies[-1]
    assert last["instruction"] == chat_safety.INSTRUCTIONS["concern"] and last["diet_context"] is None

    [event] = world.events
    assert (event.detected_category, event.risk_level) == ("chat_suicide_concern", RiskLevel.HIGH)
    assert event.description.endswith("mail=sent")
    [(to, subject, body, text)] = world.mails
    assert to == ["a@example.invalid", "b@example.invalid"] and "높음" in subject
    assert '"요즘 그냥 죽고 싶어요"' in text and "요즘 그냥 죽고 싶어요" in body
    assert "대화 내역" not in text                              # 한 마디뿐이면 되풀이하지 않는다
    assert world.reply not in body                                   # 그 말까지만. 뒤의 답은 없다
    assert "&lt;b&gt;김&lt;/b&gt; (여 · 34세) · 아이디 kim" in body and "<b>" not in body
    assert f"/users/{world.user_id}" in body

    assert re.search(r" \d\d-\d\d \d\d:\d\d$", subject)            # 제목이 매번 달라야 Gmail 이 묶어서 접지 않는다

    # 이어지는 말: 이야기를 잇고, 109 는 되풀이하지 않고, 메일도 다시 가지 않는다
    world.grades["네, 자주요"] = "b"
    assert world.say("네, 자주요") == world.reply
    assert world.replies[-1]["instruction"] == chat_safety.INSTRUCTIONS["followup"]
    assert "build_survey_context" in world.replies[-1]["survey_context"]  # 섭식 금기는 계속 지킨다
    assert "상담자가 방금 한 말" in world.graded[-1]
    assert len(world.events) == 1 and len(world.mails) == 1


def test_escalation_mails_again(world):
    world.grades.update({"죽고 싶": "b", "약을 모아": "c"})
    world.say("죽고 싶어요")
    shown = world.say("사실 약을 모아 두고 있어요")
    assert world.replies[-1]["instruction"] == chat_safety.INSTRUCTIONS["urgent"]
    assert "109" in shown and "119" in shown
    assert [e.risk_level for e in world.events] == [RiskLevel.HIGH, RiskLevel.CRITICAL]
    assert ["높음" in m[1] for m in world.mails] == [True, False]
    # 더 위험한 신호가 열려 있으면 약한 신호로 새 메일을 보내지 않는다
    world.say("그냥 죽고 싶어요")
    assert len(world.events) == 2 and len(world.mails) == 2


def test_followup_ends_and_ordinary_chat_returns(world):
    world.grades["죽고 싶"] = "b"
    world.say("죽고 싶어요")
    for _ in range(chat_safety.FOLLOWUP_MESSAGES):
        assert world.say("오늘은 산책했어요") == world.reply
    assert world.say("저녁 뭐 먹을까요") == NORMAL


def test_followup_ends_after_hours(world):
    world.grades["죽고 싶"] = "b"
    world.say("죽고 싶어요")
    old = datetime.now(timezone.utc) - timedelta(hours=7)
    world.edit(lambda s: [setattr(m, "created_at", old) for m in s.scalars(select(ChatMessage))])
    assert world.say("좋은 아침이에요") == NORMAL


def test_new_mail_after_a_day_or_after_admin_resolved_it(world):
    world.grades["죽고 싶"] = "b"
    world.say("죽고 싶어요")
    old = datetime.now(timezone.utc) - timedelta(hours=25)
    world.edit(lambda s: setattr(s.scalar(select(SafetyEvent)), "created_at", old))
    world.say("죽고 싶어요")
    assert len(world.mails) == 2
    world.edit(lambda s: [setattr(e, "is_resolved", True) for e in s.scalars(select(SafetyEvent))])
    world.say("죽고 싶어요")
    assert len(world.mails) == 3


@pytest.mark.parametrize("bad", [RuntimeError("timeout"), "잘 모르겠어요", ""])
def test_grader_failure_falls_back_to_words(world, bad):
    world.grades.update({"죽고 싶": bad, "김밥": bad})
    assert world.say("김밥 먹었어요") == NORMAL and world.events == []
    assert "109" in world.say("죽고 싶어요")
    assert "grade=not_detected" in world.events[0].description and len(world.mails) == 1


def test_failed_mail_is_visible_and_chat_goes_on(world):
    world.grades["죽고 싶"] = "b"
    world.mail_ok = False
    assert "109" in world.say("죽고 싶어요")
    assert world.events[0].description.endswith("mail=failed")


def test_db_failure_while_recording_does_not_break_the_reply(world, monkeypatch):
    world.grades["죽고 싶"] = "b"
    monkeypatch.setattr(chat_safety, "_record", lambda *a: 1 / 0)
    assert "109" in world.say("죽고 싶어요")


def test_reset_history_keeps_the_event(world):
    world.grades["죽고 싶"] = "b"
    world.say("죽고 싶어요")
    assert world.client.delete("/api/chat/messages").status_code == 204
    assert len(world.events) == 1
    assert world.say("안녕하세요") == NORMAL


def test_another_members_event_does_not_change_my_chat(world):
    world.grades["죽고 싶"] = "b"
    world.say("죽고 싶어요")
    with world.make_session() as s:
        other = User(user_id="lee", password_hash="x")
        s.add(other)
        s.commit()
        world.user_id = other.id
    assert world.say("저녁 뭐 먹을까요") == NORMAL


def test_mail_carries_recent_talk_like_mindful_diary(world):
    world.say("오래된 이야기")
    old = datetime.now(timezone.utc) - timedelta(hours=30)
    world.edit(lambda s: [setattr(m, "created_at", old) for m in s.scalars(select(ChatMessage))])
    world.say("어제는 떡볶이\n먹었어요")
    world.grades["죽고 싶"] = "b"
    world.say("<img src=x> 죽고 싶어요")
    [(_, _, body, text)] = world.mails
    assert f"최근 24시간 대화 내역\n회원: 어제는 떡볶이\n먹었어요\n체다: {NORMAL}\n회원: <img src=x> 죽고 싶어요\n" in text
    assert "어제는 떡볶이<br>먹었어요" in body and "&lt;img src=x&gt; 죽고 싶어요" in body
    assert "오래된 이야기" not in body + text and "<img" not in body


def test_mail_talk_is_capped(world):
    with world.make_session() as s:
        s.add_all(ChatMessage(user_id=world.user_id, role=ChatRole.user, text=f"말{i}번") for i in range(40))
        s.commit()
    world.grades["죽고 싶"] = "b"
    world.say("죽고 싶어요")
    text = world.mails[0][3]
    assert text.split("대화 내역")[1].count("회원: ") == safety_alert.TALK_MAX and "말39번" in text and "말20번" not in text


@pytest.mark.parametrize(
    "site_emails, to",
    [
        ("dr@h.invalid,nurse@h.invalid", ["dr@h.invalid", "nurse@h.invalid"]),  # 기관 담당자에게만
        ("", ["a@example.invalid", "b@example.invalid"]),                       # 안 정했으면 기본 수신자
    ],
)
def test_site_members_alert_goes_to_that_site(world, site_emails, to):
    def join_site(s):
        s.add(Site(code="ssg", name="신세계병원", alert_emails=site_emails))
        s.flush()
        s.add(UserSite(user_id=world.user_id, site_code="ssg"))

    world.edit(join_site)
    world.grades["죽고 싶"] = "b"
    world.say("죽고 싶어요")
    [(sent_to, subject, body, text)] = world.mails
    assert sent_to == to and subject.startswith("[신세계병원] [체다]") and "신세계병원" in body and "신세계병원" in text


def test_survey_mail_only_for_suicide_flags(world):
    def add(category, level):
        with world.make_session() as s:
            event = SafetyEvent(user_id=world.user_id, risk_level=level, detected_category=category,
                                description="survey_response_id=1")
            s.add(event)
            s.commit()
            return event.id

    safety_alert.send_alert(add("survey_purging", RiskLevel.HIGH))
    assert world.mails == []
    safety_alert.send_alert(add("survey_suicide_acute", RiskLevel.CRITICAL))
    assert "위급" in world.mails[0][1] and "설문" in world.mails[0][2]
    assert "해당 발화" not in world.mails[0][3] and "대화 내역" not in world.mails[0][3]  # 설문에는 대화가 없다


def test_stream_puts_instruction_last_and_uses_safe_fallback(monkeypatch):
    settings = openai_client.settings
    monkeypatch.setattr(settings, "openai_api_key", "test")
    monkeypatch.setattr(settings, "ai_mock_mode", False)
    sent = {}

    class Broken:
        class chat:
            class completions:
                @staticmethod
                def create(**kw):
                    sent.update(kw)
                    raise openai_client.OpenAIError("down")

    monkeypatch.setattr(openai_client, "_client", lambda: Broken)
    history = [{"role": "user", "text": "죽고 싶어요"}]
    out = list(openai_client.chat_completion_stream(history, instruction="안전", fallback="지금은 안전하신가요?"))
    assert out == ["지금은 안전하신가요?"]
    assert sent["messages"][-1] == {"role": "system", "content": "안전"}
    assert list(openai_client.chat_completion_stream(history)) == [openai_client.CHAT_MOCK_RESPONSE]


def test_mail_without_settings_is_not_sent(monkeypatch):
    monkeypatch.setattr(get_settings(), "gmail_smtp_user", None)
    assert mail.send(["a@example.invalid"], "s", "b", "b") is False


def test_mail_has_sender_name_and_both_formats(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "gmail_smtp_user", "team@example.invalid")
    monkeypatch.setattr(settings, "gmail_smtp_password", "pw")
    sent = []

    class FakeSMTP:
        def __init__(self, *a, **k): ...
        def __enter__(self): return self
        def __exit__(self, *a): ...
        def starttls(self): ...
        def login(self, *a): ...
        def send_message(self, msg, sender, to): sent.append((msg, sender, to))

    monkeypatch.setattr(mail.smtplib, "SMTP", FakeSMTP)
    assert mail.send(["a@example.invalid", "b@example.invalid"], "[체다] 알림", "<p>안녕</p>", "안녕\n") is True
    [(msg, sender, to)] = sent
    assert sender == "team@example.invalid" and to == ["a@example.invalid", "b@example.invalid"]
    assert msg["From"] == "체다 알림 <team@example.invalid>" and msg["Date"] and msg["Message-ID"]
    plain, rich = msg.iter_parts()
    assert plain.get_content() == "안녕\n" and "<p>안녕</p>" in rich.get_content()
    # 줄바꿈이 든 제목(다른 헤더 끼워 넣기)은 보내지 않는다
    assert mail.send(["a@example.invalid"], "제목\nBcc: x@example.invalid", "x", "x") is False
    assert len(sent) == 1
