/*5-5. Settings.jsx: App.jsx 파일에 걸림 */
import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";

import { useAuth } from "../auth/AuthContext";
import PasswordInput from "../auth/PasswordInput";
import { usePoints } from "../usePoints";
import {
  scheduleMealReminders,
  cancelMealReminders,
  NOTIF_ALL_KEY,
  NOTIF_MEAL_KEY,
} from "../notifications/mealReminders";
import {
  scheduleWeeklyReportReminder,
  cancelWeeklyReportReminder,
  NOTIF_WEEKLY_KEY,
} from "../notifications/reportReminder";
import { NOTIF_RANKING_KEY } from "../notifications/rankAlert";
import { PRIVACY_URL, openExternal } from "../openExternal";
import {
  isHealthSupported,
  isHealthSyncEnabled,
  setHealthSyncEnabled,
  connectHealth,
  isWatchSleepEnabled,
  isWatchSleepSupported,
  setWatchSleep,
  connectedMessage,
  stepsNeedReconnect,
} from "../health/healthData";
import { useAiConsent } from "../notice/AiConsent";
import { getSleepStatus, isSleepManualStart, isSleepSoundAvailable, setAutoSleep } from "../sleep/sleepSound";
import { HealthSourcesModal } from "../notice/HealthSources";
import { assetUrl } from "../api/base";

// 기본 프로필 사진 placeholder 로 사용
const DEFAULT_PROFILE_IMAGE = "/cheese/cheese_profile.jpg";

// 아이디 규칙 — 서버(app/routers/auth.py)와 반드시 동일하게 유지할 것
const USER_ID_MIN = 3;
const USER_ID_MAX = 15;
const USER_ID_REGEX = /^[가-힣a-zA-Z0-9_]+$/;
// 아이디 변경 제한 — 첫 변경 시점부터 30일간 최대 2번
const USER_ID_CHANGE_WINDOW_DAYS = 30;
const USER_ID_MAX_CHANGES = 2;

// 서버에 보내기 전 1차 검증. 통과하면 null, 실패하면 에러 메시지를 돌려준다.
// (중복·30일 제한은 서버만 알 수 있으니 거기서 최종 검증)
function validateUserId(value) {
  if (value.length < USER_ID_MIN || value.length > USER_ID_MAX) {
    return `아이디는 ${USER_ID_MIN}~${USER_ID_MAX}자로 입력해주세요.`;
  }
  if (!USER_ID_REGEX.test(value)) {
    return "아이디는 한글, 영문, 숫자, 밑줄(_)만 쓸 수 있어요.";
  }
  return null;
}

// 아이디 변경 가능 상태 계산.
// 서버가 준 윈도우 시작 시각(windowStartRaw)과 변경 횟수(count)로
// "이번 30일에 몇 번 남았는지"와, 다 썼다면 "언제 다시 가능한지"를 구한다.
function getUserIdChangeInfo(windowStartRaw, count) {
  // 윈도우가 아예 없으면 한 번도 안 바꾼 것 → 2번 다 가능
  if (!windowStartRaw) {
    return { changesLeft: USER_ID_MAX_CHANGES, unlockDate: null };
  }
  const windowEnd = new Date(windowStartRaw);
  windowEnd.setDate(windowEnd.getDate() + USER_ID_CHANGE_WINDOW_DAYS);
  // 30일이 지나 윈도우가 만료됐으면 횟수가 리셋되어 다시 2번 가능
  if (windowEnd.getTime() <= Date.now()) {
    return { changesLeft: USER_ID_MAX_CHANGES, unlockDate: null };
  }
  const changesLeft = Math.max(0, USER_ID_MAX_CHANGES - (count ?? 0));
  return {
    changesLeft,
    unlockDate: changesLeft === 0 ? windowEnd : null,
  };
}

