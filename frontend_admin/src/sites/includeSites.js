/* 운영팀·슈퍼의 "○○ 포함" 선택 — 기관 회원을 목록에 함께 볼지.
 *
 * 선택은 sessionStorage 에 둔다: 목록·검색·대시보드 등 모든 화면이 같은 범위를 보고,
 * 브라우저를 닫으면 풀려서 다음에 열 때는 다시 '기관 회원 숨김'에서 시작한다.
 * 이것은 화면 정리일 뿐이다 — 누가 무엇을 볼 수 있는지는 서버(app/core/scope.py)가 정한다.
 */
import { useSyncExternalStore } from "react";

const KEY = "cheddar-admin:include-sites";
const listeners = new Set();

function read() {
  try {
    return sessionStorage.getItem(KEY) || "";
  } catch {
    return "";
  }
}

/** API 요청에 붙일 값: "ssg,kdj" 또는 undefined(아무 기관도 포함하지 않음). */
export function includeSitesParam() {
  return read() || undefined;
}

export function setIncludeSites(codes) {
  const value = [...new Set(codes)].sort().join(",");
  try {
    if (value) sessionStorage.setItem(KEY, value);
    else sessionStorage.removeItem(KEY);
  } catch {
    /* 저장이 막힌 브라우저 — 선택이 유지되지 않을 뿐 */
  }
  listeners.forEach((fn) => fn());
}

function subscribe(fn) {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

/** 지금 포함하기로 고른 기관 코드 문자열("ssg,kdj"). 바뀌면 다시 그린다. */
export function useIncludeSites() {
  return useSyncExternalStore(subscribe, read);
}
