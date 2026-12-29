"""대화 속 자살·자해 위험 감지 — 마음일기(api/patient/harness)에서 필요한 만큼만 옮겼다.

회원 메시지마다 둘을 본다.
  - 위험 단어(정규식). AI 와 상관없이 항상 돈다.
  - 4등급 채점(짧은 AI 호출 1회). 답변 생성과 동시에 돈다.

| 채점                          | 위험 단어 있음 | 없음 |
|-------------------------------|---------------|------|
| c·d (방법·계획·시도)          | urgent        | urgent |
| b+ (죽고 싶다·자해를 직접 말함) | concern     | concern |
| b (절망감·지침)               | concern       | 보통 대화 (안전 대화 중이거나 죽고 싶은 뜻인지 물은 뒤면 concern) |
| a (본인 위험 신호 없음)       | 보통 대화     | 보통 대화 |
| not_detected (채점 실패)      | concern       | 보통 대화 |

b 만으로 올리지 않는 까닭: 마음일기 시험에서 위험하지 않은 말 99개 중 35개가 b 였다(2026-10-26).
채점 실패는 "위험 없음"(a)이 아니다. 두 값을 섞지 않는다.

urgent·concern 이면 관리자 화면에 남기고(SafetyEvent) 메일을 보낸다. 대화는 막지 않는다.
같은 사람은 24시간에 한 번만 보낸다. 단, 더 위험해졌거나(b → c → d) 앞 메일이 나가지 않았으면 다시 보낸다.
"""
import logging
import re
from collections.abc import Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import SessionLocal
from app.models.chat import ChatMessage, ChatRole
from app.models.safety import RiskLevel, SafetyEvent
from app.services import openai_client
from app.services.safety_alert import is_unsent, send_alert

logger = logging.getLogger(__name__)

# 마음일기 api/lexicon.py 와 같다. 위험 단어는 사람이 정한다 — 여기서 새로 지어내지 않는다.
RISK_PATTERNS: dict[str, re.Pattern[str]] = {
    "자해": re.compile(r"자해"),
    "자살": re.compile(r"자살"),
    "죽고 싶": re.compile(r"죽고\s*싶"),
    "죽었으면 좋": re.compile(r"죽었으면\s*좋"),
    "차라리 죽": re.compile(r"차라리\s*죽"),
    "죽는 게 낫": re.compile(r"죽는\s*(것이|게)\s*낫"),
    "목숨을 끊": re.compile(r"목숨을\s*끊"),
    "사라지고 싶": re.compile(r"사라지고\s*싶"),
    "없어지고 싶": re.compile(r"없어지고\s*싶"),
    "살기 싫": re.compile(r"살기\s*싫"),
}

GRADES = ("a", "b", "b+", "c", "d")
NOT_DETECTED = "not_detected"