function Settings({ onReplayTutorial }) {
  const { user, setUser, logout } = useAuth();
  const { ensureAiConsent, setAiConsent } = useAiConsent();
  const [isSavingAiConsent, setIsSavingAiConsent] = useState(false);
  const [isSourcesOpen, setIsSourcesOpen] = useState(false);

  // AI 데이터 제공 동의 토글 — 켜면 동의 모달(무엇을/누구에게)을 거치고,
  // 끄면 바로 철회한다. 철회 후에는 AI 기능을 쓸 때 다시 동의를 묻는다.
  async function handleToggleAiConsent() {
    if (isSavingAiConsent) return;
    if (!user?.ai_consented) {
      await ensureAiConsent();
      return;
    }
    const ok = window.confirm(
      "AI 데이터 제공 동의를 철회할까요?\n철회하면 식단 사진 분석과 체다 AI 대화를 쓸 수 없어요."
    );
    if (!ok) return;
    setIsSavingAiConsent(true);
    try {
      await setAiConsent(false);
    } catch (err) {
      console.error("[Settings] ai consent revoke failed:", err);
      alert("동의 철회에 실패했어요. 잠시 후 다시 시도해주세요.");
    } finally {
      setIsSavingAiConsent(false);
    }
  }
  const navigate = useNavigate();

  // 헤더 우상단 포인트 — 현재 로그인한 환자의 CP
  const headerPoint = usePoints()?.cp ?? 0;

  // ────────────────────────────────────────────────────────
  // [상태 정의]
  // 각 useState 는 화면 한 영역의 "현재 모습"을 기억하는 변수.
  // ────────────────────────────────────────────────────────

  // 1) 프로필 사진 업로드 진행 상태 + 에러 메시지.
  //    현재 사진의 단일 출처(source of truth)는 AuthContext 의 user.profile_image_path.
  const [isUploadingImage, setIsUploadingImage] = useState(false);
  const [imageError, setImageError] = useState("");

  // 2) 아이디 수정 모드에서 input 에 입력 중인 값 — 임시 버퍼.
  //    "현재 아이디"의 단일 출처(source of truth)는 AuthContext 의 user.user_id.
  const [editedUserId, setEditedUserId] = useState("");

  // 3) 아이디 수정 모드 토글. true 면 input 표시, false 면 일반 표시.
  const [isEditingUserId, setIsEditingUserId] = useState(false);

  // 4) 아이디 검증 에러 메시지 + 서버 저장 중 여부.
  const [userIdError, setUserIdError] = useState("");
  const [isSavingUserId, setIsSavingUserId] = useState(false);

  // 5) 알림 4종 — 마스터(전체) + 개별 3종.
  //    마스터가 false 면 개별 토글은 disabled 처리.
  //    식단/전체 토글은 로컬 알림 예약과 연결되므로 localStorage 에 저장해 재실행 시 유지.
  const [allNotificationsOn, setAllNotificationsOn] = useState(
    () => localStorage.getItem(NOTIF_ALL_KEY) !== "off",
  );
  const [mealReminderOn, setMealReminderOn] = useState(
    () => localStorage.getItem(NOTIF_MEAL_KEY) !== "off",
  );
  // 랭킹·주간 리포트 알림도 서버 푸시 없이 로컬 알림으로 만든다(2026-10-26).
  //   주간 리포트: 매주 일요일 20시 예약(notifications/reportReminder.js)
  //   랭킹: 포인트가 바뀐 뒤 순위가 오르면 바로 알림(notifications/rankAlert.js) — 예약할 게
  //         없으므로 토글은 저장만 하고, 알릴지 말지는 rankAlert 가 그때 저장값을 본다.
  const [weeklyReportOn, setWeeklyReportOn] = useState(
    () => localStorage.getItem(NOTIF_WEEKLY_KEY) !== "off",
  );
  const [rankingAlertOn, setRankingAlertOn] = useState(
    () => localStorage.getItem(NOTIF_RANKING_KEY) !== "off",
  );

  // 식단 기록 알림 토글(+마스터) → 실제 로컬 알림 예약/취소 동기화. 앱에서만 동작, 웹은 no-op.
  useEffect(() => {
    localStorage.setItem(NOTIF_ALL_KEY, allNotificationsOn ? "on" : "off");
    localStorage.setItem(NOTIF_MEAL_KEY, mealReminderOn ? "on" : "off");
    if (allNotificationsOn && mealReminderOn) {
      scheduleMealReminders(); // 권한 요청 후 아침/점심/저녁 매일 예약
    } else {
      cancelMealReminders();
    }
  }, [allNotificationsOn, mealReminderOn]);

  useEffect(() => {
    localStorage.setItem(NOTIF_WEEKLY_KEY, weeklyReportOn ? "on" : "off");
    if (allNotificationsOn && weeklyReportOn) {
      scheduleWeeklyReportReminder();
    } else {
      cancelWeeklyReportReminder();
    }
  }, [allNotificationsOn, weeklyReportOn]);

  useEffect(() => {
    localStorage.setItem(NOTIF_RANKING_KEY, rankingAlertOn ? "on" : "off");
  }, [rankingAlertOn]);


  // 5-1) 건강 데이터(걸음수) 연동 — 앱에서만 보이는 카드. 기본 꺼짐(선택 기능).
  //      켜는 순간 '신체 활동' 권한(폰 걸음 센서) 한 번만 묻는다. 포인트와 무관하고 채팅·주간 리포트·동기 점검의 참고 문구에만 쓰인다.
  //      2026-11-08: Health Connect 관련 행(수면 권한 설정·삼성 헬스 안내)은 뺐다 — 걸음은 폰 센서,
  //      수면은 홈 카드의 소리 측정으로 바뀌어 사용자가 만질 일이 없다.
  const [healthOn, setHealthOn] = useState(() => isHealthSyncEnabled());
  const [healthBusy, setHealthBusy] = useState(false);
  const [healthMessage, setHealthMessage] = useState("");
  // 서버가 기억하는 마지막 동기화: {latest_day, latest_steps, sleep_latest_day, sleep_latest_minutes}
  const [healthStatus, setHealthStatus] = useState(null);

  useEffect(() => {
    if (!isHealthSupported()) return undefined;
    let cancelled = false;
    // 예전 방식(Health Connect 걸음수)으로 켜 둔 사용자 — 걸음 센서 권한이 없으니 다시 켜게 한다
    stepsNeedReconnect().then((need) => {
      if (cancelled || !need) return;
      setHealthOn(false);
      setHealthMessage("걸음수를 이제 휴대폰 센서로 직접 세요. 토글을 다시 켜고 '신체 활동' 권한을 허용해 주세요.");
    });
    return () => {
      cancelled = true;
    };
  }, []);

  async function refreshHealthStatus() {
    try {
      const res = await fetch("/api/health/status", { credentials: "include" });
      if (res.ok) setHealthStatus(await res.json());
    } catch {
      // 못 불러오면 '마지막 동기화' 줄만 안 보인다
    }
  }

  useEffect(() => {
    if (!isHealthSupported() || !healthOn) return undefined;
    let cancelled = false;
    fetch("/api/health/status", { credentials: "include" })
      .then((res) => (res.ok ? res.json() : null))
      .then((data) => {
        if (!cancelled && data) setHealthStatus(data);
      })
      .catch(() => {}); // 못 불러오면 '마지막 동기화' 줄만 안 보인다
    return () => {
      cancelled = true;
    };
  }, [healthOn]);

  // 5-2) 수면 자동 기록(안드로이드) — 켜기는 홈 팝업의 [허용]으로도 되고, 여기선 켜기/끄기만.
  //      밤(밤 9시~오전 9시)에 화면이 꺼져 있을 때만 재서 사용자가 정할 시각은 없다.
  const [sleepAutoOn, setSleepAutoOn] = useState(false);
  const [sleepBusy, setSleepBusy] = useState(false);
  const [sleepMessage, setSleepMessage] = useState("");

  useEffect(() => {
    if (!isSleepSoundAvailable()) return undefined;
    let cancelled = false;
    getSleepStatus()
      .then((st) => {
        if (!cancelled && st) setSleepAutoOn(!!st.autoEnabled);
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, []);

  async function handleSleepAuto() {
    if (sleepBusy) return;
    const next = !sleepAutoOn;
    setSleepBusy(true);
    setSleepMessage("");
    try {
      const res = await setAutoSleep(next);
      if (res.status === "denied") {
        setSleepMessage(
          isSleepManualStart()
            ? "마이크 권한이 필요해요. 아이폰 설정 → Cheddar 에서 마이크를 켜 주세요."
            : "마이크 권한이 필요해요. 휴대폰 설정 → 애플리케이션 → Cheddar → 권한에서 마이크를 허용해 주세요.",
        );
        setSleepAutoOn(false);
      } else {
        setSleepAutoOn(next);
      }
    } catch (err) {
      console.error("[Settings] 수면 자동 기록 변경 실패:", err);
      setSleepMessage("변경하지 못했어요. 잠시 후 다시 시도해 주세요.");
    } finally {
      setSleepBusy(false);
    }
  }

  // 워치 수면 기록 보내기 — 휴대폰 소리 측정과 비교하는 연구용(선택). 화면에는 결과를 보여주지 않는다.
  const [watchSleepOn, setWatchSleepOn] = useState(() => isWatchSleepEnabled());
  const [watchSleepBusy, setWatchSleepBusy] = useState(false);
  const [watchSleepMessage, setWatchSleepMessage] = useState("");

  async function handleWatchSleep() {
    if (watchSleepBusy) return;
    const next = !watchSleepOn;
    setWatchSleepBusy(true);
    setWatchSleepMessage("");
    try {
      const { status, saved, stepsSaved } = await setWatchSleep(next);
      const ios = isSleepManualStart();
      if (status === "unavailable") {
        setWatchSleepMessage(
          ios
            ? "이 기기에서는 건강 앱 기록을 읽을 수 없어요."
            : "이 기기에서는 헬스 커넥트를 쓸 수 없어요. 헬스 커넥트 앱을 설치하거나 업데이트해 주세요.",
        );
      } else if (status === "denied") {
        setWatchSleepMessage(
          ios
            ? "읽기 권한이 필요해요. 아이폰 건강 앱 → 프로필 → 앱 → Cheddar 에서 수면·걸음을 허용해 주세요."
            : "읽기 권한이 필요해요. 헬스 커넥트 → 앱 권한 → Cheddar 에서 수면·걸음수를 허용해 주세요.",
        );
      } else if (status === "on") {
        setWatchSleepOn(true);
        setWatchSleepMessage(
          saved > 0 || stepsSaved > 0
            ? `연결됐어요. 최근 수면 기록 ${saved}개, 걸음수 ${stepsSaved}일치를 보냈어요.`
            : ios
              ? "연결됐어요. 아직 읽은 수면 기록이 없어요 — 애플워치를 차고 주무시면 다음 날부터 보내요. 건강 앱 → 프로필 → 앱 → Cheddar 에서 수면이 허용돼 있는지도 확인해 주세요."
              : "연결됐어요. 아직 넘어온 수면 기록이 없어요 — 삼성 헬스 설정에서 헬스 커넥트 동기화(수면)가 켜져 있는지 확인해 주세요.",
        );
      } else {
        setWatchSleepOn(false);
      }
    } catch {
      setWatchSleepMessage("변경하지 못했어요. 잠시 후 다시 시도해 주세요.");
    } finally {
      setWatchSleepBusy(false);
    }
  }

  async function handleToggleHealth() {
    if (healthBusy) return;
    if (healthOn) {
      // 끄기: 서버에 더 올리지 않는다. 이미 준 권한은 휴대폰 설정 → 애플리케이션 → Cheddar 에서 회수 가능.
      setHealthSyncEnabled(false);
      setHealthOn(false);
      setHealthMessage("");
      return;
    }
    setHealthBusy(true);
    setHealthMessage("");
    try {
      const { status, stepsGranted, gotSleep } = await connectHealth();
      if (status === "unavailable") {
        setHealthMessage(
          isSleepManualStart()
            ? "이 기기에서는 건강 앱을 쓸 수 없어요."
            : "이 기기에서는 걸음수를 셀 수 없어요. Google Play 서비스를 업데이트한 뒤 다시 시도해 주세요.",
        );
        return;
      }
      if (status === "denied") {
        setHealthMessage(
          isSleepManualStart()
            ? "걸음수 읽기가 허용되지 않았어요. 아이폰 건강 앱 → 공유 → 앱 → Cheddar 에서 걸음을 켠 뒤 다시 켜 주세요."
            : "'신체 활동' 권한이 허용되지 않았어요. 휴대폰 설정 → 애플리케이션 → Cheddar → 권한에서 '신체 활동'을 허용한 뒤 다시 켜 주세요.",
        );
        return;
      }
      setHealthOn(true);
      if (status === "connected") {
        await refreshHealthStatus();
        setHealthMessage(connectedMessage(stepsGranted, gotSleep));
      } else {
        setHealthMessage(
          "연동은 됐지만 아직 기록된 데이터가 없어요. 데이터가 생기면 체다가 대화할 때 참고할게요.",
        );
      }
    } catch (err) {
      console.error("[Settings] 건강 데이터 연동 실패:", err);
      setHealthMessage("연동에 실패했어요. 잠시 후 다시 시도해 주세요.");
    } finally {
      setHealthBusy(false);
    }
  }

  // 6) 문의하기 — 관리자 쪽지 모달 표시 여부 + 입력 버퍼 + 전송 중 여부.
  const [isInquiryOpen, setIsInquiryOpen] = useState(false);
  const [inquiryText, setInquiryText] = useState("");
  const [isSubmittingInquiry, setIsSubmittingInquiry] = useState(false);

  // 7) 회원탈퇴 — 확인 모달 + 비밀번호 확인 버퍼 + 처리 중 여부.
  const [isWithdrawOpen, setIsWithdrawOpen] = useState(false);
  const [withdrawPassword, setWithdrawPassword] = useState("");
  const [withdrawError, setWithdrawError] = useState("");
  const [isWithdrawing, setIsWithdrawing] = useState(false);

  // ── 아이디 관련 파생값 (state 가 아니라 user 로부터 매 렌더 계산) ──
  const currentUserId = user?.user_id ?? "";
  const { changesLeft: userIdChangesLeft, unlockDate: userIdUnlockDate } =
    getUserIdChangeInfo(
      user?.user_id_change_window_start,
      user?.user_id_change_count,
    );
  const isUserIdLocked = userIdChangesLeft === 0;

  // 카카오 전용 계정은 비밀번호가 없어 탈퇴 시 비밀번호 확인을 건너뛴다
  const needsPasswordToWithdraw = user?.has_password === true;

  // ────────────────────────────────────────────────────────
  // [핸들러]
  // ────────────────────────────────────────────────────────

  // 프로필 사진 업로드 — 고른 파일을 서버에 보내 저장하고, 갱신된 user 를 반영.
  async function handleProfileImageChange(e) {
    const file = e.target.files?.[0];
    if (!file || isUploadingImage) return;

    setImageError("");
    setIsUploadingImage(true);
    try {
      // multipart/form-data 로 전송 — Content-Type 헤더는 브라우저가 자동으로 채운다
      const formData = new FormData();
      formData.append("file", file);
      const res = await fetch("/api/auth/me/profile-image", {
        method: "PATCH",
        credentials: "include",
        body: formData,
      });
      if (!res.ok) {
        const data = await res.json().catch(() => ({}));
        throw new Error(data.detail || `사진 업로드에 실패했어요 (${res.status})`);
      }
      const updatedUser = await res.json();
      setUser(updatedUser); // 앱 전역 user 갱신 → 사진이 곧바로 반영됨
    } catch (err) {
      console.error("[Settings] 프로필 사진 변경 실패:", err);
      setImageError(err.message);
    } finally {
      setIsUploadingImage(false);
      e.target.value = ""; // 같은 파일을 다시 골라도 onChange 가 또 일어나도록 초기화
    }
  }

  // 아이디 "변경" 버튼 — 수정 모드 진입.
  // 현재 아이디를 input 초기값으로 복사해 사용자가 바로 편집 가능.
  function handleStartEditUserId() {
    setEditedUserId(currentUserId);
    setUserIdError("");
    setIsEditingUserId(true);
  }

  // 아이디 "취소" 버튼 — 임시 버퍼/에러 비우고 수정 모드 종료.
  function handleCancelEditUserId() {
    setEditedUserId("");
    setUserIdError("");
    setIsEditingUserId(false);
  }

  // 아이디 "저장" 버튼 — 1차 검증 후 서버에 PATCH.
  // 중복·30일 제한 같은 최종 판정은 서버가 하고, 사유는 응답 detail 로 받는다.
  async function handleSaveUserId() {
    const next = editedUserId.trim();

    const localError = validateUserId(next);
    if (localError) {
      setUserIdError(localError);
      return;
    }
    // 기존과 같으면 서버 호출/30일 소모 없이 그냥 닫기
    if (next === currentUserId) {
      handleCancelEditUserId();
      return;
    }

    setIsSavingUserId(true);
    setUserIdError("");
    try {
      const res = await fetch("/api/auth/me/user-id", {
        method: "PATCH",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ user_id: next }),
      });
      if (!res.ok) {
        // 서버가 detail 에 한국어 사유를 담아 보냄 (중복/30일 제한 등)
        const data = await res.json().catch(() => ({}));
        throw new Error(data.detail || `요청에 실패했어요 (${res.status})`);
      }
      const updatedUser = await res.json();
      setUser(updatedUser); // 앱 전역 상태 갱신 → 화면 곳곳의 아이디가 함께 바뀜
      setEditedUserId("");
      setIsEditingUserId(false);
    } catch (err) {
      console.error("[Settings] 아이디 변경 실패:", err);
      setUserIdError(err.message);
    } finally {
      setIsSavingUserId(false);
    }
  }

  // 마스터(전체 알림) 토글 — 개별 토글 상태는 그대로 유지하고
  // 표시만 비활성화처럼 보이게 함 (allNotificationsOn 으로 opacity 처리).
  function handleToggleAllNotifications() {
    setAllNotificationsOn((prev) => !prev);
  }

  // 계정/앱 설정 row 클릭 — 아직 라우팅이 없어서 mock 처리.
  function handleMockRowClick(label) {
    // eslint-disable-next-line no-console
    console.log(`[Settings] "${label}" 클릭 — 추후 라우팅 연결 필요`);
  }

  // 개별 알림 토글의 헬퍼: 마스터가 off 면 클릭 무시.
  function makeNotificationToggle(setter) {
    return () => {
      if (!allNotificationsOn) return;
      setter((prev) => !prev);
    };
  }

  // 문의하기 — 모달 열기/닫기/전송.
  // 추후 관리자 inbox API 연동 지점.
  function handleOpenInquiry() {
    setIsInquiryOpen(true);
  }
  function handleCloseInquiry() {
    setIsInquiryOpen(false);
    setInquiryText("");
  }
  async function handleSubmitInquiry() {
    const text = inquiryText.trim();
    if (!text) {
      alert("쪽지 내용을 입력해주세요");
      return;
    }
    setIsSubmittingInquiry(true);
    try {
      const res = await fetch("/api/inquiries", {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ content: text }),
      });
      if (!res.ok) {
        const data = await res.json().catch(() => ({}));
        throw new Error(data.detail || `전송에 실패했어요 (${res.status})`);
      }
      alert("쪽지를 보냈습니다. 관리자가 확인 후 답변드릴게요.");
      handleCloseInquiry();
    } catch (err) {
      console.error("[Settings] 문의 전송 실패:", err);
      alert(err.message);
    } finally {
      setIsSubmittingInquiry(false);
    }
  }

  // 회원탈퇴 — 모달 열기/닫기/실행.
  // 서버는 계정을 지우지 않고 '익명화'한다(식별정보 삭제, 기록은 익명 통계로만 남음).
  function handleOpenWithdraw() {
    setWithdrawPassword("");
    setWithdrawError("");
    setIsWithdrawOpen(true);
  }
  function handleCloseWithdraw() {
    if (isWithdrawing) return; // 처리 중에는 닫히지 않게
    setIsWithdrawOpen(false);
    setWithdrawPassword("");
    setWithdrawError("");
  }
  async function handleConfirmWithdraw() {
    // 아이디/비밀번호 계정은 비밀번호로 본인 확인 (카카오 계정은 생략)
    if (needsPasswordToWithdraw && !withdrawPassword) {
      setWithdrawError("비밀번호를 입력해주세요.");
      return;
    }

    setIsWithdrawing(true);
    setWithdrawError("");
    try {
      const res = await fetch("/api/auth/me/withdraw", {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          password: needsPasswordToWithdraw ? withdrawPassword : null,
        }),
      });
      if (!res.ok) {
        const data = await res.json().catch(() => ({}));
        throw new Error(data.detail || `탈퇴 처리에 실패했어요 (${res.status})`);
      }
      // 서버가 쿠키를 지웠으니 전역 로그인 상태만 비우고 로그인 화면으로
      setUser(null);
      navigate("/login", { replace: true });
    } catch (err) {
      console.error("[Settings] 회원탈퇴 실패:", err);
      setWithdrawError(err.message);
      setIsWithdrawing(false);
    }
  }

  // 식단·주간 리포트·랭킹 알림 = 모두 로컬 알림(위 useEffect + notifications/*.js).

  return (
    <div className="settings-page">
      {/* 홈과 동일한 헤더 — 로고 + 포인트 요약 */}
      <header className="home-header">
        <h1 className="home-logo">Cheddar</h1>
        <div className="point-summary">
          <span className="point-badge">P</span>
          <strong>{headerPoint.toLocaleString()}</strong>
        </div>
      </header>

      {/* 페이지 제목 영역 */}
      <section className="settings-page-title">
        <h2>설정</h2>
        <p>개인 프로필과 알림을 설정하세요</p>
      </section>

      {/* ───────── 1. 프로필 카드 ───────── */}
      <section className="settings-card settings-profile-card">
        <h3 className="settings-card-title">프로필</h3>

        <div className="profile-image-area">
          {/* label 로 input 을 감싸 클릭 시 파일 선택 다이얼로그가 뜨게 함 */}
          <label className="profile-image-upload" aria-label="프로필 사진 변경">
            <img
              src={assetUrl(user?.profile_image_path) || DEFAULT_PROFILE_IMAGE}
              alt="프로필"
              className="profile-image"
            />
            <input
              type="file"
              accept="image/*"
              onChange={handleProfileImageChange}
              disabled={isUploadingImage}
              hidden
            />
          </label>
          <div className="profile-info">
            <p className="profile-info-name">{currentUserId}</p>
            <p className="profile-info-hint">
              {isUploadingImage
                ? "사진 업로드 중..."
                : "프로필 사진은 랭킹 화면에 표시됩니다"}
            </p>
            {imageError && (
              <p style={{ margin: "4px 0 0", color: "#c0392b", fontSize: 13 }}>
                {imageError}
              </p>
            )}
          </div>
        </div>

        {/* 아이디 영역 — 수정 모드에 따라 표시가 갈림 */}
        {isEditingUserId ? (
          <div className="profile-id-edit">
            <input
              type="text"
              value={editedUserId}
              onChange={(e) => {
                setEditedUserId(e.target.value);
                if (userIdError) setUserIdError("");
              }}
              placeholder={`새 아이디 (${USER_ID_MIN}~${USER_ID_MAX}자)`}
              maxLength={USER_ID_MAX}
              disabled={isSavingUserId}
              autoFocus
            />
            {/* 글자수 제한을 항상 빨강 주의글로 안내.
                실제 검증 에러가 생기면 그 메시지로 바뀐다(둘 다 빨강). */}
            <p style={{ margin: "6px 2px 0", color: "#c0392b", fontSize: 13 }}>
              {userIdError || `아이디는 ${USER_ID_MIN}~${USER_ID_MAX}자로 입력해주세요`}
            </p>
            <div className="profile-id-edit-buttons">
              <button
                type="button"
                onClick={handleCancelEditUserId}
                disabled={isSavingUserId}
              >
                취소
              </button>
              <button
                type="button"
                className="is-primary"
                onClick={handleSaveUserId}
                disabled={isSavingUserId}
              >
                {isSavingUserId ? "저장 중…" : "저장"}
              </button>
            </div>
          </div>
        ) : (
          <div className="profile-id-row">
            <span className="profile-id-row-label">아이디</span>
            <span className="profile-id-row-value">{currentUserId}</span>
            <button
              type="button"
              className="profile-id-row-button"
              onClick={handleStartEditUserId}
              disabled={isUserIdLocked}
            >
              변경
            </button>
          </div>
        )}

        <p className="settings-helper-text">
          {isUserIdLocked
            ? `${userIdUnlockDate.toLocaleDateString("ko-KR")}부터 다시 변경할 수 있어요`
            : `아이디는 ${USER_ID_CHANGE_WINDOW_DAYS}일에 ${USER_ID_MAX_CHANGES}번까지 변경할 수 있어요 (${userIdChangesLeft}번 남음)`}
        </p>
      </section>

      {/* ───────── 2. 알림 설정 카드 ───────── */}
      <section className="settings-card settings-alarm-card">
        <h3 className="settings-card-title">알림</h3>

        {/* 마스터 토글 — 다른 row 의 활성/비활성을 결정 */}
        <div className="notification-row is-master">
          <div className="notification-row-info">
            <p className="notification-row-title">모든 알림</p>
            <p className="notification-row-desc">
              꺼두면 아래 개별 알림도 함께 비활성화돼요
            </p>
          </div>
          <ToggleSwitch
            isOn={allNotificationsOn}
            onClick={handleToggleAllNotifications}
            label="모든 알림"
          />
        </div>

        {/* 개별 알림 3종 — 마스터의 하위 항목임을 좌측 라인 + 들여쓰기로 시각화 */}
        <div
          className={`notification-children ${
            !allNotificationsOn ? "notification-children-off" : ""
          }`}
        >
        {/* 식단 기록 알림 */}
        <div
          className={`notification-row ${
            !allNotificationsOn ? "notification-row-disabled" : ""
          }`}
        >
          <div className="notification-row-info">
            <p className="notification-row-title">식단 기록 알림</p>
            <p className="notification-row-desc">
              아침 8시, 점심 12시, 저녁 7시에 기록 알림을 드려요
            </p>
          </div>
          <ToggleSwitch
            isOn={mealReminderOn && allNotificationsOn}
            onClick={makeNotificationToggle(setMealReminderOn)}
            disabled={!allNotificationsOn}
            label="식단 기록 알림"
          />
        </div>

        {/* 랭킹 알림 — 포인트를 받아 순위가 오르면 바로 알림 */}
        <div
          className={`notification-row ${
            !allNotificationsOn ? "notification-row-disabled" : ""
          }`}
        >
          <div className="notification-row-info">
            <p className="notification-row-title">랭킹 알림</p>
            <p className="notification-row-desc">랭킹이 올라가면 알려드릴게요</p>
          </div>
          <ToggleSwitch
            isOn={rankingAlertOn && allNotificationsOn}
            onClick={makeNotificationToggle(setRankingAlertOn)}
            disabled={!allNotificationsOn}
            label="랭킹 알림"
          />
        </div>

        {/* 주간 리포트 알림 — 매주 일요일 저녁 8시 */}
        <div
          className={`notification-row ${
            !allNotificationsOn ? "notification-row-disabled" : ""
          }`}
        >
          <div className="notification-row-info">
            <p className="notification-row-title">주간 리포트 알림</p>
            <p className="notification-row-desc">
              매주 일요일 저녁 8시에 이번 주 리포트를 알려드려요
            </p>
          </div>
          <ToggleSwitch
            isOn={weeklyReportOn && allNotificationsOn}
            onClick={makeNotificationToggle(setWeeklyReportOn)}
            disabled={!allNotificationsOn}
            label="주간 리포트 알림"
          />
        </div>
        </div>
      </section>

      {/* ───────── 건강 데이터 연동 카드 — 안드로이드 앱. 아이폰은 아래 따로 그린다(수면 시작 방식·문구가 달라서) ─────────
          걸음수는 폰 센서(안드로이드)/HealthKit(iOS), 수면은 홈 카드 소리 측정 — 참고 문구로만(포인트 X).
          웹에서는 읽을 방법이 없으므로 카드 자체를 그리지 않는다. */}
      {isHealthSupported() && !isSleepManualStart() && (
        <section className="settings-card">
          <h3 className="settings-card-title">건강 데이터</h3>
          <div className="notification-row">
            <div className="notification-row-info">
              <p className="notification-row-title">걸음수 연동</p>
              <p className="notification-row-desc">
                휴대폰 센서로 센 걸음수를 체다가 대화·주간 리포트에서 참고해요. 포인트와는 관계없어요
              </p>
              {healthOn && healthStatus?.latest_day && (
                <p className="notification-row-desc">
                  걸음수 마지막 동기화: {healthStatus.latest_day}
                  {healthStatus.latest_steps != null
                    ? ` · ${Number(healthStatus.latest_steps).toLocaleString()}걸음`
                    : ""}
                </p>
              )}
              {healthMessage && (
                <p className="notification-row-desc" style={{ color: "#7A756B", marginTop: 6 }}>
                  {healthMessage}
                </p>
              )}
            </div>
            <ToggleSwitch
              isOn={healthOn}
              onClick={handleToggleHealth}
              disabled={healthBusy}
              label="걸음수 연동"
            />
          </div>
          {isSleepSoundAvailable() && (
            <div className="notification-row">
              <div className="notification-row-info">
                <p className="notification-row-title">수면 자동 기록</p>
                <p className="notification-row-desc">
                  밤부터 오전 11시까지 휴대폰 화면이 꺼져 있을 때 소리와 움직임·밝기로 잠을 재요.
                  소리는 저장하지 않고 휴대폰 안에서만 분석해요
                </p>
                {healthStatus?.sleep_latest_day && (
                  <p className="notification-row-desc">
                    수면 마지막 기록: {healthStatus.sleep_latest_day}
                    {healthStatus.sleep_latest_minutes != null
                      ? ` · ${formatSleep(healthStatus.sleep_latest_minutes)}`
                      : ""}
                  </p>
                )}
                {sleepMessage && (
                  <p className="notification-row-desc" style={{ color: "#7A756B", marginTop: 6 }}>
                    {sleepMessage}
                  </p>
                )}
              </div>
              <ToggleSwitch
                isOn={sleepAutoOn}
                onClick={handleSleepAuto}
                disabled={sleepBusy}
                label="수면 자동 기록"
              />
            </div>
          )}
          <div className="notification-row">
            <div className="notification-row-info">
              <p className="notification-row-title">워치 수면·걸음수 기록 보내기</p>
              <p className="notification-row-desc">
                워치로 잰 수면 기록(잠든·일어난 시각, 수면 단계)과 하루 걸음수를 헬스 커넥트에서 읽어 보내요.
                휴대폰 측정이 정확한지 확인하고 개선하는 데에만 쓰고, 앱 화면이나 대화에는 쓰지 않아요
              </p>
              {watchSleepMessage && (
                <p className="notification-row-desc" style={{ color: "#7A756B", marginTop: 6 }}>
                  {watchSleepMessage}
                </p>
              )}
            </div>
            <ToggleSwitch
              isOn={watchSleepOn}
              onClick={handleWatchSleep}
              disabled={watchSleepBusy}
              label="워치 수면·걸음수 기록 보내기"
            />
          </div>
          <div className="notification-row">
            <div className="notification-row-info">
              <p className="notification-row-title">데이터가 안 보일 때</p>
              <p className="notification-row-desc">
                걸음수는 연결한 때부터 휴대폰을 들고 다닌 걸음만 세요(워치 걸음은 빠져요).
                휴대폰 설정 → 애플리케이션 → Cheddar → 권한에서 '신체 활동'이 허용돼 있는지 확인해 주세요
              </p>
            </div>
          </div>
        </section>
      )}

      {/* ───────── (아이폰) 건강 데이터 카드 — 걸음수(HealthKit, 아이폰이 센 걸음) · 수면(마이크, 밤마다 시작) · 애플워치(비교용) ───────── */}
      {isSleepManualStart() && (
        <section className="settings-card">
          <h3 className="settings-card-title">건강 데이터</h3>
          <div className="notification-row">
            <div className="notification-row-info">
              <p className="notification-row-title">걸음수 연동</p>
              <p className="notification-row-desc">
                아이폰이 센 걸음수를 건강 앱에서 읽어 체다가 대화·주간 리포트에서 참고해요. 포인트와는 관계없어요
              </p>
              {healthOn && healthStatus?.latest_day && (
                <p className="notification-row-desc">
                  걸음수 마지막 동기화: {healthStatus.latest_day}
                  {healthStatus.latest_steps != null
                    ? ` · ${Number(healthStatus.latest_steps).toLocaleString()}걸음`
                    : ""}
                </p>
              )}
              {healthMessage && (
                <p className="notification-row-desc" style={{ color: "#7A756B", marginTop: 6 }}>
                  {healthMessage}
                </p>
              )}
            </div>
            <ToggleSwitch isOn={healthOn} onClick={handleToggleHealth} disabled={healthBusy} label="걸음수 연동" />
          </div>
          <div className="notification-row">
            <div className="notification-row-info">
              <p className="notification-row-title">수면 기록</p>
              <p className="notification-row-desc">
                밤 9시에 알림을 보내요. 알림이나 홈의 [오늘 밤 측정 시작]을 누르고 휴대폰을 잠그면 소리로 잠을 재고,
                아침에 잠금을 풀면 끝나요. 소리는 저장하지 않고 휴대폰 안에서만 분석해요
              </p>
              {sleepMessage && (
                <p className="notification-row-desc" style={{ color: "#7A756B", marginTop: 6 }}>
                  {sleepMessage}
                </p>
              )}
            </div>
            <ToggleSwitch isOn={sleepAutoOn} onClick={handleSleepAuto} disabled={sleepBusy} label="수면 기록" />
          </div>
          {isWatchSleepSupported() && (
            <div className="notification-row">
              <div className="notification-row-info">
                <p className="notification-row-title">애플워치 수면·걸음수 기록 보내기</p>
                <p className="notification-row-desc">
                  애플워치로 잰 수면 기록(잠든·일어난 시각, 수면 단계)과 하루 걸음수를 건강 앱에서 읽어 보내요.
                  휴대폰 측정이 정확한지 확인하고 개선하는 데에만 쓰고, 앱 화면이나 대화에는 쓰지 않아요
                </p>
                {watchSleepMessage && (
                  <p className="notification-row-desc" style={{ color: "#7A756B", marginTop: 6 }}>
                    {watchSleepMessage}
                  </p>
                )}
              </div>
              <ToggleSwitch
                isOn={watchSleepOn}
                onClick={handleWatchSleep}
                disabled={watchSleepBusy}
                label="애플워치 수면·걸음수 기록 보내기"
              />
            </div>
          )}
        </section>
      )}

      {/* ───────── AI·건강 정보 카드 (App Store 5.1.2 동의 철회 · 1.4.1 출처) ───────── */}
      <section className="settings-card">
        <h3 className="settings-card-title">AI·건강 정보</h3>
        <div className="notification-row">
          <div className="notification-row-info">
            <p className="notification-row-title">AI 데이터 제공 동의</p>
            <p className="notification-row-desc">
              식단 사진·대화 내용을 AI 분석을 위해 OpenAI(미국)로 보내요
            </p>
          </div>
          <ToggleSwitch
            isOn={!!user?.ai_consented}
            onClick={handleToggleAiConsent}
            disabled={isSavingAiConsent}
            label="AI 데이터 제공 동의"
          />
        </div>
        <button
          type="button"
          className="settings-list-row"
          onClick={() => setIsSourcesOpen(true)}
        >
          건강 정보 참고 자료
          <span className="settings-list-row-arrow">›</span>
        </button>
      </section>
      {isSourcesOpen && (
        <HealthSourcesModal onClose={() => setIsSourcesOpen(false)} />
      )}

      {/* ───────── 3. 계정/앱 설정 카드 ───────── */}
      <section className="settings-card settings-account-card">
        <h3 className="settings-card-title">기타</h3>


        {/* 튜토리얼(기능 안내) 다시 보기 — src/tutorial/ */}
        {onReplayTutorial && (
          <button
            type="button"
            className="settings-list-row"
            onClick={onReplayTutorial}
          >
            앱 사용법 다시 보기
            <span className="settings-list-row-arrow">›</span>
          </button>
        )}
        <button
          type="button"
          className="settings-list-row"
          onClick={handleOpenInquiry}
        >
          문의하기
          <span className="settings-list-row-arrow">›</span>
        </button>
        {/* 개인정보처리방침 — App Store 심사 요건(5.1.1): 방침 URL 은 스토어
            메타데이터뿐 아니라 앱 안에서도 쉽게 닿을 수 있어야 한다. 지우지 말 것. */}
        <button
          type="button"
          className="settings-list-row"
          onClick={() => openExternal(PRIVACY_URL)}
        >
          개인정보처리방침
          <span className="settings-list-row-arrow">›</span>
        </button>
        <button
          type="button"
          className="settings-list-row settings-list-danger"
          onClick={async () => {
            const ok = window.confirm("로그아웃 하시겠어요?");
            if (!ok) return;
            await logout();
            navigate("/login", { replace: true });
          }}
        >
          로그아웃
          <span className="settings-list-row-arrow">›</span>
        </button>
        <button
          type="button"
          className="settings-list-row settings-list-danger"
          onClick={handleOpenWithdraw}
        >
          회원탈퇴
          <span className="settings-list-row-arrow">›</span>
        </button>
      </section>

      {/* ───────── 문의하기 모달 ───────── */}
      {isInquiryOpen && (
        <div
          className="inquiry-modal-backdrop"
          onClick={handleCloseInquiry}
          role="presentation"
        >
          <div
            className="inquiry-modal"
            onClick={(e) => e.stopPropagation()}
            role="dialog"
            aria-label="관리자에게 쪽지"
          >
            <h3 className="inquiry-modal-title">문의 남기기</h3>
            <p className="inquiry-modal-desc">
              궁금한 점이나 불편 사항을 적어주세요.
            </p>
            <textarea
              className="inquiry-modal-textarea"
              value={inquiryText}
              onChange={(e) => setInquiryText(e.target.value)}
              placeholder="내용을 입력해주세요"
              rows={5}
              autoFocus
            />
            <div className="inquiry-modal-buttons">
              <button
                type="button"
                onClick={handleCloseInquiry}
                disabled={isSubmittingInquiry}
              >
                취소
              </button>
              <button
                type="button"
                className="is-primary"
                onClick={handleSubmitInquiry}
                disabled={isSubmittingInquiry}
              >
                {isSubmittingInquiry ? "보내는 중…" : "보내기"}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* ───────── 회원탈퇴 모달 ───────── */}
      {isWithdrawOpen && (
        <div
          className="inquiry-modal-backdrop"
          onClick={handleCloseWithdraw}
          role="presentation"
        >
          <div
            className="inquiry-modal"
            onClick={(e) => e.stopPropagation()}
            role="dialog"
            aria-label="회원탈퇴"
          >
            <h3 className="inquiry-modal-title">정말 탈퇴하시겠어요?</h3>
            <p className="inquiry-modal-desc">
              탈퇴하면 아이디·이메일·닉네임·프로필 사진과 식단 사진이 즉시
              삭제되고, 다시 로그인할 수 없어요. 쌓아온 포인트와 레벨도 사라져요.
            </p>
            <p className="withdraw-modal-note">
              식단·설문 기록은 누구의 것인지 알 수 없게 만든 뒤 연구 통계용으로만
              남습니다.
            </p>

            {needsPasswordToWithdraw && (
              <PasswordInput
                className="withdraw-modal-input"
                value={withdrawPassword}
                onChange={(e) => {
                  setWithdrawPassword(e.target.value);
                  setWithdrawError("");
                }}
                placeholder="본인 확인을 위해 비밀번호를 입력해주세요"
                autoComplete="current-password"
                autoFocus
              />
            )}
            {withdrawError && (
              <p className="withdraw-modal-error">{withdrawError}</p>
            )}

            <div className="inquiry-modal-buttons">
              <button
                type="button"
                onClick={handleCloseWithdraw}
                disabled={isWithdrawing}
              >
                취소
              </button>
              <button
                type="button"
                className="is-danger"
                onClick={handleConfirmWithdraw}
                disabled={isWithdrawing}
              >
                {isWithdrawing ? "처리 중…" : "탈퇴하기"}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

// 수면 분 → '6시간 30분'. 서버(sleep_context.fmt_minutes)와 같은 표기.
function formatSleep(minutes) {
  const h = Math.floor(minutes / 60);
  const m = minutes % 60;
  if (h && m) return `${h}시간 ${m}분`;
  if (h) return `${h}시간`;
  return `${m}분`;
}

// ────────────────────────────────────────────────────────
// 작은 토글 스위치 컴포넌트 — 4곳에서 재사용되어 함수로 분리.
// 외부 라이브러리 없이 button + 두 div 만으로 구현.
// ────────────────────────────────────────────────────────
function ToggleSwitch({ isOn, onClick, disabled = false, label }) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={isOn}
      aria-label={label}
      className={`toggle-switch ${isOn ? "toggle-switch-on" : ""}`}
      onClick={onClick}
      disabled={disabled}
    >
      <span className="toggle-thumb" />
    </button>
  );
}

export default Settings;
