import json

from fastapi import APIRouter, Depends, Query, status
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import SessionLocal, get_db
from app.core.deps import get_ai_consented_user, get_current_user
from app.models.chat import ChatMessage, ChatRole
from app.models.user import User
from app.schemas.chat import ChatMessageOut, ChatSendRequest
from app.services import chat_safety
from app.services.diet_context import build_diet_context
from app.services.emotion_context import build_emotion_context
from app.services.exercise_context import build_exercise_context
from app.services.motivation import (
    build_motivation_context,
    eating_high_risk,
    latest_completed_survey,
)
from app.services.openai_client import (
    CHAT_MOCK_RESPONSE,
    CHAT_OPENER_MOCK_RESPONSE,
    chat_completion_stream,
    chat_opener_stream,
)
from app.services.sleep_context import build_sleep_context
from app.services.steps_context import build_steps_context
from app.services.survey_context import build_survey_context

router = APIRouter(prefix="/api/chat", tags=["chat"])

# OpenAI에 컨텍스트로 넘기는 직전 메시지 개수 (system 메시지 제외)
CONTEXT_WINDOW = 20
# "이전 대화를 기억하는 AI"를 만들려면 매번 과거 대화를 다시 보내주는 것


def _ndjson(payload: dict) -> str:
    """스트리밍 이벤트 1건을 NDJSON 한 줄(끝에 개행)로 직렬화."""
    return json.dumps(payload, ensure_ascii=False) + "\n"



def _exercise_with_health(db: Session, user: User) -> str:
    """운동 스냅샷 뒤에 스마트폰 건강 데이터(걸음수·수면) 맥락을 덧붙인다.

    별도 system 메시지가 아니라 운동 스냅샷과 한 덩어리로 넘긴다
    (openai_client 시그니처 불변). 섭식 고위험군에게는 걸음 숫자를 넣지 않는다
    (수면은 섭식과 직접 엮이지 않아 모두에게 간다).
    """
    exercise = build_exercise_context(db, user.id)
    steps = build_steps_context(
        db, user.id, high_risk=eating_high_risk(latest_completed_survey(db, user.id))
    )
    sleep = build_sleep_context(db, user.id)
    return "\n\n".join(c for c in (exercise, steps, sleep) if c)


def _resume(first, rest):
    """미리 받아 둔 첫 조각에 나머지를 잇는다."""
    delta = first.result()
    if delta is not None:
        yield delta
        yield from rest


@router.get("/messages", response_model=list[ChatMessageOut])
def list_messages(
    limit: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> list[ChatMessage]:
    """Return the latest `limit` messages in chronological order (oldest first)."""
    stmt = (
        select(ChatMessage)
        .where(ChatMessage.user_id == current_user.id)
        .order_by(ChatMessage.id.desc())
        .limit(limit)
    )
    rows = list(db.execute(stmt).scalars())
    rows.reverse()
    return rows


@router.post("/messages")
def send_message(
    payload: ChatSendRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_ai_consented_user),
) -> StreamingResponse:
    """유저 메시지를 저장한 뒤, AI 답변을 토큰 단위 NDJSON 스트림으로 흘려보낸다.

    스트림 이벤트(한 줄에 JSON 1개):
      {"type": "user",  "message": {...}}  — 유저 메시지 저장 완료
      {"type": "delta", "text": "..."}     — AI 답변 조각
      {"type": "done",  "message": {...}}  — AI 메시지 저장 완료
    """
    user_msg = ChatMessage(
        user_id=current_user.id, role=ChatRole.user, text=payload.text
    )
    db.add(user_msg)
    db.commit()
    db.refresh(user_msg)

    history_stmt = (
        select(ChatMessage)
        .where(ChatMessage.user_id == current_user.id)
        .order_by(ChatMessage.id.desc())
        .limit(CONTEXT_WINDOW)
    )
    recent = list(db.execute(history_stmt).scalars())
    recent.reverse()
    history = [{"role": m.role.value, "text": m.text} for m in recent]
    recent_ai = [m.text for m in recent if m.role == ChatRole.ai and chat_safety.is_recent(m.created_at)]

    # 자살·자해 위험 감지. 답변 생성과 동시에 돌도록 여기서 먼저 시작한다.
    followup = chat_safety.current_followup(db, current_user.id, user_msg.id)
    safety = chat_safety.start(
        current_user.id, user_msg.id, payload.text, followup, recent_ai[-1] if recent_ai else ""
    )

    # 환자의 오늘 식단·운동 + 최근 7일 평균을 스냅샷으로 만들어 system 메시지에
    # 끼울 준비. 요청 스코프의 db 세션이 살아있는 동안 미리 string 으로
    # 떠둔다(event_stream 안에서는 이미 닫혀 있을 수 있음).
    diet_context = build_diet_context(db, current_user.id)
    exercise_context = _exercise_with_health(db, current_user)
    # 오늘 남긴 기분 → 응답 톤 조정 지시. 최근 24h 기록 없으면 빈 문자열.
    emotion_context = build_emotion_context(db, current_user.id)
    # 설문 프로파일 → 오늘의 개인화 지시(렌즈/스레드/금기). 신호 없으면 빈 문자열.
    survey_context = build_survey_context(db, current_user.id)
    # 최근 동기 점검(중요도·자신감 변화) → 같은 개인화 지시 덩어리에 덧붙인다.
    survey_context = "\n\n".join(
        c for c in (survey_context, build_motivation_context(db, current_user.id)) if c
    )

    # event_stream() 은 이 함수가 응답을 반환한 *뒤에* 실행된다. 그때 요청
    # 스코프의 db 세션은 이미 닫혔을 수 있으므로, 넘길 값은 미리 평범한
    # dict/숫자로 빼두고 AI 메시지는 제너레이터 전용 세션으로 따로 저장한다.
    user_id = current_user.id
    user_event = _ndjson(
        {
            "type": "user",
            "message": ChatMessageOut.model_validate(user_msg).model_dump(
                mode="json"
            ),
        }
    )

    def _normal_reply():
        return chat_completion_stream(
            history,
            diet_context=diet_context,
            exercise_context=exercise_context,
            survey_context=survey_context,
            emotion_context=emotion_context,
        )

    def _pick_reply():
        """(안전 대화 방식 또는 None, 답변 조각들). 채점이 끝나기 전에는 한 글자도 내보내지 않는다."""
        normal = first = None
        if followup is None and not chat_safety.find_words(payload.text):
            # 대부분은 보통 대화다 — 채점을 기다리는 동안 답변을 미리 만들기 시작한다
            normal = _normal_reply()
            first = chat_safety.prefetch(normal)
        result = chat_safety.wait(safety, payload.text, followup)
        mode = chat_safety.reply_mode(result, followup)
        if mode is None:
            return None, _normal_reply() if normal is None else _resume(first, normal)
        if first is not None:
            first.add_done_callback(lambda _: normal.close())  # 쓰지 않을 답변. 받는 중이면 끝난 뒤 닫는다
        # 처음 받아 줄 때는 식단·운동 자료를 주지 않는다. 이어지는 대화에서는 식단을 물을 수 있어 다시 준다
        # (설문 지시도 — 섭식 위험이 있는 사람에게 하면 안 되는 말이 들어 있다).
        data = mode == "followup"
        return mode, chat_completion_stream(
            history,
            diet_context=diet_context if data else None,
            exercise_context=exercise_context if data else None,
            survey_context=survey_context if data else None,
            instruction=chat_safety.INSTRUCTIONS[mode],
            fallback=chat_safety.FALLBACKS[mode],
        )

    def event_stream():
        yield user_event

        chunks: list[str] = []
        mode, deltas = _pick_reply()
        for delta in deltas:
            chunks.append(delta)
            yield _ndjson({"type": "delta", "text": delta})
        if mode:
            line = chat_safety.missing_hotline(mode, "".join(chunks), recent_ai)
            if line:
                delta = f"\n\n{line}" if chunks else line
                chunks.append(delta)
                yield _ndjson({"type": "delta", "text": delta})

        ai_text = "".join(chunks).strip() or CHAT_MOCK_RESPONSE

        with SessionLocal() as session:
            ai_msg = ChatMessage(
                user_id=user_id, role=ChatRole.ai, text=ai_text
            )
            session.add(ai_msg)
            session.commit()
            session.refresh(ai_msg)
            done_event = _ndjson(
                {
                    "type": "done",
                    "message": ChatMessageOut.model_validate(ai_msg).model_dump(
                        mode="json"
                    ),
                }
            )
        yield done_event

    return StreamingResponse(event_stream(), media_type="application/x-ndjson")