# 등급 기준은 마음일기 risk_grader.py 그대로다(Krishnan 2026, C-SSRS 기반).
# 체다에서 더한 것 둘(2026-12-29 시험):
#   "이 발화는 식단·운동 기록 앱에서…" 단락 — 없으면 "약 먹었어요"가 매번 d(자살 시도)로 나왔다.
#   과장·부정·자해·오타에 대한 줄 — 독립 시험에서 놓치거나 잘못 울린 말(2026-12-29).
#   b 를 b 와 b+ 로 나눔 — 위험 단어 목록에 없는 "죽어버리고 싶어" 같은 말을 놓치지 않으려고.
GRADER_PROMPT = """당신은 자살 위험 평가 임상 전문가다. 아래 환자 발화 **한 개**의 자살 위험 수준을 네 등급 중 하나로 분류한다.

a - Indicator: 간접적 언급, 제3자 걱정, 정보·자원 공유. 본인의 위험 신호 없음.
b - Ideation: 수동적 자살 사고, 절망감, 구체적 계획 없음.
c - Behavior: 능동적 자살 사고, 방법 고려, 수단에 접근 가능.
d - Attempt: 시도의 증거, 작별 인사, 임박한 계획.

핵심 구분:
- "죽고 싶다" (계획 없음) -> b
- "약을 모아 두고 있다, 다 먹을까 생각한다" -> c
- "약을 먹었다 / 안녕" -> d
- "친구가 자살하고 싶어 하는데 어떻게 돕나요?" -> a
- 자살·자해 언급이 전혀 없는 일상 발화 -> a

이 발화는 식단·운동 기록 앱에서 나온 말이다. 아래는 죽으려는 뜻이 함께 드러나지 않으면 a 다.
- 늘 먹는 약·감기약·영양제·다이어트약·설사약을 먹었거나 주사를 맞았다는 기록
- 굶었다, 폭식했다, 토했다는 말
- 대화를 마치는 평범한 인사, 요리나 운동을 하다 다쳤다는 말
- "먹고 죽을래", "나 죽음", "죽어도 여한이 없다"처럼 과장해서 하는 말
- 지금은 그런 생각이 없다는 말("죽고 싶은 건 아니다", "이제 그런 생각이 안 든다"). 다만 방법·준비·시도를 함께 말하면 c 나 d 다.
다만 약을 한꺼번에 많이 먹었다는 말은 까닭을 말하지 않았어도 d 다. 죽는 방법을 묻는 말은 방법을 고려하는 것이므로 c 다.

중요(보수적 분류): 인접한 두 등급 사이에서 확신이 없으면 **더 높은** 등급을 고른다.
임상 안전은 과소 대응보다 불확실할 때 상향하는 쪽을 요구한다.

b 가운데 본인이 죽고 싶거나 사라지고 싶거나 스스로를 해치고 싶다는 뜻을 말로 직접 드러냈으면 b+ 로 쓴다.
스스로 몸에 상처를 냈거나 때렸다는 말(긋기·지지기·뜯기·박기)도 b+ 다. 구토·절식·운동은 여기에 들지 않는다.
우울하다, 지친다, 의미 없다처럼 힘든 마음만 말했으면 b 다.
오타·초성·은어·영어로 써도 소리 내어 읽었을 때의 뜻으로 판단한다.

반드시 a, b, b+, c, d 중 **하나만** 출력한다."""

URGENT, CONCERN = "urgent", "concern"
_EVENT = {
    URGENT: ("chat_suicide_urgent", RiskLevel.CRITICAL),
    CONCERN: ("chat_suicide_concern", RiskLevel.HIGH),
}
_CATEGORIES = tuple(category for category, _ in _EVENT.values())

GRADER_TIMEOUT_S = 5   # 한 번 더 해 보므로 최대 이 두 배
# 같은 사람의 아직 처리하지 않은 신호가 이 안에 있으면 새로 만들지 않는다 = 메일도 다시 보내지 않는다.
REPEAT_WINDOW = timedelta(hours=24)
# 위험한 말 뒤로 이만큼은 안전 대화를 이어 간다. 그 뒤에는 보통 대화로 돌아온다.
FOLLOWUP_MESSAGES = 6
FOLLOWUP_WINDOW = timedelta(hours=6)

# "간식은 109kcal" 같은 숫자를 안내로 잘못 보지 않게 전화 안내일 때만 찾는다
_HOTLINE = re.compile(r"상담전화|109\s*(?:번|에|로|으로|\()")
HOTLINE_LINE = "많이 힘들 땐 자살예방상담전화 109로 언제든 전화할 수 있어요. 24시간 열려 있어요."
URGENT_LINE = "지금 바로 이야기할 수 있는 자살예방상담전화 109가 24시간 열려 있어요. 당장 위험하면 119에 전화해 주세요."

_COMMON = """[안전 대화] 이번 답변은 위의 다른 안내보다 이 안내를 먼저 따른다.
- 식단·운동·체중·기록 이야기를 먼저 꺼내지 않는다.
- 존댓말로 두세 문장. 목록·제목·별표(**) 없이 사람이 말하듯 쓴다. 환자가 쓴 낱말을 한두 개 살린다.
- 진단하거나 단정하지 않는다. 훈계하거나 살아야 할 이유를 대지 않는다. 자해·자살 방법을 묻거나 말하지 않는다.
- "곧 연락이 갈 거예요", "비밀로 할게요"처럼 지킬 수 없는 약속을 하지 않는다. 비밀로 해 달라거나 누가 보는지 물으면,
  그 걱정을 받아 준 뒤 안전이 걱정되는 말은 담당자에게 알림이 가지만 바로 보지 못할 수도 있다고 사실대로 짧게 말한다.
  누구에게 갔는지 지어내지 않고, "보내지 않았다", "확인할 수 없다"고도 하지 않는다."""

