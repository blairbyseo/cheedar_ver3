import { useAuth } from "../auth/AuthContext";

/* 회원 옆의 기관 표시. 운영팀·슈퍼가 기관 회원을 함께 볼 때만 뜬다
 * (서버가 기관 계정에게는 site_code 를 내려 주지 않는다). */
export default function SiteChip({ code }) {
  const { scope } = useAuth();
  if (!code) return null;
  const name = scope?.sites.find((s) => s.code === code)?.name || code;
  return <span className="site-chip" title={`기관: ${name}`}>{name}</span>;
}