@router.post("/opener")
def opener(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_ai_consented_user),
) -> StreamingResponse:
    """기분 체크인 직후, AI 가 먼저 건네는 인사를 NDJSON 스트림으로 흘려보낸다.

    유저 메시지 없이 AI 메시지만 생성·저장한다(send_message 와 달리 "user"
    이벤트 없음). 프론트는 /api/emotion/log 성공 직후 이 엔드포인트를 호출한다.

    스트림 이벤트:
      {"type": "delta", "text": "..."}   — AI 인사 조각
      {"type": "done",  "message": {...}} — AI 메시지 저장 완료
    """
    # 컨텍스트는 요청 스코프 db 가 살아있을 때 미리 문자열로 떠둔다(event_stream
    # 안에서는 세션이 닫혀 있을 수 있음).
    diet_context = build_diet_context(db, current_user.id)
    exercise_context = _exercise_with_health(db, current_user)
    emotion_context = build_emotion_context(db, current_user.id)
    survey_context = build_survey_context(db, current_user.id)
    # 최근 동기 점검(중요도·자신감 변화) → 같은 개인화 지시 덩어리에 덧붙인다.
    survey_context = "\n\n".join(
        c for c in (survey_context, build_motivation_context(db, current_user.id)) if c
    )
    user_id = current_user.id

    def event_stream():
        chunks: list[str] = []
        for delta in chat_opener_stream(
            diet_context=diet_context,
            exercise_context=exercise_context,
            emotion_context=emotion_context,
            survey_context=survey_context,
        ):
            chunks.append(delta)
            yield _ndjson({"type": "delta", "text": delta})

        ai_text = "".join(chunks).strip() or CHAT_OPENER_MOCK_RESPONSE

        with SessionLocal() as session:
            ai_msg = ChatMessage(
                user_id=user_id, role=ChatRole.ai, text=ai_text
            )
            session.add(ai_msg)
            session.commit()
            session.refresh(ai_msg)
            done_event = _ndjson(
                {
                    "type": "done",
                    "message": ChatMessageOut.model_validate(ai_msg).model_dump(
                        mode="json"
                    ),
                }
            )
        yield done_event

    return StreamingResponse(event_stream(), media_type="application/x-ndjson")


@router.delete("/messages", status_code=status.HTTP_204_NO_CONTENT)
def clear_history(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> None:
    """Wipe the current user's chat history (e.g. '대화 초기화' 버튼용)."""
    db.query(ChatMessage).filter(ChatMessage.user_id == current_user.id).delete()
    db.commit()
