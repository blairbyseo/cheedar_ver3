import { useAuth } from "../auth/AuthContext";
import { setIncludeSites, useIncludeSites } from "./includeSites";

/* 운영팀·슈퍼 화면 위쪽의 "신세계병원 포함" 체크박스.
 * 기관 회원은 기본으로 숨겨져 있고, 체크한 기관의 회원만 목록·검색·통계에 함께 나온다. */
export default function IncludeSitesBar() {
  const { scope } = useAuth();
  const selected = useIncludeSites();
  if (!scope || scope.kind === "site" || scope.sites.length === 0) return null;

  const chosen = new Set(selected.split(",").filter(Boolean));
  const toggle = (code) => {
    const next = new Set(chosen);
    if (next.has(code)) next.delete(code);
    else next.add(code);
    setIncludeSites([...next]);
  };

  return (
    <div className="include-sites-bar">
      <span className="include-sites-label">기관 회원</span>
      {scope.sites.map((s) => (
        <label key={s.code} className="include-sites-item">
          <input type="checkbox" checked={chosen.has(s.code)} onChange={() => toggle(s.code)} />
          {s.name} 포함
        </label>
      ))}
      <span className="include-sites-hint">
        {chosen.size === 0 ? "지금은 기관 회원을 숨기고 있어요." : "체크한 기관의 회원을 함께 보고 있어요."}
      </span>
    </div>
  );
}
