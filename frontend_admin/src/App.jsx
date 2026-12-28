import { Navigate, Route, Routes } from "react-router-dom";

import { useAuth } from "./auth/AuthContext";
import Sidebar from "./components/Sidebar";
import IncludeSitesBar from "./sites/IncludeSitesBar";
import { useIncludeSites } from "./sites/includeSites";
import SiteAdmin from "./pages/SiteAdmin";
import Dashboard from "./pages/Dashboard";
import HealthMonitor from "./pages/HealthMonitor";
import Inquiries from "./pages/Inquiries";
import InviteCodes from "./pages/InviteCodes";
import Login from "./pages/Login";
import RewardClaims from "./pages/RewardClaims";
import SafetyEvents from "./pages/SafetyEvents";
import UserDetail from "./pages/UserDetail";
import UserManagement from "./pages/UserManagement";

// 로그인(관리자)된 경우에만 사이드바 + 본문 레이아웃을 보여준다.
// includeBar: 목록·통계 화면 위에 "○○ 포함" 체크박스를 둔다. 선택이 바뀌면 key 가 바뀌어
// 화면이 처음부터 다시 불러온다 — 모든 목록이 같은 범위를 보게 하는 가장 단순한 방법.
function AdminLayout({ children, includeBar }) {
  const included = useIncludeSites();
  return (
    <div className="admin-shell">
      <Sidebar />
      <main className="admin-main">
        {includeBar && <IncludeSitesBar />}
        <div key={includeBar ? included : "fixed"}>{children}</div>
      </main>
    </div>
  );
}

// 관리자가 아니면 로그인 페이지로 보낸다.
// only: 이 화면을 볼 수 있는 계정 종류. 아니면 대시보드로 돌려보낸다
// (화면 편의일 뿐 — 실제 차단은 서버가 한다).
// rewards: 기관 계정은 현금 보상이 켜져 있을 때만 볼 수 있는 화면.
function RequireAdmin({ children, only, rewards = false, includeBar = false }) {
  const { admin, scope, loading } = useAuth();
  if (loading) return <div className="page-loading">불러오는 중…</div>;
  if (!admin) return <Navigate to="/login" replace />;
  if (only && !only.includes(scope?.kind)) return <Navigate to="/" replace />;
  if (rewards && !scope?.showRewardClaims) return <Navigate to="/" replace />;
  return <AdminLayout includeBar={includeBar}>{children}</AdminLayout>;
}

export default function App() {
  return (
    <Routes>
      <Route path="/login" element={<Login />} />
      <Route
        path="/"
        element={
          <RequireAdmin includeBar>
            <Dashboard />
          </RequireAdmin>
        }
      />
      <Route
        path="/users"
        element={
          <RequireAdmin includeBar>
            <UserManagement />
          </RequireAdmin>
        }
      />
      <Route
        path="/health"
        element={
          <RequireAdmin includeBar>
            <HealthMonitor />
          </RequireAdmin>
        }
      />
      <Route
        path="/safety"
        element={
          <RequireAdmin includeBar>
            <SafetyEvents />
          </RequireAdmin>
        }
      />
      <Route
        path="/rewards"
        element={
          <RequireAdmin includeBar rewards>
            <RewardClaims />
          </RequireAdmin>
        }
      />
      <Route
        path="/inquiries"
        element={
          <RequireAdmin includeBar>
            <Inquiries />
          </RequireAdmin>
        }
      />
      <Route
        path="/users/:userId"
        element={
          <RequireAdmin>
            <UserDetail />
          </RequireAdmin>
        }
      />
      <Route
        path="/invite-codes"
        element={
          <RequireAdmin only={["staff", "super"]}>
            <InviteCodes />
          </RequireAdmin>
        }
      />
      <Route
        path="/sites"
        element={
          <RequireAdmin only={["super"]}>
            <SiteAdmin />
          </RequireAdmin>
        }
      />
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}