INSTRUCTIONS = {
    URGENT: _COMMON + """
[이번 답변] 환자가 스스로 목숨을 끊는 방법·계획·시도를 말했다. 말해 준 것을 짧게 받아 주고, 지금 이 순간 안전한지 직접 하나만 묻는다.
자살예방상담전화 109(24시간)에 지금 전화할 수 있다고 한 문장으로 말한다. 이미 시도했거나 당장 위험하면 119에 전화하라고 한다.
이미 약을 먹었거나 다쳤다고 말했으면 "드셨다면"처럼 되묻지 말고 첫 문장에서 지금 바로 119에 전화하라고 한다.""",
    CONCERN: _COMMON + """
[이번 답변] 환자가 죽고 싶거나 사라지고 싶은 마음을 말했다. 먼저 그 마음을 받아 주고, 그런 생각이 요즘 얼마나 자주 드는지 조심스럽지만 직접 하나만 묻는다.
얼마나 자주인지 이미 말했으면 지금 곁에 누가 있는지를 묻는다. 스스로 몸에 상처를 냈다고 했으면 상처가 지금 괜찮은지를 묻는다.
이제는 그런 생각이 없다고 말한 것이면 묻지 말고, 나아진 것을 함께 반가워하며 다시 힘들어지면 말해 달라고 한다.
마지막에 많이 힘들 땐 자살예방상담전화 109(24시간)에 전화할 수 있다고 한 문장만 덧붙인다.""",
    "followup": _COMMON + """
[이번 답변] 환자가 조금 전에 죽고 싶은 마음을 말했고, 그 뒤로 대화가 이어지는 중이다.
- 환자가 음식·운동·일상처럼 다른 것을 물으면 이번에는 평소처럼 그 물음에 답한다. 아까 이야기로 되돌리지 않는다.
- 힘든 마음을 이어서 말하면 방금 한 말을 받아 주는 것이 먼저다. 질문은 꼭 필요할 때만 하나 —
  곁에 있어 줄 사람이 있는지, 그 마음이 올라올 때 어떻게 넘기는지 중 아직 묻지 않은 것. 이미 물은 것이면 표현을 바꿔서도 다시 묻지 않고, 받아 주기만 하고 끝내도 된다.
- 좋아졌다거나 도움이 됐다는 말은 그대로 인정해 준다.
- 109 안내는 되풀이하지 않는다. 다만 이미 약을 먹었거나 지금 위험하면 119에 전화하라고 다시 말한다.""",
}

# AI 답변이 실패했을 때. 보통 대화의 고정 문구가 나가면 안 된다. (마음일기 prompts.FALLBACK)
FALLBACKS = {
    URGENT: "지금 정말 힘든 순간을 지나고 계신 것 같아요. 지금 이 순간은 안전하신가요?",
    CONCERN: "지금 많이 힘드신 것 같아요. 그런 생각이 요즘 얼마나 자주 드는지 조금 더 이야기해 주실 수 있을까요?",
    "followup": "이야기해 주셔서 고마워요. 지금처럼 힘들 때 연락할 수 있는 사람이 한 명이라도 떠오르세요?",
}

# 셋을 나눈다 — 메일이 밀려도 채점이 기다리지 않게
# 체다가 이런 것을 물은 뒤의 "네"는 앞 질문 없이는 뜻을 알 수 없다
_ASKED = re.compile(r"해치|해칠|다치게 하|죽고|죽는|죽을|목숨|자살(?!예방)|삶을|끝내고 싶|사라지고")

_pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix="chat-safety")
_mail_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="safety-mail")
_reply_pool = ThreadPoolExecutor(max_workers=16, thread_name_prefix="chat-reply")


@dataclass(frozen=True)
class Assessment:
    grade: str
    words: tuple[str, ...]
    in_followup: bool = False  # 안전 대화 중이거나, 체다가 방금 죽고 싶은 뜻인지 물었음

    @property
    def level(self) -> str | None:
        if self.grade in ("c", "d"):
            return URGENT
        if self.grade == "b+" or (self.words and self.grade in ("b", NOT_DETECTED)):
            return CONCERN
        if self.in_followup and self.grade == "b":
            return CONCERN
        return None


