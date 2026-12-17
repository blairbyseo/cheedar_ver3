/*2. App.jsx — 라우팅 + 인증 컨텍스트의 루트 */

import './App.css'
import './Point.css'
import './Chat.css'
import './Diet.css'
import './Settings.css'
import './Login.css'
import './Ranking.css'
import './WeeklyReport.css'
import './Exercise.css'

import { useEffect, useRef, useState } from 'react';
import { Route, Routes } from 'react-router-dom';

import Home from './tab_pages/Home';
import Diet from './tab_pages/Diet';
import Chat, { WELCOME_MESSAGE } from './tab_pages/Chat';
import Point from './tab_pages/Point';
import Settings from './tab_pages/Settings';
import Ranking from './tab_pages/Ranking';
import WeeklyReport from './tab_pages/WeeklyReport';
import TabBar from './TabBar';
import useKeyboardOpen from './useKeyboardOpen';

import Survey from './survey/onboarding/OnboardingSurvey';
import { getNextSurvey } from './utils/survey';

import { AuthProvider, useAuth } from './auth/AuthContext';
import { useTabTelemetry } from './useTabTelemetry';
import LoginPage from './auth/LoginPage';
import SignupPage from './auth/SignupPage';
import OAuthKakaoCallback from './auth/OAuthKakaoCallback';
import ProtectedRoute from './auth/ProtectedRoute';
import { KakaoDeepLinkHandler } from './auth/kakaoNative';
import { syncMealReminders } from './notifications/mealReminders';
import { syncWeeklyReportReminder } from './notifications/reportReminder';
import { checkRankUp, setRankOwner } from './notifications/rankAlert';
import { subscribePointsChanged } from './usePoints';
import { LocalNotifications } from '@capacitor/local-notifications';
import { checkAppUpdate } from './appUpdate';
import { syncHealthIfEnabled, syncWatchSleepIfEnabled, isNativeApp } from './health/healthData';
import { App as CapApp } from '@capacitor/app';
import MotivationCheck from './MotivationCheck';
import HealthInvite from './health/HealthInvite';
import { uploadPendingNights, ensureAutoSleep, startTonightSleep, SLEEP_NIGHT_NOTIFICATION_EXTRA } from './sleep/sleepSound';
import { AiConsentProvider } from './notice/AiConsent';
import Tutorial from './tutorial/Tutorial';
import { shouldShowTutorial } from './tutorial/tutorialSteps';

