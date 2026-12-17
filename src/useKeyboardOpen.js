import { useEffect } from "react";

/* 휴대폰 키보드가 떠 있는 동안 <body> 에 "keyboard-open" 클래스를 붙인다(2026-12-17).
 *
 * 채팅 입력칸을 누르면 키보드 위로 하단 탭바·채팅 제목·안내 카드가 그대로 남아
 * 대화가 두 줄밖에 안 보였다. CSS 가 이 클래스를 보고 그것들을 잠시 숨긴다
 * (App.css .tabs, Chat.css).
 *
 * 판단: 글 입력칸에 커서가 있고, 화면 높이가 평소(가장 컸던 높이)보다 150px 넘게 줄었을 때.
 * 앱(Capacitor)은 키보드만큼 WebView 를 줄이므로 높이로 알 수 있다. 커서 조건을 같이 보는 건
 * 화면 분할처럼 키보드 없이 높이만 줄어든 경우를 빼기 위해서다. 컴퓨터 브라우저에선 높이가 안 줄어 아무 일도 없다.
 */
const KEYBOARD_MIN_PX = 150;
const CLASS_NAME = "keyboard-open";

function isTextField(el) {
  if (!el) return false;
  if (el.isContentEditable) return true;
  if (el.tagName === "TEXTAREA") return true;
  if (el.tagName !== "INPUT") return false;
  return !["button", "checkbox", "radio", "range", "submit", "file", "color"].includes(el.type);
}

export default function useKeyboardOpen() {
  useEffect(() => {
    let baseline = window.innerHeight;
    let width = window.innerWidth;

    const update = () => {
      // 가로·세로를 돌리면 평소 높이가 바뀌니 다시 잰다
      if (window.innerWidth !== width) {
        width = window.innerWidth;
        baseline = window.innerHeight;
      }
      baseline = Math.max(baseline, window.innerHeight);
      const open =
        isTextField(document.activeElement) && baseline - window.innerHeight > KEYBOARD_MIN_PX;
      document.body.classList.toggle(CLASS_NAME, open);
    };

    // focusout 직후엔 다음 칸으로 커서가 옮겨 가는 중일 수 있어 한 박자 뒤에 본다
    const later = () => setTimeout(update, 0);

    window.addEventListener("resize", update);
    // 키보드를 내리지 않고 입력칸에서 벗어나는 경우(전송 버튼 등)도 바로 반영
    document.addEventListener("focusin", update);
    document.addEventListener("focusout", later);
    return () => {
      window.removeEventListener("resize", update);
      document.removeEventListener("focusin", update);
      document.removeEventListener("focusout", later);
      document.body.classList.remove(CLASS_NAME);
    };
  }, []);
}
