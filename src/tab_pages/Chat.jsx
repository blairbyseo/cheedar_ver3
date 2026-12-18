/*5-2. Chat.jsx: App.jsx 파일에 걸림 */
import { useEffect, useRef, useState } from "react";
import { RotateCcw } from "lucide-react";
import { usePoints } from "../usePoints";
import MoodOpener from "./MoodOpener";
import { useAiConsent } from "../notice/AiConsent";
import { HealthSourcesLink } from "../notice/HealthSources";

// 첫 진입 안내 메시지 (DB에 저장되진 않고 화면에만 보이는 인삿말)
// 채팅 상태는 부모(MainShell)로 끌어올렸으므로, 초기값으로 쓰기 위해 export 한다.
export const WELCOME_MESSAGE = {
  role: "ai",
  text: "안녕하세요! 체다에게 궁금한 점을 물어봐주세요.",
};

// 채팅 상태(messages/isSending/errorText/draft)는 더 이상 이 컴포넌트가 소유하지 않고
// 부모로부터 props 로 받는다. 탭을 옮겨 Chat 이 언마운트돼도 부모가 상태를 계속 보관하므로
// 다시 돌아왔을 때 인삿말·로딩 표시·진행 중인 답변이 그대로 유지된다.
function Chat({
  messages,
  setMessages,
  isSending,
  setIsSending,
  errorText,
  setErrorText,
  draft,
  setDraft,
}) {
  // 헤더 우상단 포인트 — 현재 로그인한 환자의 CP
  const point = usePoints()?.cp ?? 0;

  const { ensureAiConsent } = useAiConsent();
  const bottomRef = useRef(null);
  // 오늘 기분 카드(MoodOpener) — 다음 날 채팅에 들어오면 지난 대화 아래에 붙어 입력창 뒤로 숨었다(2026-12-18).
  const moodRef = useRef(null);
  // 카드로 내려왔을 때 위에 지난 대화가 있다는 걸 알리는 "↑ 지난 대화" 버튼(2026-12-18 사용자 요청).
  // 오늘 기분 카드가 떠 있고, 채팅창이 맨 위에서 조금이라도 내려와 있을 때만 보인다.
  const threadRef = useRef(null);
  // 한 번 위로 올려 지난 대화를 봤으면(버튼을 누르거나 직접 스크롤) 다시 내려와도 띄우지 않는다.
  const [hasOlderAbove, setHasOlderAbove] = useState(false);
  const [olderHintDone, setOlderHintDone] = useState(false);
  const lastScrollTopRef = useRef(0);
  const handleThreadScroll = (e) => {
    const top = e.currentTarget.scrollTop;
    if (top < lastScrollTopRef.current - 10) setOlderHintDone(true);
    lastScrollTopRef.current = top;
    setHasOlderAbove(top > 40);
  };
  const scrollToOlder = () => {
    setOlderHintDone(true);
    const t = threadRef.current;
    if (t) t.scrollBy({ top: -Math.round(t.clientHeight * 0.8), behavior: "smooth" });
  };
  const initialScrollPendingRef = useRef(true);

  // 기분 체크인(MoodOpener) 표시 여부.
  //  null = 아직 모름(today-status 응답 전), true = 오늘 미기록 → 카드 표시,
  //  false = 오늘 이미 기록 → 숨김. 채팅 탭 진입(마운트) 시 1회 조회한다.
  //  서버가 KST 자정 경계로 "오늘"을 판정하므로, 기록 후엔 다음 날까지 다시 안 뜬다.
  const [moodNeeded, setMoodNeeded] = useState(null);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const res = await fetch("/api/emotion/today-status", {
          credentials: "include",
        });
        if (!res.ok) throw new Error(`emotion today-status ${res.status}`);
        const data = await res.json();
        if (!cancelled) setMoodNeeded(!data.has_logged_today);
      } catch (err) {
        // 조회 실패 시엔 굳이 띄우지 않는다(과한 노출 < 조용한 누락).
        console.error("[Chat] emotion today-status failed:", err);
        if (!cancelled) setMoodNeeded(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  // 채팅창 자동 스크롤
  // - 첫 진입 시 과거 기록 로드 직후: 즉시 점프해서 처음부터 가장 최근 대화가 보이게
  // - 이후 새 메시지 추가/AI 응답 중: 부드럽게 스크롤
  useEffect(() => {
    const isInitial =
      initialScrollPendingRef.current && messages.length > 1;
    // 입력중(●●●) 표시가 막 나타난 순간에는 즉시 점프한다.
    // 앱(CapacitorHttp)은 전송 직후 네이티브 HTTP 응답을 기다리느라 JS 가
    // 묶여서 smooth 스크롤이 끝까지 굴러가지 못한다. 그러면 점이 화면 아래에
    // 그려진 채 사용자 눈에는 "안 뜨는" 것으로 보인다.
    // 처음 들어왔을 때 오늘 기분 카드가 있으면, 지난 대화 맨 끝이 아니라 카드 윗부분부터 보이게 한다.
    if (isInitial && moodRef.current) {
      moodRef.current.scrollIntoView({ behavior: "auto", block: "start" });
    } else {
      bottomRef.current?.scrollIntoView({
        behavior: isInitial || isSending ? "auto" : "smooth",
        block: "end",
      });
    }
    if (isInitial) initialScrollPendingRef.current = false;
  }, [messages, isSending]);

  // 오늘 기분 카드는 서버 응답(today-status)이 온 뒤에 나타나, 위의 첫 스크롤보다 늦을 때가 많다.
  // 카드가 처음 나타나는 순간 카드 윗부분이 보이게 내린다(카드가 길어 끝에 맞추면 제목이 잘린다).
  useEffect(() => {
    if (moodNeeded !== true) return;
    const id = requestAnimationFrame(() =>
      moodRef.current?.scrollIntoView({ behavior: "auto", block: "start" })
    );
    return () => cancelAnimationFrame(id);
  }, [moodNeeded]);

  // 키보드가 올라와 채팅창이 줄어들면 가장 최근 대화가 보이게 다시 맨 아래로(2026-12-17).
  // 입력칸 onFocus 의 스크롤은 키보드가 다 올라오기 전에 끝나서, 줄어든 뒤 한 번 더 내린다.
  useEffect(() => {
    const onResize = () => {
      if (document.activeElement?.classList.contains("chat-input")) {
        bottomRef.current?.scrollIntoView({ behavior: "auto", block: "end" });
      }
    };
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, []);

  // 기존 대화 이력 불러오기는 부모(MainShell)에서 앱 진입 시 1회만 수행한다.
  // (Chat 은 탭을 옮길 때마다 재마운트되므로 여기서 불러오면 매번 덮어쓰게 됨)

  async function handleReset() {
    if (isSending) return;
    const ok = window.confirm("대화 기록을 모두 지울까요?");
    if (!ok) return;

    try {
      const res = await fetch("/api/chat/messages", {
        method: "DELETE",
        credentials: "include",
      });
      if (!res.ok && res.status !== 204) throw new Error(`reset ${res.status}`);
      setMessages([WELCOME_MESSAGE]);
      setErrorText("");
    } catch (err) {
      console.error("[Chat] reset failed:", err);
      setErrorText("대화 초기화에 실패했어요.");
    }
  }

  // 브라우저가 화면을 한 번 그릴 때까지 기다린다.
// setState 직후 곧바로 무거운 요청을 시작하면 그 상태가 화면에 반영되지
// 못하는데, 앱(CapacitorHttp)에서 특히 그렇다. rAF 두 번을 기다려야 그리기가
// 실제로 끝난 다음 프레임이 보장된다.
function paintFrame() {
  return new Promise((resolve) => {
    requestAnimationFrame(() => requestAnimationFrame(() => resolve()));
  });
}

// 스트림으로 들어온 이벤트 1건을 화면 상태에 반영
  function applyStreamEvent(event) {
    if (event.type === "user") {
      // 낙관적으로 그려둔 유저 메시지를 서버가 저장한 실제 메시지로 교체
      setMessages((prev) =>
        prev.map((m) => (m._pending ? event.message : m))
      );
    } else if (event.type === "delta") {
      setMessages((prev) => {
        const last = prev[prev.length - 1];
        if (last?._streaming) {
          // 진행 중인 AI 버블에 글자를 이어 붙임
          const grown = { ...last, text: last.text + event.text };
          return [...prev.slice(0, -1), grown];
        }
        // 첫 글자 — 새 AI 버블을 만든다
        return [...prev, { role: "ai", text: event.text, _streaming: true }];
      });
    } else if (event.type === "done") {
      // 스트리밍 버블을 서버가 저장한 최종 메시지(id 포함)로 교체
      setMessages((prev) => [
        ...prev.filter((m) => !m._streaming),
        event.message,
      ]);
      // 답변이 끝났으니 입력창을 바로 풀어준다
      // (setMessages 와 같은 배치로 처리돼 입력중 애니메이션 깜빡임 방지)
      setIsSending(false);
    }
  }

  // NDJSON 스트림 응답을 끝까지 읽어 한 줄(이벤트)씩 화면에 반영한다.
  // 일반 전송(handleSubmit)과 기분 체크인 직후 opener(triggerOpener)가 공용으로 쓴다.
  async function consumeNdjson(res) {
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";

    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });

      // 줄바꿈 단위로 끊어, 완성된 줄만 파싱 (조각난 줄은 buffer에 남김)
      let nl;
      while ((nl = buffer.indexOf("\n")) >= 0) {
        const line = buffer.slice(0, nl).trim();
        buffer = buffer.slice(nl + 1);
        if (line) applyStreamEvent(JSON.parse(line));
      }
    }

    // 줄바꿈 없이 끝난 마지막 줄도 처리한다. 앱(CapacitorHttp)은 응답을 줄 단위로 읽어
    // 다시 이으면서 맨 끝 줄바꿈을 버리므로, 마지막 "done" 이벤트가 여기 남는다.
    // 이걸 버리면 AI 버블의 _streaming 표시가 영영 안 지워져 다음 전송부터 입력중(●●●)이
    // 안 뜬다 — 앱을 새로 켠 뒤 첫 질문에서만 보이던 원인 (2026-10-26 실기기 확인).
    const rest = (buffer + decoder.decode()).trim();
    if (rest) applyStreamEvent(JSON.parse(rest));
  }

  // 기분 체크인 직후, AI 가 먼저 인사하도록 opener 스트림을 받아 화면에 흘린다.
  // 유저 메시지 없이 AI 버블만 생긴다(서버 /api/chat/opener 는 "user" 이벤트를 안 보냄).
  async function triggerOpener() {
    // 외부 AI 로 기록 요약을 보내므로 먼저 동의를 받는다(거절하면 인사 생략)
    if (!(await ensureAiConsent())) return;
    setIsSending(true);
    setErrorText("");
    await paintFrame(); // 입력중 표시를 먼저 그린다 (handleSubmit 과 같은 이유)
    try {
      const res = await fetch("/api/chat/opener", {
        method: "POST",
        credentials: "include",
      });
      if (!res.ok || !res.body) throw new Error(`opener ${res.status}`);
      await consumeNdjson(res);
    } catch (err) {
      console.error("[Chat] opener failed:", err);
      // opener 는 부가 기능이라 실패해도 조용히 넘어간다(에러 배너까지는 띄우지 않음).
      setMessages((prev) => prev.filter((m) => !m._streaming));
    } finally {
      setIsSending(false);
    }
  }

  // MoodOpener 가 기록에 성공하면: 카드를 감추고 곧바로 AI 인사를 트리거한다.
  function handleMoodLogged() {
    setMoodNeeded(false);
    triggerOpener();
  }

  async function handleSubmit(e) {
    e.preventDefault();
    const text = draft.trim();
    if (!text || isSending) return;
    // 외부 AI(OpenAI)로 메시지를 보내기 전 동의 확인 — 거절하면 입력 내용은 그대로 둔다
    if (!(await ensureAiConsent())) return;

    // 사용자 메시지를 먼저 화면에 그려 즉시 피드백
    const optimisticUser = { role: "user", text, _pending: true };
    setMessages((prev) => [...prev, optimisticUser]);
    setDraft("");
    setIsSending(true);
    setErrorText("");

    // 요청을 시작하기 전에 화면을 한 번 그리게 양보한다.
    // 앱은 CapacitorHttp(네이티브 HTTP)로 응답을 통째로 받아오는데, 그 사이
    // JS 가 묶여서 입력중(●●●) 표시가 아예 그려지지 못한 채 답변만 뜬다.
    await paintFrame();

    try {
      const res = await fetch("/api/chat/messages", {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text }),
      });
      if (!res.ok || !res.body) throw new Error(`send ${res.status}`);
      await consumeNdjson(res);
    } catch (err) {
      console.error("[Chat] send failed:", err);
      // 낙관적 유저 메시지/진행 중이던 AI 버블을 걷어낸다
      setMessages((prev) => prev.filter((m) => !m._pending && !m._streaming));
      setErrorText("메시지 전송에 실패했어요. 다시 시도해주세요.");
    } finally {
      setIsSending(false);
    }
  }

  return (
    <div className="chat-page">
      {/* 홈과 동일한 헤더 — 로고 + 포인트 요약 */}
      <header className="home-header">
        <h1 className="home-logo">Cheddar</h1>
        <div className="point-summary">
          <span className="point-badge">P</span>
          <strong>{point.toLocaleString()}</strong>
        </div>
      </header>

      <section className="chat-title-section">
        <h2 className="chat-title">체다 AI</h2>
        <p className="chat-subtitle">식사와 하루 이야기를 편하게 나눠보세요</p>
      </section>

      <section className="chat-info-card">
        <span className="chat-info-card-text">
          오늘 식사나 기분을 체다와 이야기해 보세요
        </span>
        <button
          type="button"
          className="chat-reset-button"
          onClick={handleReset}
          disabled={isSending}
          aria-label="대화 초기화"
          title="대화 초기화"
        >
          <RotateCcw size={13} strokeWidth={2.2} />
        </button>
      </section>

      <section className="chat-thread" ref={threadRef} onScroll={handleThreadScroll}>
        {moodNeeded === true && hasOlderAbove && !olderHintDone && (
          <div className="chat-older-hint-wrap">
            <button type="button" className="chat-older-hint" onClick={scrollToOlder}>
              ↑ 지난 대화
            </button>
          </div>
        )}
        {messages.map((m, idx) => (
          <div key={m.id ?? `tmp-${idx}`} className={`chat-message message-${m.role}`}>
            {m.role === "ai" && (
              <span className="chat-avatar">
                <img src="/cheese/normal.svg" alt="체다" />
              </span>
            )}
            <div className={`chat-bubble bubble-${m.role}`}>{m.text}</div>
          </div>
        ))}
        {/* 점 애니메이션은 첫 글자가 오기 전까지만 — 글자가 흐르기 시작하면 버블 자체가 신호 */}
        {isSending && !messages.some((m) => m._streaming) && (
          <div className="chat-message message-ai">
            <span className="chat-avatar">
              <img src="/cheese/normal.svg" alt="체다" />
            </span>
            <div className="chat-bubble bubble-ai chat-typing" aria-label="입력 중">
              <span className="chat-typing-dot" />
              <span className="chat-typing-dot" />
              <span className="chat-typing-dot" />
            </div>
          </div>
        )}
        {/* 기분 체크인 — 오늘 미기록일 때만, 대화 흐름 맨 아래에 카드로 노출.
            확인을 누르면 사라지고 AI 가 먼저 인사(opener)를 건넨다. */}
        {moodNeeded === true && !isSending && (
          <div ref={moodRef} className="chat-mood-anchor">
            <MoodOpener onLogged={handleMoodLogged} />
          </div>
        )}
        <div ref={bottomRef} />
      </section>

      {errorText && (
        <div style={{ padding: "0 16px", color: "#c0392b", fontSize: 13 }}>
          {errorText}
        </div>
      )}

      <form className="chat-composer" onSubmit={handleSubmit}>
        <input
          type="text"
          className="chat-input"
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          onFocus={() =>
            bottomRef.current?.scrollIntoView({
              behavior: "smooth",
              block: "end",
            })
          }
          placeholder="질문을 입력해보세요"
          aria-label="질문 입력"
          disabled={isSending}
        />
        <button
          type="submit"
          className="chat-send"
          aria-label="전송"
          disabled={isSending}
        >
          ↑
        </button>
        {/* 의료 면책 — 병원 명의 앱의 AI 대화라 심사(1.4.1)·이용자 보호 모두에 필요.
            입력창 바로 아래에 두어 대화할 때 항상 보이게 한다. 지우지 말 것. */}
        <p className="chat-disclaimer">
          AI의 답변은 참고용이며 의학적 진단이나 조언을 대신하지 않아요.
          {/* 건강 정보 참고 자료 — App Store 1.4.1. 입력창 아래라 항상 쉽게 찾을 수 있다. */}
          <HealthSourcesLink />
        </p>
      </form>
    </div>
  );
}

export default Chat;
