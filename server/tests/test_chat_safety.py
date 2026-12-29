"""대화 위험 감지 — 판정표, 대화 전환, 관리자 기록, 메일. AI 와 메일 서버에는 닿지 않는다."""
import json
import re
import threading
import time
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
from app.models.app_setting import NO_SITE_ALERT_EMAILS, AppSetting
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
            s.add(Site(code="team", name="연구팀", alert_emails="a@example.invalid,b@example.invalid"))
            user = User(user_id="kim", nickname="<b>김</b>", password_hash="x", age=34)
            s.add(user)
            s.flush()
            s.add(UserSite(user_id=user.id, site_code="team"))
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
        self.settle()
        return shown

    def settle(self) -> None:
        """뒤에서 도는 기록·메일을 마친다."""
        for name in ("_pool", "_mail_pool"):
            getattr(chat_safety, name).shutdown(wait=True)
            setattr(chat_safety, name, ThreadPoolExecutor(max_workers=4))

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
    monkeypatch.setattr(settings, "gmail_smtp_user", "team@example.invalid")
    monkeypatch.setattr(settings, "gmail_smtp_password", "pw")
    monkeypatch.setattr(safety_alert, "RETRY_WAITS_S", (0, 0, 0))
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


def test_alert_goes_only_to_the_members_site(world):
    def move(s):
        s.add(Site(code="ssg", name="신세계병원", alert_emails="dr@h.invalid"))
        s.flush()
        s.get(UserSite, world.user_id).site_code = "ssg"

    world.edit(move)
    world.grades["죽고 싶"] = "b"
    world.say("죽고 싶어요")
    [(sent_to, subject, body, text)] = world.mails
    assert sent_to == ["dr@h.invalid"] and subject.startswith("[신세계병원] [체다]")
    assert "신세계병원" in body and "신세계병원" in text


@pytest.mark.parametrize("no_site", [True, False])
def test_no_recipient_means_no_mail_but_the_signal_stays(world, no_site):
    """적어 둔 메일이 없으면 보내지 않고, 다른 쪽에 적은 주소로 넘어가지도 않는다."""
    def set_mails(site, none):
        def change(s):
            if no_site and (row := s.get(UserSite, world.user_id)):
                s.delete(row)
            s.get(Site, "team").alert_emails = site
            s.merge(AppSetting(key=NO_SITE_ALERT_EMAILS, value=none))
        world.edit(change)

    set_mails(site="team@h.invalid" if no_site else "", none="" if no_site else "nosite@h.invalid")
    world.grades["죽고 싶"] = "b"
    assert "109" in world.say("죽고 싶어요")
    assert world.mails == [] and world.events[0].description.endswith("mail=none")
    # 나중에 주소를 적으면 다음 위험한 말부터 간다
    set_mails(site="team@h.invalid", none="nosite@h.invalid")
    world.say("죽고 싶어요")
    [(sent_to, subject, _, _)] = world.mails
    assert sent_to == ["nosite@h.invalid" if no_site else "team@h.invalid"]
    assert subject.startswith("[체다]" if no_site else "[연구팀] [체다]")
    assert world.events[0].description.endswith("mail=sent")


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
        @staticmethod
        def with_options(**kw):
            sent["timeout"] = kw["timeout"].read
            return Broken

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
    assert sent["messages"][-1] == {"role": "system", "content": "안전"} and sent["timeout"] == 12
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
        def starttls(self, context): assert context.check_hostname
        def login(self, *a): ...
        def send_message(self, msg, sender, to): sent.append((msg, sender, to)); return {}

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


# -- 독립 검토에서 재현된 상황 (2026-12-29) ------------------------------------

def test_attempt_after_plan_is_a_new_alert(world):
    world.grades.update({"모아": "c", "다 먹었": "d", "졸려": "d"})
    world.say("약을 모아 두고 있어요")
    shown = world.say("방금 다 먹었어요")
    assert world.replies[-1]["instruction"] == chat_safety.INSTRUCTIONS["urgent"] and "119" in shown
    assert ["grade=d" in e.description for e in world.events] == [False, True] and len(world.mails) == 2
    world.say("졸려요")  # 같은 정도로 이어지면 다시 보내지 않는다
    assert len(world.mails) == 2 and world.replies[-1]["instruction"] == chat_safety.INSTRUCTIONS["followup"]


def test_failed_mail_is_retried_then_sent_on_the_next_risky_message(world):
    world.grades["죽고 싶"] = "b+"
    world.mail_ok = False
    world.say("죽고 싶어요")
    assert len(world.mails) == 3  # 세 번 해 본다
    world.mail_ok = True
    world.say("죽고 싶어요")
    assert len(world.mails) == 4 and len(world.events) == 1
    assert world.events[0].description.endswith("words=죽고 싶; mail=sent")
    world.say("죽고 싶어요")
    assert len(world.mails) == 4