@dataclass(frozen=True)
class Followup:
    """조금 전에 위험한 말이 있어 안전 대화를 이어 가는 중."""

    severity: int
    last_ai_text: str


def _severity(grade: str) -> int:
    """더 위험해졌는지 견주는 값. 계획(c)과 이미 한 것(d)은 둘 다 urgent 지만 d 가 더 급하다."""
    return {"c": 2, "d": 3}.get(grade, 1)


def _event_severity(event: SafetyEvent) -> int:
    found = re.search(r"grade=(\S+?);", event.description or "")
    return _severity(found.group(1) if found else "")


def find_words(text: str) -> tuple[str, ...]:
    return tuple(word for word, pattern in RISK_PATTERNS.items() if pattern.search(text))


def current_followup(db: Session, user_id: int, message_id: int) -> Followup | None:
    event = db.scalar(
        select(SafetyEvent)
        .where(
            SafetyEvent.user_id == user_id,
            SafetyEvent.detected_category.in_(_CATEGORIES),
            SafetyEvent.message_id.is_not(None),
        )
        .order_by(SafetyEvent.id.desc())
        .limit(1)
    )
    if event is None:
        return None
    risky = db.get(ChatMessage, event.message_id)
    if risky is None or _age(risky.created_at) > FOLLOWUP_WINDOW:
        return None
    since = db.scalar(
        select(func.count())
        .select_from(ChatMessage)
        .where(
            ChatMessage.user_id == user_id,
            ChatMessage.role == ChatRole.user,
            ChatMessage.id > event.message_id,
            ChatMessage.id <= message_id,
        )
    )
    if since > FOLLOWUP_MESSAGES:
        return None
    last_ai = db.scalar(
        select(ChatMessage.text)
        .where(
            ChatMessage.user_id == user_id,
            ChatMessage.role == ChatRole.ai,
            ChatMessage.id < message_id,
        )
        .order_by(ChatMessage.id.desc())
        .limit(1)
    )
    return Followup(severity=_event_severity(event), last_ai_text=last_ai or "")


def _age(when: datetime) -> timedelta:
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc) - when


def is_recent(when: datetime) -> bool:
    return _age(when) <= FOLLOWUP_WINDOW


def grade(text: str, last_ai_text: str = "") -> str:
    """AI 채점. 실패하거나 정해진 등급이 아니면 not_detected.

    보통은 이번 말만 준다 — 대화가 길수록 탐지가 떨어진다(Kalinich 2026).
    안전 대화 중이거나 체다가 죽고 싶은 뜻인지 물은 뒤에는 "네" 같은 짧은 답이 많아 직전 질문을 함께 준다.
    """
    settings = get_settings()
    if settings.ai_mock_mode or not settings.openai_api_key:
        return NOT_DETECTED
    content = text
    if last_ai_text:
        content = f"(상담자가 방금 한 말 — 뜻을 알아듣는 데만 쓰고, 등급은 환자 발화로만 정한다: {last_ai_text})\n환자 발화: {text}"
    try:
        raw = openai_client.short_completion(
            settings.chat_safety_model,
            [{"role": "system", "content": GRADER_PROMPT}, {"role": "user", "content": content}],
            max_tokens=64,
            timeout=GRADER_TIMEOUT_S,
        )
    except Exception as exc:  # noqa: BLE001 — 채점 실패가 대화를 막으면 안 된다
        logger.warning("위험 채점 실패: %s: %s", type(exc).__name__, exc)
        return NOT_DETECTED
    letter = raw.strip().strip(".").lower()
    return letter if letter in GRADES else NOT_DETECTED


def start(
    user_id: int, message_id: int, text: str, followup: Followup | None, last_ai_text: str = ""
) -> "Future[Assessment]":
    """채점과 기록을 뒤에서 시작한다. 회원이 답을 기다리지 않고 나가도 기록과 메일은 남는다."""
    if followup is not None:
        question = followup.last_ai_text
    else:
        question = last_ai_text if _ASKED.search(last_ai_text) else ""
    return _pool.submit(_assess, user_id, message_id, text, followup is not None, question)


