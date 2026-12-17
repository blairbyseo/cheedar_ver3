/* 홈 수면 카드의 [수정] → 아래에서 올라오는 시트(2026-12-17).
 * 모양·닫기 동작(바깥 누르기, Esc, 안드로이드 뒤로가기)은 주간 수면 시트(SleepWeekSheet)와 같다. */
import { useEffect } from "react";
import { Capacitor } from "@capacitor/core";
import { App as CapApp } from "@capacitor/app";
import SleepTimeEditor from "./SleepTimeEditor";
import "./SleepWeekSheet.css";

export default function SleepEditSheet({ night, onClose, onSaved }) {
  useEffect(() => {
    const onKey = (e) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", onKey);
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      window.removeEventListener("keydown", onKey);
      document.body.style.overflow = prevOverflow;
    };
  }, [onClose]);

  useEffect(() => {
    if (!Capacitor.isNativePlatform()) return undefined;
    let handle = null;
    let disposed = false;
    CapApp.addListener("backButton", () => onClose()).then((h) => {
      if (disposed) h.remove();
      else handle = h;
    });
    return () => {
      disposed = true;
      handle?.remove();
    };
  }, [onClose]);

  return (
    <div className="sws-overlay" onClick={onClose} role="presentation">
      <div
        className="sws-sheet"
        role="dialog"
        aria-modal="true"
        aria-label="잠든 시각과 일어난 시각 고치기"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="sws-grip" aria-hidden="true" />
        <SleepTimeEditor night={night} onCancel={onClose} onSaved={onSaved} />
      </div>
    </div>
  );
}