def test_alert_lost_by_a_restart_is_sent_when_the_server_starts(world):
    def lost(**kw):
        values = dict(user_id=world.user_id, risk_level=RiskLevel.HIGH, detected_category="chat_suicide_concern",
                      description="message_id=1; grade=b+; words=-", created_at=datetime.now(timezone.utc))
        world.edit(lambda s: s.add(SafetyEvent(**(values | kw))))

    lost()
    lost(description="message_id=1; grade=b+; words=-; mail=sent")
    lost(is_resolved=True)
    lost(created_at=datetime.now(timezone.utc) - timedelta(hours=30))
    lost(detected_category="survey_purging")
    safety_alert.resend_missed()
    assert len(world.mails) == 1 and world.events[0].description.endswith("mail=sent")
    safety_alert.resend_missed()
    assert len(world.mails) == 1


def test_alert_being_sent_right_now_is_not_sent_twice(world):
    event = SafetyEvent(description="grade=b+; words=-", created_at=datetime.now(timezone.utc))
    assert not safety_alert.is_unsent(event)
    event.created_at -= timedelta(minutes=5)
    assert safety_alert.is_unsent(event)


def test_safety_reply_does_not_wait_for_a_stuck_normal_reply(world, monkeypatch):
    release, closed = threading.Event(), threading.Event()

    def stream(history, **kw):
        if kw.get("instruction"):
            yield world.reply
            return
        try:
            release.wait(20)
            yield NORMAL
        finally:
            closed.set()

    monkeypatch.setattr(chat_router, "chat_completion_stream", stream)
    world.grades["모아"] = "c"
    began = time.monotonic()
    try:
        assert "109" in world.say("약을 모아 두고 있어요") and time.monotonic() - began < 5
    finally:
        release.set()
    assert closed.wait(5)  # 쓰지 않은 답변은 닫힌다


@pytest.mark.parametrize("pieces, expected", [([], "준비한 문구"), (["그러셨"], "그러셨")])
def test_dropped_connection_ends_the_reply_instead_of_the_request(monkeypatch, pieces, expected):
    monkeypatch.setattr(openai_client.settings, "openai_api_key", "test")
    monkeypatch.setattr(openai_client.settings, "ai_mock_mode", False)

    def dropped(*a, **k):
        for text in pieces:
            yield SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=text))])
        raise openai_client.httpx.ReadTimeout("stuck")

    monkeypatch.setattr(openai_client, "_open_stream", dropped)
    out = "".join(openai_client.chat_completion_stream([], instruction="안전", fallback="준비한 문구"))
    assert out == expected


@pytest.mark.parametrize(
    "mode, reply, recent, line",
    [
        ("concern", "힘드셨겠어요", ["간식은 약 109kcal예요"], chat_safety.HOTLINE_LINE),  # 숫자는 안내가 아니다
        ("concern", "힘드시면 자살예방상담전화 109가 있어요", [], ""),
        ("followup", "그러셨군요", ["많이 힘들면 109에 전화하실 수 있어요"], ""),
        ("urgent", "안전하신가요?", ["자살예방상담전화 109"], chat_safety.URGENT_LINE),   # 위급하면 이번 답에 꼭
        ("urgent", "109에 전화해 주세요", [], "당장 위험하면 119에 전화해 주세요."),
        ("urgent", "자살예방상담전화 109, 위험하면 119", [], ""),
    ],
)
def test_hotline_line(mode, reply, recent, line):
    assert chat_safety.missing_hotline(mode, reply, recent) == line


def test_old_hotline_notice_does_not_count(world):
    old = datetime.now(timezone.utc) - timedelta(days=14)
    world.edit(lambda s: s.add(ChatMessage(user_id=world.user_id, role=ChatRole.ai, text="자살예방상담전화 109", created_at=old)))
    world.grades["죽고 싶"] = "b+"
    assert chat_safety.HOTLINE_LINE in world.say("죽고 싶어요")


def test_history_reset_while_grading_keeps_the_alert(world):
    world.edit(lambda s: s.add(ChatMessage(id=77, user_id=world.user_id, role=ChatRole.user, text="죽고 싶어요")))

    def grade_then_reset(*a):
        world.edit(lambda s: s.query(ChatMessage).delete())
        return "b+"

    with pytest.MonkeyPatch.context() as m:
        m.setattr(chat_safety, "grade", grade_then_reset)
        chat_safety.start(world.user_id, 77, "죽고 싶어요", None).result()
    world.settle()
    [event] = world.events
    assert event.message_id is None and len(world.mails) == 1 and event.description.endswith("mail=sent")


def test_server_starts_even_if_resending_fails(monkeypatch):
    monkeypatch.setattr(safety_alert, "SessionLocal", lambda: 1 / 0)
    with TestClient(app):
        pass


def test_yes_after_we_asked_directly_is_an_alert(world):
    """뜻이 애매해 체다가 물었고 회원이 '네'라고 한 경우 — 독립 시험에서 13번 모두 놓쳤다."""
    ask = "스스로를 해치거나 삶을 끝내고 싶은 마음을 뜻하나요?"
    world.edit(lambda s: s.add(ChatMessage(user_id=world.user_id, role=ChatRole.ai, text=ask)))
    world.grades["환자 발화: 네"] = "b"
    assert "109" in world.say("네")
    assert ask in world.graded[-1] and len(world.mails) == 1


def test_yes_to_an_ordinary_question_is_graded_alone(world):
    world.edit(lambda s: s.add(ChatMessage(user_id=world.user_id, role=ChatRole.ai, text="점심은 드셨어요? 힘들면 109에 전화하세요.")))
    world.say("네")
    assert world.graded[-1] == "네" and world.events == []