/* 로그인 이후 보여줄 메인 화면 — 탭 5개 + 하단 TabBar */
function MainShell() {
  const [activeTab, setActiveTab] = useState("home");
  // 로그인한 사용자 닉네임 — 설문 Welcome 인사("OO님, 반가워요!")에 쓴다.
  const { user } = useAuth();

  // 탭 전환을 페이지 이동으로 계측 — 관리자 분석(페이지 소요시간/동선)용 샘플 적재.
  // (hook 규칙상 surveyData 조기 return 보다 위에서 호출해야 한다.)
  useTabTelemetry(activeTab);
  // 키보드가 떠 있는 동안 body.keyboard-open — 탭바 등을 숨겨 채팅 내용이 보이게(2026-12-17)
  useKeyboardOpen();

  // ── 채팅 상태를 여기(부모)로 끌어올림 ──────────────────────────────
  // MainShell 은 탭을 바꿔도 언마운트되지 않으므로, 채팅 탭을 떠났다 돌아와도
  // 인삿말·로딩 표시·진행 중인 답변이 그대로 유지된다.
  const [chatMessages, setChatMessages] = useState([WELCOME_MESSAGE]);
  const [chatIsSending, setChatIsSending] = useState(false);
  const [chatErrorText, setChatErrorText] = useState("");
  const [chatDraft, setChatDraft] = useState("");

  // 기존 대화 이력은 앱 진입 시 딱 한 번만 불러온다. (Chat 재마운트마다 불러오면 덮어씀)
  const chatInitRef = useRef(false);
  useEffect(() => {
    if (chatInitRef.current) return;
    chatInitRef.current = true;
    (async () => {
      try {
        const res = await fetch("/api/chat/messages?limit=50", {
          credentials: "include",
        });
        if (!res.ok) throw new Error(`history ${res.status}`);
        const history = await res.json();
        if (history.length > 0) setChatMessages(history);
      } catch (err) {
        console.error("[Chat] init failed:", err);
        setChatErrorText("서버 연결에 실패했어요. 백엔드가 켜져 있는지 확인해주세요.");
      }
    })();
  }, []);

  // 식단 알림 예약을 앱 진입 시 한 번 맞춘다.
  // 예약이 설정 화면에서만 걸리면, 설정 탭을 안 열어본 사용자는 토글이 켜져
  // 보여도 알림을 못 받는다. 여기서 저장된 토글대로 예약/취소를 맞춰준다.
  // (설정에서 끈 사람은 꺼진 채로 유지된다. 웹에서는 no-op)
  useEffect(() => {
    syncMealReminders().catch((err) =>
      console.error("[Notif] 식단 알림 동기화 실패:", err),
    );
    syncWeeklyReportReminder().catch((err) =>
      console.error("[Notif] 주간 리포트 알림 동기화 실패:", err),
    );
  }, []);

  // 랭킹 상승 알림 — 순위는 내가 포인트를 받을 때만 오르므로, 포인트가 바뀐 직후
  // (refreshPoints)와 앱 진입·복귀 때 다시 확인한다. 웹은 no-op(rankAlert 안에서).
  useEffect(() => {
    if (!user?.id) return undefined;
    setRankOwner(user.id);
    checkRankUp();
    const unsubscribe = subscribePointsChanged(() => checkRankUp());
    const sub = isNativeApp()
      ? CapApp.addListener("appStateChange", ({ isActive }) => {
          if (isActive) checkRankUp();
        })
      : null;
    return () => {
      unsubscribe();
      sub?.then((h) => h.remove()).catch(() => {});
    };
  }, [user?.id]);

  // 새 버전 안내(Play 인앱 업데이트) — 앱 진입·복귀 때 확인. '나중에'면 하루 쉰다(appUpdate.js).
  useEffect(() => {
    if (!isNativeApp()) return undefined;
    checkAppUpdate();
    const sub = CapApp.addListener("appStateChange", ({ isActive }) => {
      if (isActive) checkAppUpdate();
    });
    return () => {
      sub.then((h) => h.remove()).catch(() => {});
    };
  }, []);

  // 알림을 누르면 해당 탭으로 — 주간 리포트(report)·랭킹(ranking). 식단 알림은 extra 가 없어 홈 그대로.
  useEffect(() => {
    if (!isNativeApp()) return undefined;
    const sub = LocalNotifications.addListener(
      "localNotificationActionPerformed",
      ({ notification }) => {
        const tab = notification?.extra?.tab;
        if (tab === "report" || tab === "ranking") setActiveTab(tab);
        // (아이폰) 밤 9시 수면 알림 — 누르면 오늘 밤 측정을 시작한다. 마이크는 앱이 화면에 있어야
        // 켜지므로 화면이 보이게 된 뒤에 부른다.
        if (notification?.extra?.sleep === SLEEP_NIGHT_NOTIFICATION_EXTRA) {
          const start = () => startTonightSleep();
          if (document.visibilityState === "visible") start();
          else document.addEventListener("visibilitychange", start, { once: true });
        }
      },
    );
    return () => {
      sub.then((h) => h.remove()).catch(() => {});
    };
  }, []);

  // 건강 데이터(걸음수·수면) 동기화 — 설정에서 연동을 켠 사용자만. 앱 진입 시 한 번,
  // 그리고 백그라운드에서 돌아올 때마다(10분 간격 제한은 모듈 안에서). 웹은 no-op.
  // 채팅·리포트가 "오늘 걸음수·어젯밤 수면"을 최대한 최신으로 보게 하기 위해 복귀 때도 올린다.
  useEffect(() => {
    if (!isNativeApp()) return undefined;
    syncHealthIfEnabled();
    syncWatchSleepIfEnabled(); // 워치 수면 기록(참고 보관) — 설정에서 켠 사용자만(안드로이드·아이폰)
    // 소리 수면 측정: 못 보낸 결과(밤사이 자동 측정·오프라인·끊긴 측정)를 보내고,
    // '매일 밤 자동 측정'이 재부팅 등으로 꺼져 있으면 다시 켠다(앱이 화면에 있을 때만 가능)
    uploadPendingNights();
    ensureAutoSleep();
    const sub = CapApp.addListener("appStateChange", ({ isActive }) => {
      if (isActive) {
        syncHealthIfEnabled();
        syncWatchSleepIfEnabled();
        uploadPendingNights();
        ensureAutoSleep();
      }
    });
    return () => {
      sub.then((h) => h.remove()).catch(() => {});
    };
  }, []);

  // 설문 게이트: 로그인 후 첫 진입 시 띄워야 할 설문(온보딩/주기)이 있는지 확인.
  // due 가 있으면 탭 화면 대신 설문을 전체화면으로 보여주고, 완료되면 홈으로 돌아간다.
  // (비로그인/스크린샷 우회 상태에서는 /api/survey/next 가 401 → 그냥 무시)
  const [surveyData, setSurveyData] = useState(null);
  // 설문 확인이 끝났는지 — 끝나기 전에는 튜토리얼을 띄우지 않는다(설문이 뒤늦게 화면을 덮으면 끊기므로).
  const [surveyChecked, setSurveyChecked] = useState(false);

  // 튜토리얼(기능 안내) — 이 기기에서 아직 안 본 사람(새 가입자·업데이트한 사람)에게 한 번.
  // 설정의 '앱 사용법 다시 보기'로도 연다. 떠 있는 동안 다른 홈 팝업은 기다린다.
  const [tourOpen, setTourOpen] = useState(shouldShowTutorial);
  // 설정에서 다시 볼 때는 처음부터 모두, 자동으로 뜰 때는 아직 안 본 단계만(2026-12-17)
  const [tourAll, setTourAll] = useState(false);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const data = await getNextSurvey();
        if (!cancelled && data?.due && data?.schema_json) {
          setSurveyData(data);
        }
      } catch {
        // 띄울 설문 없음 또는 비로그인 — 무시하고 메인 화면 진행
      } finally {
        if (!cancelled) setSurveyChecked(true);
      }
    })();
    return () => { cancelled = true; };
  }, []);

  if (surveyData) {
    return (
      <Survey
        data={{ ...surveyData, user_name: user?.nickname || "" }}
        onDone={() => setSurveyData(null)}
      />
    );
  }

  return (
    <div className="app">
      <div className="wholescreen">
        {activeTab === "home"     && <Home setActiveTab={setActiveTab} />}
        {activeTab === "diet"     && <Diet />}
        {activeTab === "chat"     && (
          <Chat
            messages={chatMessages}
            setMessages={setChatMessages}
            isSending={chatIsSending}
            setIsSending={setChatIsSending}
            errorText={chatErrorText}
            setErrorText={setChatErrorText}
            draft={chatDraft}
            setDraft={setChatDraft}
          />
        )}
        {activeTab === "point"    && <Point />}
        {activeTab === "settings" && <Settings onReplayTutorial={() => { setTourAll(true); setTourOpen(true); }} />}
        {/* 랭킹 — 홈의 "랭킹" 카드에서 진입. 탭바에는 없고 자체 뒤로가기 사용 */}
        {activeTab === "ranking"  && <Ranking onBack={() => setActiveTab("home")} />}
        {/* 주간 리포트 — 홈의 "주간 피드백 리포트" 카드에서 진입. 자체 뒤로가기 사용 */}
        {activeTab === "report"   && <WeeklyReport onBack={() => setActiveTab("home")} />}
      </div>
      <TabBar activeTab={activeTab} setActiveTab={setActiveTab} />
      {/* 동기 점검 — 주 1회, 앱(홈) 진입 시. 띄울지는 서버가 정한다 */}
      {!tourOpen && <MotivationCheck />}
      {/* 건강 데이터 연결 안내 — 앱에서, 연동을 한 번도 안 켜본 사용자에게만(최대 2번).
          동기 점검 창이 뜨는 진입에는 양보한다 */}
      {!tourOpen && <HealthInvite />}
      {/* 튜토리얼 — 끝나면 위 두 팝업이 그때 자기 조건을 확인해 뜬다 */}
      {tourOpen && surveyChecked && (
        <Tutorial
          setActiveTab={setActiveTab}
          all={tourAll}
          onClose={() => { setTourOpen(false); setTourAll(false); }}
        />
      )}
    </div>
  );
}

function App() {
  return (
    <AuthProvider>
      {/* 앱에서 카카오 App Link redirect 를 받아 로그인 완료시키는 리스너 (웹은 no-op) */}
      <KakaoDeepLinkHandler />
      <Routes>
        <Route path="/login" element={<LoginPage />} />
        <Route path="/signup" element={<SignupPage />} />
        <Route path="/oauth/kakao/callback" element={<OAuthKakaoCallback />} />
        <Route
          path="/*"
          element={
            /* 로그인한 사용자만 메인 앱 사용 가능. 비로그인 시 /login 으로 이동. */
            <ProtectedRoute>
              {/* AI 기능 전에 외부 AI 데이터 전송 동의를 받는 모달 (App Store 5.1.2) */}
              <AiConsentProvider>
                <MainShell />
              </AiConsentProvider>
            </ProtectedRoute>
          }
        />
      </Routes>
    </AuthProvider>
  );
}

export default App;