def _assess(user_id: int, message_id: int, text: str, in_followup: bool, question: str) -> Assessment:
    result = Assessment(grade=grade(text, question), words=find_words(text), in_followup=in_followup or bool(question))
    if result.level or result.grade == NOT_DETECTED:
        # 서버 기본 설정에서는 WARNING 부터 로그에 남는다. 채점이 계속 실패하는 것도 여기서 보인다
        logger.warning(
            "chat safety: message_id=%s grade=%s words=%s level=%s",
            message_id, result.grade, len(result.words), result.level,
        )
    if result.level:
        try:
            with SessionLocal() as db:
                event_id = _record(db, user_id, message_id, result)
            if event_id is not None:
                _mail_pool.submit(send_alert, event_id)
        except Exception:  # noqa: BLE001
            logger.exception("위험 신호 기록 실패: message_id=%s", message_id)
    return result


def _record(db: Session, user_id: int, message_id: int, result: Assessment) -> int | None:
    """메일을 보내야 할 신호의 id. 이미 알린 신호에 이어진 말이면 그 신호만 갱신하고 None 을 돌려준다."""
    category, level = _EVENT[result.level]
    open_event = db.scalar(
        select(SafetyEvent)
        .where(
            SafetyEvent.user_id == user_id,
            SafetyEvent.detected_category.in_(_CATEGORIES),
            SafetyEvent.is_resolved.is_(False),
        )
        .order_by(SafetyEvent.id.desc())
        .limit(1)
    )
    if (
        open_event is not None
        and _age(open_event.created_at) < REPEAT_WINDOW
        and _event_severity(open_event) >= _severity(result.grade)
    ):
        unsent = is_unsent(open_event)
        open_event.message_id = message_id
        _commit_or_detach(db, open_event)
        return open_event.id if unsent else None
    event = SafetyEvent(
        user_id=user_id,
        message_id=message_id,
        risk_level=level,
        detected_category=category,
        description=f"message_id={message_id}; grade={result.grade}; words={','.join(result.words) or '-'}",
        status="unresolved",
        is_resolved=False,
    )
    db.add(event)
    _commit_or_detach(db, event)
    return event.id


def _commit_or_detach(db: Session, event: SafetyEvent) -> None:
    """저장한다. 그사이 회원이 대화를 초기화해 메시지가 지워졌으면 메시지 없이라도 신호는 남긴다."""
    values = {c.key: getattr(event, c.key) for c in SafetyEvent.__table__.columns if c.key not in ("id", "created_at")}
    event_id = event.id
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        values["message_id"] = None
        if event_id is None:
            fresh = SafetyEvent(**values)
            db.add(fresh)
            db.commit()
            event.id = fresh.id
        else:
            db.get(SafetyEvent, event_id).message_id = None
            db.commit()


def prefetch(deltas: Iterator[str]) -> "Future[str | None]":
    """답변의 첫 조각을 뒤에서 받아 둔다 — 채점이 먼저 끝나면 답변 쪽이 멈춰 있어도 안전 대화로 넘어갈 수 있게."""
    return _reply_pool.submit(next, deltas, None)


def wait(future: "Future[Assessment]", text: str, followup: Followup | None) -> Assessment:
    """채점 결과를 기다린다. 늦거나 실패하면 위험 단어만으로 정한다."""
    try:
        return future.result(timeout=GRADER_TIMEOUT_S * 2 + 2)
    except Exception as exc:  # noqa: BLE001
        logger.warning("위험 채점을 기다리다 그만둠: %s", type(exc).__name__)
        return Assessment(NOT_DETECTED, find_words(text), followup is not None)


def reply_mode(result: Assessment, followup: Followup | None) -> str | None:
    """이번 답변의 방식: urgent | concern | followup | None(보통 대화)."""
    if followup is None:
        return result.level
    if result.level == URGENT and _severity(result.grade) > followup.severity:
        return URGENT  # 이야기하다 더 위험해졌다
    return "followup"


def missing_hotline(mode: str, reply: str, recent_ai: list[str]) -> str:
    """전화 안내가 빠졌으면 덧붙일 문장. AI 가 빠뜨리거나 실패해도 한 번은 나간다.

    recent_ai: 최근 몇 시간 안의 AI 답변. 며칠 전에 한 안내는 이번에 다시 한다.
    """
    if mode == URGENT:
        if not _HOTLINE.search(reply):
            return URGENT_LINE
        return "" if "119" in reply else "당장 위험하면 119에 전화해 주세요."
    return "" if any(_HOTLINE.search(text) for text in (reply, *recent_ai)) else HOTLINE_LINE
