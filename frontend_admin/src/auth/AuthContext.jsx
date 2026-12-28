/* 관리자 로그인 상태를 앱 전체에서 공유하는 Context.
 *
 * 사용자 앱의 AuthContext 와 같은 쿠키 기반 방식이지만, 한 가지가 다르다:
 * "로그인 됨" 만으로는 부족하고 반드시 is_admin === true 여야 한다.
 * 일반 회원이 같은 아이디로 로그인하면 곧바로 로그아웃시키고 막는다.
 *
 * scope 는 관리자 계정의 종류다: { kind: "site" | "staff" | "super", site, sites, showRewardClaims }.
 * 화면은 이것으로 메뉴를 가르지만 그것은 편의일 뿐이고, 실제 차단은 서버가 한다.
 */
import { createContext, useContext, useEffect, useState } from "react";

import { api } from "../api/api";
import { setIncludeSites } from "../sites/includeSites";

const AuthContext = createContext(null);

// 범위를 못 받아 오면(서버가 아직 옛 버전 등) 가장 좁은 메뉴로 둔다 — 화면이 깨지지 않게.
async function loadScope() {
  try {
    const s = await api.scope();
    return {
      kind: s.kind,
      site: s.site || null,
      sites: s.sites || [],
      // 기관 계정은 현금 보상이 켜져 있다고 서버가 알려 줄 때만 '현금 보상 신청'을 본다.
      showRewardClaims: s.kind !== "site" || s.show_reward_claims === true,
    };
  } catch {
    return { kind: "staff", site: null, sites: [], showRewardClaims: false };
  }
}

export function AuthProvider({ children }) {
  const [admin, setAdmin] = useState(null);
  const [scope, setScope] = useState(null);
  const [loading, setLoading] = useState(true);

  // 앱 시작 시 한 번: 쿠키가 유효하고 관리자면 admin 채움, 아니면 null
  useEffect(() => {
    (async () => {
      try {
        const me = await api.me();
        if (me?.is_admin) setScope(await loadScope());
        setAdmin(me?.is_admin ? me : null);
      } catch {
        setAdmin(null);
      } finally {
        setLoading(false);
      }
    })();
  }, []);

  // 아이디/비밀번호 로그인 — 성공해도 관리자가 아니면 거부한다.
  async function login(userId, password) {
    const { user } = await api.login(userId, password);
    if (!user?.is_admin) {
      // 일반 회원이 로그인된 상태로 남지 않도록 쿠키를 즉시 비운다.
      await api.logout().catch(() => {});
      throw new Error("관리자 권한이 없는 계정이에요.");
    }
    setScope(await loadScope());
    setAdmin(user);
    return user;
  }

  async function logout() {
    try {
      await api.logout();
    } finally {
      setAdmin(null);
      setScope(null);
      setIncludeSites([]); // 다음 사람이 같은 창으로 로그인해도 '기관 회원 숨김'에서 시작
    }
  }

  return (
    <AuthContext.Provider value={{ admin, scope, loading, login, logout }}>
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside <AuthProvider>");
  return ctx;
}
