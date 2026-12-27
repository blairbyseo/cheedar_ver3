/*5-4. Diet.jsx: App.jsx 파일에 걸림 */
import { useEffect, useRef, useState } from "react";
import { usePoints, refreshPoints } from "../usePoints";
import Exercise from "./Exercise";
import RecordDateNav from "./RecordDateNav";
import { dayWord, isLateRecord, isViewOnlyDate, todayStr } from "../utils/recordDate";
import {
  BLOCK_NOT_OWN_PHOTO_ON_PICK,
  PHOTO_REJECT_MESSAGE,
  PHOTO_WARN_MESSAGE,
  cameraButtonOpensCamera,
  formatClock,
  photoRejectReason,
  photoTakenAtFromDataUrl,
  suggestPlacement,
} from "../utils/photoTime";
import { useAiConsent } from "../notice/AiConsent";
import { HealthSourcesLink } from "../notice/HealthSources";
import { assetUrl } from "../api/base";
import { cleanDietText, DIET_TEXT_HINT } from "./dietText";

const MEAL_TYPES = [
  { id: "breakfast", label: "아침" },
  { id: "lunch",     label: "점심" },
  { id: "dinner",    label: "저녁" },
  { id: "snack",     label: "간식" },
];

// 항목 편집에서 쓰는 단위 후보 (Cheddar_Team_26 단위 규칙 이식).
const UNIT_OPTIONS = ["개", "조각", "공기", "그릇", "컵", "ml", "g", "스푼", "장", "마리", "줄"];

// 수량 [−][+] 한 번에 움직이는 양. g 10, ml 50(음료 한 모금~반 컵), 나머지 0.5.
const qtyStep = (unit) => (unit === "g" ? 10 : unit === "ml" ? 50 : 0.5);
// 1컵 = 200ml(한국 계량컵). 컵↔ml 을 바꿀 때 양이 그대로 유지되게 환산한다.
const CUP_ML = 200;

// 로컬 item 에 붙일 고유 id 생성기 (React key 용). 브라우저 전용이라 Date.now 사용 가능.
let _itemSeq = 0;
function nextItemId() {
  _itemSeq += 1;
  return `it-${Date.now()}-${_itemSeq}`;
}

// 현재 시간으로 어떤 끼니인지 추정. 사용자는 카드 클릭으로 언제든 바꿀 수 있음.
// 05~11=아침, 1114시=점심, 17~21시=저녁, 그 외=간식
function getInitialMealType() {
  const hour = new Date().getHours();
  if (hour >= 5  && hour < 11) return "breakfast";
  if (hour >= 11 && hour < 14) return "lunch";
  if (hour >= 17 && hour < 21) return "dinner";
  return "snack";
}

// 첫 렌더용 placeholder — useEffect 안에서 GET /api/meals/status?on= 로 즉시 갱신됨
const INITIAL_TODAY_STATUS = MEAL_TYPES.map((t) => ({ ...t, state: "missing" }));

// 끼니별 시간대 시작 시각 — 현재 시각이 이보다 이르면 아직 '예정'
const MEAL_SLOT_START = { breakfast: 0, lunch: 11, dinner: 17 };

const num = (v) => (Number.isFinite(Number(v)) ? Number(v) : 0);
const round1 = (v) => Math.round(num(v) * 10) / 10;

// API item({name,calories,carbs,protein,fat,quantity,unit,is_ingredient}) → 로컬 편집 item
function toLocalItem(x) {
  return {
    id: nextItemId(),
    name: x.name ?? "",
    calories: num(x.calories),
    carbs: num(x.carbs),
    protein: num(x.protein),
    fat: num(x.fat),
    quantity: x.quantity != null ? num(x.quantity) : 1,
    unit: x.unit || "개",
    isIngredient: x.is_ingredient ?? null,
    needsReestimation: false,
  };
}

// 로컬 편집 item → 백엔드 MealItem 형태
function toApiItem(it) {
  return {
    name: it.name.trim(),
    calories: round1(it.calories),
    carbs: round1(it.carbs),
    protein: round1(it.protein),
    fat: round1(it.fat),
    quantity: it.quantity,
    unit: it.unit,
    is_ingredient: it.isIngredient ?? null,
  };
}

// 저장된 식단의 items(JSON 문자열) → 배열. 비었거나 깨졌으면 빈 배열.
function parseSavedItems(raw) {
  if (!raw) return [];
  try {
    const arr = JSON.parse(raw);
    return Array.isArray(arr) ? arr : [];
  } catch {
    return [];
  }
}

// 항목들의 영양소 합계
function sumItems(items) {
  return items.reduce(
    (acc, it) => ({
      calories: acc.calories + num(it.calories),
      carbs: acc.carbs + num(it.carbs),
      protein: acc.protein + num(it.protein),
      fat: acc.fat + num(it.fat),
    }),
    { calories: 0, carbs: 0, protein: 0, fat: 0 }
  );
}

function Diet() {
  // 헤더 우상단 포인트 — 현재 로그인한 환자의 CP
  const point = usePoints()?.cp ?? 0;
  const { ensureAiConsent } = useAiConsent();

  const [selectedMealType, setSelectedMealType] = useState(getInitialMealType);
  const [uploadedImagePreview, setUploadedImagePreview] = useState(null);
  const [imageFile, setImageFile] = useState(null);          // 백엔드 업로드용 원본 파일
  const [mealDescription, setMealDescription] = useState(""); // 분석 힌트용 설명(선택)
  // 사진 촬영 시각("YYYY-MM-DDTHH:mm:ss", 없으면 null) — 식사 시각으로 함께 저장한다.
  const [photoTakenAt, setPhotoTakenAt] = useState(null);
  // 사진을 어디서 골랐는지("camera" | "gallery") — 분석 요청에 함께 보낸다.
  const [photoSource, setPhotoSource] = useState("gallery");
  // 직접 찍은 사진이 아니어서 거절했을 때의 안내 — 사진 고르는 버튼 바로 아래에 보여 준다.
  const [photoError, setPhotoError] = useState("");
  // 촬영 시각이 지금 고른 날짜·끼니와 어긋날 때의 이동 제안({date, mealType}). 없으면 null.
  const [placementHint, setPlacementHint] = useState(null);
  const [manualEntry, setManualEntry] = useState({
    menu: "",
    calories: "",
    protein: "",
    carbs: "",
    fat: "",
  });
  const [analysis, setAnalysis] = useState(null);            // 분석 메타(id/notes/confidence/image_path/suggested_description)
  const [items, setItems] = useState([]);                    // 편집 가능한 음식 항목 배열
  const [deltaText, setDeltaText] = useState("");            // 자연어 수정사항
  // 이모지·특수 문자를 지웠을 때 그 칸 아래에 잠깐 띄우는 안내(칸 이름: desc | menu | delta | item-<id>)
  const [textHintField, setTextHintField] = useState(null);
  const textHintTimer = useRef(null);
  useEffect(() => () => clearTimeout(textHintTimer.current), []);
  /** 받지 않는 글자를 빼고, 뺐으면 그 칸 아래에 안내를 2.5초 띄운다. */
  function cleanInput(field, raw) {
    const { value, removed } = cleanDietText(raw);
    if (removed) {
      setTextHintField(field);
      clearTimeout(textHintTimer.current);
      textHintTimer.current = setTimeout(() => setTextHintField(null), 2500);
    }
    return value;
  }
  const textHint = (field) =>
    textHintField === field ? <p className="diet-text-hint">{DIET_TEXT_HINT}</p> : null;
  const [deltaNote, setDeltaNote] = useState("");            // 수정 반영 결과 메모
  const [isApplyingDelta, setIsApplyingDelta] = useState(false);
  const [isAnalyzing, setIsAnalyzing] = useState(false);
  const [analyzeError, setAnalyzeError] = useState("");
  const [isSaving, setIsSaving] = useState(false);
  const [showPointReward, setShowPointReward] = useState(false);
  const [earnedPoints, setEarnedPoints] = useState(0);       // 방금 저장으로 적립된 포인트
  const [savedMessage, setSavedMessage] = useState("");
  const [todayStatus, setTodayStatus] = useState(INITIAL_TODAY_STATUS);
  // 이미 기록된 끼니에서 "추가하기"를 눌러 업로드 UI를 다시 연 상태인지
  const [isAdding, setIsAdding] = useState(false);
  // 선택한 날짜에 저장된 식단 목록, 지금 수정 중인 식단(없으면 null)
  const [savedMeals, setSavedMeals] = useState([]);
  const [editingMeal, setEditingMeal] = useState(null);
  // 저장·삭제 후 그날 현황/목록을 다시 불러오기 위한 카운터
  const [dayVersion, setDayVersion] = useState(0);
  // 사진 주소는 1시간쯤 뒤 만료된다. 화면을 오래 켜 둬서 사진이 안 뜨면 새 주소를 받아온다.
  // (다른 이유로 계속 실패할 때 요청이 되풀이되지 않게 1분에 한 번만)
  const photoRefreshedAt = useRef(0);
  function handlePhotoError() {
    if (Date.now() - photoRefreshedAt.current < 60_000) return;
    photoRefreshedAt.current = Date.now();
    setDayVersion((v) => v + 1);
  }
  // 기록 모드 — "diet"(식단) / "exercise"(운동). 한 화면에서 토글로 전환.
  const [mode, setMode] = useState("diet");
  // 기록할 날짜("YYYY-MM-DD"). 식단/운동 공용 — 토글을 오가도 유지된다.
  const [recordDate, setRecordDate] = useState(todayStr);
  const isToday = recordDate === todayStr();
  // 7일이 지난 날 — 지난 식단을 보기만 한다(추가·수정·삭제 없음). 서버도 추가는 7일까지만 받는다.
  const viewOnly = isViewOnlyDate(recordDate);

  // 현재 선택된 끼니의 상태 라벨 — 기록했으면 '완료', 오늘인데 아직 그 시간대 전이면 '예정',
  // 그 외 기록이 없으면 '미기록'. (todayStatus 는 선택한 날짜의 현황)
  const nowHour = new Date().getHours();
  const mealStateLabel = (id) => {
    const state = todayStatus.find((s) => s.id === id)?.state;
    if (state === "done") return "완료";
    if (isToday && nowHour < MEAL_SLOT_START[id]) return "예정";
    return "미기록";
  };

  const currentMealStatus = todayStatus.find((s) => s.id === selectedMealType);
  const hasRecord = currentMealStatus?.state === "done";
  const selectedMealLabel = currentMealStatus?.label ?? "";
  const shouldShowUploadUI = !viewOnly && (!hasRecord || isAdding || editingMeal != null);
  // 수정 중에도 목록이 새로 받은 사진 주소를 쓴다.
  const editingPhoto =
    editingMeal && (savedMeals.find((m) => m.id === editingMeal.id) ?? editingMeal).image_path;
  const mealsOfType = savedMeals.filter((m) => m.meal_type === selectedMealType);

  const resultRef = useRef(null);
  // 제안을 받아들여 날짜·끼니를 옮길 때, 올려 둔 사진과 분석 결과를 지우지 않기 위한 표시.
  const keepDraftRef = useRef(false);

  const totals = sumItems(items);
  const hasItems = items.length > 0;

  // 항목이 막 도착했을 때 결과 카드까지 자동 스크롤.
  useEffect(() => {
    if (hasItems) {
      resultRef.current?.scrollIntoView({ behavior: "smooth", block: "center" });
    }
    // hasItems 가 false→true 로 바뀌는 순간만 발화하도록 length 를 dep 으로.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [items.length > 0]);

  // 날짜를 바꾸면 이전 날짜의 현황/목록을 먼저 비운다.
  useEffect(() => {
    setTodayStatus(INITIAL_TODAY_STATUS);
    setSavedMeals([]);
  }, [recordDate]);

  // 진입 시·날짜를 바꿀 때·저장/삭제 후 그날 식단 현황과 목록 불러오기.
  useEffect(() => {
    let cancelled = false;

    async function loadMeals() {
      try {
        const res = await fetch(`/api/meals?on=${recordDate}`, { credentials: "include" });
        if (!res.ok) throw new Error(`meals ${res.status}`);
        const data = await res.json();
        if (!cancelled) setSavedMeals(data);
      } catch (err) {
        console.error("[Diet] meals load failed:", err);
      }
    }

    async function loadStatus() {
      try {
        const res = await fetch(`/api/meals/status?on=${recordDate}`, {
          credentials: "include",
        });
        if (!res.ok) throw new Error(`status ${res.status}`);
        const data = await res.json();
        if (cancelled) return;
        setTodayStatus(
          INITIAL_TODAY_STATUS.map((s) => {
            const item = data.items.find((i) => i.meal_type === s.id);
            return item ? { ...s, state: item.state } : s;
          })
        );
      } catch (err) {
        console.error("[Diet] status load failed:", err);
      }
    }
    loadStatus();
    loadMeals();
    return () => { cancelled = true; };
  }, [recordDate, dayVersion]);

  // 끼니 탭이나 날짜를 바꾸면 작성 중이던 내용 초기화.
  useEffect(() => {
    // 촬영 시각 제안으로 옮겨 온 경우엔 사진·분석 결과를 그대로 들고 온다.
    // 옮겨 간 끼니에 이미 기록이 있어도 업로드 화면이 보이도록 '추가' 상태로 둔다.
    if (keepDraftRef.current) {
      keepDraftRef.current = false;
      setIsAdding(true);
      setEditingMeal(null);
      return;
    }
    resetDraft();
    setIsAdding(false);
    setEditingMeal(null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedMealType, recordDate]);

  function resetDraft() {
    setPhotoTakenAt(null);
    setPlacementHint(null);
    setUploadedImagePreview(null);
    setImageFile(null);
    setMealDescription("");
    setAnalysis(null);
    setItems([]);
    setDeltaText("");
    setDeltaNote("");
    setAnalyzeError("");
    setPhotoError("");
    setManualEntry({ menu: "", calories: "", protein: "", carbs: "", fat: "" });
    setShowPointReward(false);
    setSavedMessage("");
  }

  // --- 저장된 식단 수정/삭제 ------------------------------------------------

  // 저장된 식단을 편집 화면으로 불러온다. 항목이 있으면 항목 편집, 없으면 직접 입력 칸에 채운다.
  function startEdit(meal) {
    resetDraft();
    setIsAdding(false);
    setEditingMeal(meal);
    setAnalysis({
      image_path: meal.image_path,
      suggested_description: meal.ai_summary,
      notes: meal.ai_notes,
      confidence: meal.ai_confidence,
    });
    const saved = parseSavedItems(meal.items);
    if (saved.length > 0) {
      setItems(saved.map(toLocalItem));
    } else {
      const v = (x) => (x == null ? "" : String(x));
      setManualEntry({
        menu: meal.menu || "",
        calories: v(meal.calories),
        protein: v(meal.protein_g),
        carbs: v(meal.carbs_g),
        fat: v(meal.fat_g),
      });
    }
  }

  function cancelEdit() {
    resetDraft();
    setEditingMeal(null);
  }

  async function handleDeleteMeal(meal) {
    if (!window.confirm(`이 ${selectedMealLabel} 기록을 삭제할까요?`)) return;
    try {
      const res = await fetch(`/api/meals/${meal.id}`, {
        method: "DELETE",
        credentials: "include",
      });
      if (!res.ok && res.status !== 404) throw new Error(`delete ${res.status}`);
      setSavedMeals((prev) => prev.filter((m) => m.id !== meal.id));
      setDayVersion((v) => v + 1);
    } catch (err) {
      console.error("[Diet] delete failed:", err);
      alert("삭제에 실패했어요. 다시 시도해주세요.");
    }
  }

  // fromCamera: '카메라로 촬영/재촬영' 버튼으로 방금 찍은 사진인지.
  function handleImageUpload(e, fromCamera = false) {
    const input = e.target;
    const file = input.files?.[0];
    if (!file) return;
    // PC 브라우저에서는 '카메라로 촬영'도 파일 선택 창이라 갤러리 사진처럼 검사한다.
    const trustedCamera = fromCamera && cameraButtonOpensCamera();
    const reader = new FileReader();
    reader.onload = () => {
      // 직접 찍은 사진인지 — 지금은 막지 않고(BLOCK_NOT_OWN_PHOTO_ON_PICK) 경고 문구만 보여 준다
      // (2026-12-06 사용자 결정). 서버는 판정 결과를 기록한다.
      // 막는 설정일 때는 스크린샷·받은 사진이면 지금 화면을 그대로 두고 안내만 한다.
      const notOwn = photoRejectReason(file.name, reader.result, { trustedCamera });
      input.value = ""; // 같은 파일을 다시 골라도 반응하도록
      if (notOwn && BLOCK_NOT_OWN_PHOTO_ON_PICK) {
        setPhotoError(PHOTO_REJECT_MESSAGE[notOwn]);
        return;
      }
      setImageFile(file);
      setPhotoSource(trustedCamera ? "camera" : "gallery");
      setItems([]);
      setAnalysis(null);
      setAnalyzeError("");
      setPhotoError(notOwn ? PHOTO_WARN_MESSAGE[notOwn] : ""); // 경고만 — 사진은 그대로 올라간다
      setUploadedImagePreview(reader.result);
      // 미리보기와 같은 데이터에서 촬영 시각을 꺼내고, 지금 고른 날짜·끼니와 어긋나면
      // 옮길지 묻는다. 자동으로 옮기지는 않는다 — 날짜에 따라 적립 포인트가 달라지기 때문.
      const stamp = photoTakenAtFromDataUrl(reader.result, { fromCamera: trustedCamera });
      setPhotoTakenAt(stamp);
      setPlacementHint(suggestPlacement(stamp, recordDate, selectedMealType));
    };
    reader.readAsDataURL(file);
  }

  // 촬영 시각 제안 수락 — 사진은 그대로 둔 채 날짜·끼니만 옮긴다.
  function applyPlacementHint() {
    if (!placementHint) return;
    keepDraftRef.current = true;
    setPlacementHint(null);
    setRecordDate(placementHint.date);
    setSelectedMealType(placementHint.mealType);
  }

  async function handleAnalyzeMeal() {
    if (!imageFile || isAnalyzing) return;
    // 사진을 외부 AI(OpenAI)로 보내기 전 동의 확인 (App Store 5.1.2)
    if (!(await ensureAiConsent())) return;
    setIsAnalyzing(true);
    setAnalyzeError("");
    setItems([]);
    setAnalysis(null);
    setDeltaNote("");

    try {
      // multipart/form-data 로 사진 + 끼니 + 설명(선택)을 함께 전달.
      const formData = new FormData();
      formData.append("file", imageFile);
      formData.append("meal_time", selectedMealLabel || "");
      formData.append("source", photoSource); // 서버가 사진 출처와 함께 판정 결과를 기록한다
      if (mealDescription.trim()) formData.append("description", mealDescription.trim());

      const res = await fetch("/api/meals/analyze", {
        method: "POST",
        credentials: "include",
        body: formData,
      });
      if (res.status === 422) {
        // 서버가 '직접 찍은 사진이 아니다'라고 거절한 경우 — 안내 문구를 그대로 보여 준다.
        const body = await res.json().catch(() => null);
        setPhotoError(
          typeof body?.detail === "string" ? body.detail : PHOTO_REJECT_MESSAGE["no-camera-info"]
        );
        return;
      }
      if (!res.ok) throw new Error(`analyze ${res.status}`);
      const data = await res.json();

      setAnalysis(data);
      setItems((data.items || []).map(toLocalItem));
      if ((data.items || []).length === 0) {
        setAnalyzeError(data.notes || "사진에서 음식을 찾지 못했어요. 다시 시도해주세요.");
      }
    } catch (err) {
      console.error("[Diet] analyze failed:", err);
      setAnalyzeError("분석에 실패했어요. 다시 시도해주세요.");
    } finally {
      setIsAnalyzing(false);
    }
  }

  function handleRemoveImage() {
    setPhotoTakenAt(null);
    setPlacementHint(null);
    setUploadedImagePreview(null);
    setImageFile(null);
    setItems([]);
    setAnalysis(null);
    setAnalyzeError("");
    setPhotoError("");
  }

  function handleManualChange(field, value) {
    setManualEntry((prev) => ({ ...prev, [field]: value }));
  }

  // --- 항목 편집 -----------------------------------------------------------

  function updateItemName(id, raw) {
    const name = cleanInput(`item-${id}`, raw);
    setItems((prev) =>
      prev.map((it) =>
        it.id === id ? { ...it, name, needsReestimation: true } : it
      )
    );
  }

  function updateItemUnit(id, unit) {
    setItems((prev) =>
      prev.map((it) => {
        if (it.id !== id || it.unit === unit) return it;
        const q = num(it.quantity);
        // 컵 ↔ ml 은 같은 양을 단위만 바꿔 적는 것 — 영양소 그대로, AI 재추정 불필요
        if (it.unit === "컵" && unit === "ml") {
          return { ...it, unit, quantity: Math.max(10, Math.round((q * CUP_ML) / 10) * 10) };
        }
        if (it.unit === "ml" && unit === "컵") {
          return { ...it, unit, quantity: Math.max(0.1, round1(q / CUP_ML)) };
        }
        // 그 밖의 단위 → ml: '1개' 가 '1ml' 가 되면 거의 0kcal 로 재추정되므로 1개≈1컵(200ml)으로 잡는다
        let quantity = q;
        if (unit === "ml" && it.unit !== "g") quantity = Math.max(50, Math.round((q * CUP_ML) / 50) * 50);
        // ml → 세는 단위: 200ml ≈ 1, 0.5 단위로
        if (it.unit === "ml" && unit !== "g") quantity = Math.max(0.5, Math.round(q / CUP_ML / 0.5) * 0.5);
        return { ...it, unit, quantity, needsReestimation: true };
      })
    );
  }

  // 수량 증감 — 영양소를 비례로 스케일(저장 시 재추정 불필요).
  // AI 가 0.4컵처럼 칸 사이 값을 주면 0.9, 1.4 로 어색하게 오르던 문제(2026-12-21 피드백) —
  // 첫 누름에 가장 가까운 칸(0.5, 1, 1.5 …)으로 맞춘 뒤 한 칸씩 움직인다.
  function changeItemQty(id, dir) {
    setItems((prev) =>
      prev.map((it) => {
        if (it.id !== id) return it;
        const step = qtyStep(it.unit);
        const q = num(it.quantity);
        const k = q / step;
        // 부동소수 오차(0.5/0.5=0.99999…) 때문에 아주 작은 여유를 둔다
        let nextQty = dir > 0 ? (Math.floor(k + 1e-6) + 1) * step : (Math.ceil(k - 1e-6) - 1) * step;
        if (nextQty < step) nextQty = Math.min(q, step); // 한 칸보다 적게는 안 내려간다(0.4 는 그대로)
        nextQty = round1(nextQty);
        if (nextQty === q) return it;
        const ratio = it.quantity > 0 ? nextQty / it.quantity : 1;
        return {
          ...it,
          quantity: nextQty,
          calories: round1(it.calories * ratio),
          carbs: round1(it.carbs * ratio),
          protein: round1(it.protein * ratio),
          fat: round1(it.fat * ratio),
        };
      })
    );
  }

  function addItem() {
    setItems((prev) => [
      ...prev,
      {
        id: nextItemId(),
        name: "",
        calories: 0,
        carbs: 0,
        protein: 0,
        fat: 0,
        quantity: 1,
        unit: "개",
        isIngredient: null,
        needsReestimation: true,
      },
    ]);
  }

  function removeItem(id) {
    setItems((prev) => prev.filter((it) => it.id !== id));
  }

  async function handleApplyDelta() {
    const t = deltaText.trim();
    if (!t || isApplyingDelta) return;
    if (!(await ensureAiConsent())) return;
    setIsApplyingDelta(true);
    try {
      const res = await fetch("/api/meals/apply-delta", {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ items: items.map(toApiItem), delta_text: t }),
      });
      if (!res.ok) throw new Error(`delta ${res.status}`);
      const data = await res.json();
      setItems((data.items || []).map(toLocalItem));
      setDeltaText("");
      setDeltaNote(data.notes || "");
    } catch (err) {
      console.error("[Diet] apply-delta failed:", err);
      alert("수정사항 적용에 실패했어요. 다시 시도해주세요.");
    } finally {
      setIsApplyingDelta(false);
    }
  }

  // --- 저장 ---------------------------------------------------------------

  async function handleSaveMeal() {
    if (isSaving) return;
    if (hasItems) {
      await saveWithItems();
    } else {
      await saveManual();
    }
  }

  async function saveWithItems() {
    // 이름 있는 항목만 저장 대상
    const valid = items.filter((it) => it.name.trim());
    if (valid.length === 0) {
      alert("음식 항목을 하나 이상 입력해주세요.");
      return;
    }

    // 재추정은 음식 이름을 외부 AI 로 보낸다 — 동의하지 않으면 입력한 값 그대로 저장
    const need = valid.filter((it) => it.needsReestimation);
    const canUseAi = need.length > 0 && (await ensureAiConsent());

    setIsSaving(true);
    try {
      // 이름/단위가 바뀌었거나 새로 추가된 항목은 저장 직전에 영양소 재추정.
      let working = valid.map((it) => ({ ...it, needsReestimation: false }));
      if (canUseAi) {
        const results = await Promise.all(
          need.map(async (it) => {
            try {
              const res = await fetch("/api/meals/analyze-item", {
                method: "POST",
                credentials: "include",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                  name: it.name,
                  quantity: it.quantity,
                  unit: it.unit,
                }),
              });
              if (!res.ok) throw new Error(String(res.status));
              return { id: it.id, d: await res.json() };
            } catch {
              return { id: it.id, d: null };
            }
          })
        );
        const byId = Object.fromEntries(results.map((r) => [r.id, r.d]));
        working = valid.map((it) => {
          const d = byId[it.id];
          if (!d) return { ...it, needsReestimation: false };
          return {
            ...it,
            calories: d.calories ?? it.calories,
            carbs: d.carbs ?? it.carbs,
            protein: d.protein ?? it.protein,
            fat: d.fat ?? it.fat,
            needsReestimation: false,
          };
        });
      }

      const t = sumItems(working);
      const menu =
        (analysis?.suggested_description || working.map((i) => i.name).join(", "))
          .slice(0, 120) || null;
      const payload = {
        meal_type: selectedMealType,
        menu,
        calories: Math.round(t.calories),
        protein_g: round1(t.protein),
        carbs_g: round1(t.carbs),
        fat_g: round1(t.fat),
        image_path: analysis?.image_path || null,
        taken_at: analysis?.image_path ? photoTakenAt : null,
        ai_summary: analysis?.suggested_description || null,
        ai_comment: null,
        ai_notes: analysis?.notes || null,
        ai_confidence: analysis?.confidence ?? null,
        items: working.map(toApiItem),
      };

      await submitMeal(payload);
    } catch (err) {
      console.error("[Diet] save failed:", err);
      alert("저장에 실패했어요. 다시 시도해주세요.");
      setIsSaving(false);
    }
  }

  // 사진/AI 없이 직접 입력만으로 저장하는 폴백 경로.
  async function saveManual() {
    const nutritionFields = [
      manualEntry.calories,
      manualEntry.protein,
      manualEntry.carbs,
      manualEntry.fat,
    ];
    const filled = nutritionFields.filter((v) => String(v).trim() !== "").length;
    if (filled > 0 && filled < 4) {
      alert("영양 정보 4칸을 모두 입력하거나 모두 비워주세요.");
      return;
    }
    const useManual = filled === 4;
    const payload = {
      meal_type: selectedMealType,
      menu: manualEntry.menu.trim() || null, // 공백만이면 이름 없음
      calories: useManual ? Number(manualEntry.calories) : null,
      protein_g: useManual ? Number(manualEntry.protein) : null,
      carbs_g: useManual ? Number(manualEntry.carbs) : null,
      fat_g: useManual ? Number(manualEntry.fat) : null,
      image_path: analysis?.image_path || null,
      taken_at: analysis?.image_path ? photoTakenAt : null,
      ai_summary: null,
      ai_comment: null,
      items: null,
    };
    if (!payload.menu && payload.calories == null) {
      alert("사진을 분석하거나 직접 입력해주세요.");
      return;
    }
    setIsSaving(true);
    try {
      await submitMeal(payload);
    } catch (err) {
      console.error("[Diet] save failed:", err);
      alert("저장에 실패했어요. 다시 시도해주세요.");
      setIsSaving(false);
    }
  }

  // 새 기록이면 POST, 수정 중이면 PATCH. 수정은 포인트 적립이 없다.
  async function submitMeal(payload) {
    if (editingMeal) {
      // 수정은 사진을 바꾸지 않으므로 촬영 시각도 건드리지 않는다.
      const changes = { ...payload };
      delete changes.taken_at;
      const res = await fetch(`/api/meals/${editingMeal.id}`, {
        method: "PATCH",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(changes),
      });
      if (!res.ok) throw new Error(`update ${res.status}`);
      setShowPointReward(true);
      setSavedMessage(`${selectedMealLabel} 기록을 수정했어요`);
      setTimeout(() => {
        resetDraft();
        setEditingMeal(null);
        setIsSaving(false);
        setDayVersion((v) => v + 1);
      }, 1200);
      return;
    }

    const res = await fetch("/api/meals", {
      method: "POST",
      credentials: "include",
      headers: { "Content-Type": "application/json" },
      // 날짜는 항상 명시 — 서버 기본값(오늘)에 기대지 않는다.
      body: JSON.stringify({ ...payload, eaten_on: recordDate }),
    });
    if (!res.ok) throw new Error(`save ${res.status}`);
    const saved = await res.json();
    const pts = saved.points_earned ?? 0;

    // 적립된 포인트를 헤더에 바로 반영 (탭을 옮겨야 갱신되던 문제)
    refreshPoints();

    setEarnedPoints(pts);
    setShowPointReward(true);
    setSavedMessage(
      pts > 0 ? `${selectedMealLabel} 기록 완료! ${pts}P가 적립됐어요` : `${selectedMealLabel} 기록 완료!`
    );
    setTodayStatus((prev) =>
      prev.map((s) => (s.id === selectedMealType ? { ...s, state: "done" } : s))
    );
    setTimeout(() => {
      resetDraft();
      setIsAdding(false);
      setIsSaving(false);
      setDayVersion((v) => v + 1);
    }, 1700);
  }

  return (
    <div className="diet-page">
      <header className="home-header">
        <h1 className="home-logo">Cheddar</h1>
        <div className="point-summary">
          <span className="point-badge">P</span>
          <strong>{point.toLocaleString()}</strong>
        </div>
      </header>

      <div className="record-mode-toggle">
        <button
          type="button"
          className={`record-mode-tab ${mode === "diet" ? "is-active" : ""}`}
          onClick={() => setMode("diet")}
        >
          식단
        </button>
        <button
          type="button"
          className={`record-mode-tab ${mode === "exercise" ? "is-active" : ""}`}
          onClick={() => setMode("exercise")}
        >
          운동
        </button>
      </div>

      {/* 저장 중에는 날짜를 못 바꾸게 — 다른 날짜로 저장 결과가 섞이지 않도록 */}
      <RecordDateNav
        value={recordDate}
        onChange={setRecordDate}
        disabled={isSaving || showPointReward || isAnalyzing}
      />

      {mode === "exercise" ? (
        <Exercise embedded date={recordDate} />
      ) : (
        <>
          <section className="diet-page-title">
            <h2>식단 기록</h2>
            <p>AI가 음식을 항목별로 나눠 영양 정보를 분석합니다</p>
            <span className="diet-status-badge">
              {MEAL_TYPES.slice(0, 3).map((t, i) => (
                <span key={t.id}>
                  {i > 0 && " · "}
                  {t.label} {mealStateLabel(t.id)}
                </span>
              ))}
            </span>
          </section>

          {/* 1. 식사 타입 선택 */}
          <section className="meal-type-grid">
            {MEAL_TYPES.map((t) => (
              <button
                key={t.id}
                type="button"
                className={`meal-type-card ${selectedMealType === t.id ? "is-selected" : ""}`}
                onClick={() => setSelectedMealType(t.id)}
              >
                {t.label}
              </button>
            ))}
          </section>

          {/* 2. 사진 업로드 카드 */}
          <section className="meal-photo-card">
            {editingMeal ? (
              <div className="meal-upload-area">
                {editingPhoto && (
                  <img
                    src={assetUrl(editingPhoto)}
                    alt=""
                    className="meal-edit-image"
                    onError={handlePhotoError}
                  />
                )}
                <p className="meal-upload-title">{selectedMealLabel} 기록 수정 중</p>
                <p className="meal-upload-sub">아래에서 내용을 고친 뒤 저장하세요</p>
                <button
                  type="button"
                  className="meal-upload-button"
                  onClick={cancelEdit}
                  disabled={isSaving}
                >
                  수정 취소
                </button>
              </div>
            ) : !shouldShowUploadUI ? (
              <div className="meal-upload-area">
                <p className="meal-upload-title">
                  {hasRecord
                    ? `✓ ${selectedMealLabel} 기록 완료`
                    : `이 날은 ${selectedMealLabel} 기록이 없어요`}
                </p>
                {mealsOfType.length > 0 && (
                  <ul className="saved-meal-list">
                    {mealsOfType.map((m) => (
                      <li key={m.id} className="saved-meal">
                        {m.image_path && (
                          <img
                            src={assetUrl(m.image_path)}
                            alt=""
                            className="saved-meal-thumb"
                            onError={handlePhotoError}
                          />
                        )}
                        <div className="saved-meal-body">
                          <p className="saved-meal-menu">{m.menu || "메뉴 이름 없음"}</p>
                          {/* 그날 찍은 사진일 때만 — 예전 사진으로 기록한 경우엔 식사 시각이 아니다 */}
                          {m.taken_at && m.taken_at.slice(0, 10) === m.eaten_on && (
                            <p className="saved-meal-time">{formatClock(m.taken_at)}</p>
                          )}
                          {m.calories != null && (
                            <p className="saved-meal-macros">
                              {m.calories}kcal · 탄 {round1(m.carbs_g)}g · 단 {round1(m.protein_g)}g · 지{" "}
                              {round1(m.fat_g)}g
                            </p>
                          )}
                        </div>
                        {!viewOnly && (
                          <div className="saved-meal-actions">
                            <button type="button" onClick={() => startEdit(m)}>
                              수정
                            </button>
                            <button
                              type="button"
                              className="is-danger"
                              onClick={() => handleDeleteMeal(m)}
                            >
                              삭제
                            </button>
                          </div>
                        )}
                      </li>
                    ))}
                  </ul>
                )}
                {!viewOnly && (
                  <>
                    <p className="meal-upload-sub">추가 기록하려면 아래 버튼을 누르세요</p>
                    <button
                      type="button"
                      className="meal-upload-button"
                      onClick={() => setIsAdding(true)}
                    >
                      추가하기
                    </button>
                  </>
                )}
              </div>
            ) : uploadedImagePreview ? (
              <>
                <div className="meal-preview-wrap">
                  <img
                    src={uploadedImagePreview}
                    alt="식단 미리보기"
                    className="meal-preview-image"
                  />
                  <button
                    type="button"
                    className="meal-preview-remove"
                    onClick={handleRemoveImage}
                    aria-label="이미지 삭제"
                    disabled={isAnalyzing}
                  >
                    ✕
                  </button>
                  {isAnalyzing && (
                    <div className="meal-analyzing-overlay" role="status" aria-live="polite">
                      <div className="meal-spinner" aria-hidden="true">
                        <span className="meal-spinner-dot" />
                        <span className="meal-spinner-dot" />
                        <span className="meal-spinner-dot" />
                        <span className="meal-spinner-dot" />
                        <span className="meal-spinner-dot" />
                        <span className="meal-spinner-dot" />
                        <span className="meal-spinner-dot" />
                        <span className="meal-spinner-dot" />
                      </div>
                      <p className="meal-analyzing-text">체다가 음식을 항목별로 분석 중이에요</p>
                    </div>
                  )}
                </div>
                <div className="meal-photo-actions">
                  <label className="meal-upload-relabel">
                    갤러리
                    <input type="file" accept="image/*" onChange={handleImageUpload} hidden />
                  </label>
                  <label className="meal-upload-relabel">
                    재촬영
                    <input
                      type="file"
                      accept="image/*"
                      capture="environment"
                      onChange={(e) => handleImageUpload(e, true)}
                      hidden
                    />
                  </label>
                  <button
                    type="button"
                    className="meal-analyze-button"
                    onClick={handleAnalyzeMeal}
                    disabled={isAnalyzing || !imageFile}
                  >
                    {isAnalyzing ? "분석 중..." : "업로드 후 AI분석"}
                  </button>
                </div>
                {photoError && (
                  <p className="meal-photo-error" role="alert">
                    {photoError}
                  </p>
                )}
                {placementHint && photoTakenAt && !showPointReward && (
                  <div className="meal-time-hint" role="status">
                    <p className="meal-time-hint-text">
                      {dayWord(photoTakenAt.slice(0, 10))} {formatClock(photoTakenAt)}에 찍은
                      사진이에요.
                    </p>
                    {placementHint.date !== recordDate && isLateRecord(placementHint.date) && (
                      <p className="meal-time-hint-note">
                        옮기면 지난 기록이라 포인트가 절반만 적립돼요
                      </p>
                    )}
                    <div className="meal-time-hint-actions">
                      <button
                        type="button"
                        className="is-primary"
                        onClick={applyPlacementHint}
                        disabled={isAnalyzing || isSaving}
                      >
                        {placementHint.date !== recordDate
                          ? `${dayWord(placementHint.date)} ${
                              MEAL_TYPES.find((t) => t.id === placementHint.mealType)?.label
                            } 기록으로 옮기기`
                          : `${
                              MEAL_TYPES.find((t) => t.id === placementHint.mealType)?.label
                            } 기록으로 바꾸기`}
                      </button>
                      <button
                        type="button"
                        onClick={() => setPlacementHint(null)}
                        disabled={isAnalyzing || isSaving}
                      >
                        그대로 둘게요
                      </button>
                    </div>
                  </div>
                )}
              </>
            ) : (
              <div className="meal-upload-area">
                <p className="meal-upload-title">식단 사진을 올려주세요</p>
                <p className="meal-upload-sub">사진을 업로드하면 AI가 음식을 하나하나 분석합니다</p>
                <div className="meal-upload-options">
                  <label className="meal-upload-button">
                    갤러리에서 선택
                    <input type="file" accept="image/*" onChange={handleImageUpload} hidden />
                  </label>
                  <label className="meal-upload-button">
                    카메라로 촬영
                    <input
                      type="file"
                      accept="image/*"
                      capture="environment"
                      onChange={(e) => handleImageUpload(e, true)}
                      hidden
                    />
                  </label>
                </div>
                {photoError && (
                  <p className="meal-photo-error" role="alert">
                    {photoError}
                  </p>
                )}
              </div>
            )}
          </section>

          {shouldShowUploadUI && (
            <>
              {/* 분석 힌트용 설명(선택) — 사진 업로드 후 노출 */}
              {uploadedImagePreview && !hasItems && (
                <section className="meal-desc-input">
                  <label className="manual-field-label" htmlFor="meal-desc">
                    메뉴 설명 (선택) — 적어주면 분석이 더 정확해져요
                  </label>
                  <input
                    id="meal-desc"
                    type="text"
                    value={mealDescription}
                    onChange={(e) => setMealDescription(cleanInput("desc", e.target.value))}
                    placeholder="예: 학교 급식, 공기밥에 제육볶음"
                  />
                  {textHint("desc")}
                </section>
              )}

              {analyzeError && <p className="diet-error-text">{analyzeError}</p>}

              {/* 3-A. AI 분석 결과 — 항목별 편집 플레이트 */}
              {hasItems && (
                <section className="ai-plate" ref={resultRef}>
                  <div className="ai-plate-header">
                    <h3 className="ai-plate-title">{dayWord(recordDate)}의 식단표</h3>
                    <span className="ai-plate-total">
                      총 {Math.round(totals.calories)} kcal
                    </span>
                  </div>

                  {analysis?.confidence != null && (
                    <p className="ai-plate-confidence">
                      AI 인식 신뢰도 {Math.round(analysis.confidence * 100)}%
                    </p>
                  )}
                  {/* 의료 면책 — 칼로리·영양소는 AI 추정치. 심사(1.4.1)·이용자 보호에
                      필요하므로 분석 결과가 보일 때 항상 함께 보인다. 지우지 말 것. */}
                  <p className="ai-plate-disclaimer">
                    AI가 추정한 값이라 실제와 다를 수 있어요. 참고용으로만 활용해 주세요.
                    {/* 영양 정보 출처 — App Store 1.4.1 */}
                    <HealthSourcesLink />
                  </p>

                  <ul className="plate-list">
                    {items.map((it) => (
                      <li key={it.id} className="plate-item">
                        <div className="plate-item-top">
                          <input
                            className="plate-item-name"
                            type="text"
                            value={it.name}
                            onChange={(e) => updateItemName(it.id, e.target.value)}
                            placeholder="음식 이름"
                          />
                          <button
                            type="button"
                            className="plate-item-delete"
                            onClick={() => removeItem(it.id)}
                            aria-label="항목 삭제"
                          >
                            ✕
                          </button>
                        </div>
                        {textHint(`item-${it.id}`)}

                        <div className="plate-item-controls">
                          <div className="qty-stepper">
                            <button
                              type="button"
                              className="qty-btn"
                              onClick={() => changeItemQty(it.id, -1)}
                              aria-label="수량 감소"
                            >
                              −
                            </button>
                            <span className="qty-value">{round1(it.quantity)}</span>
                            <button
                              type="button"
                              className="qty-btn"
                              onClick={() => changeItemQty(it.id, +1)}
                              aria-label="수량 증가"
                            >
                              +
                            </button>
                          </div>
                          <select
                            className="unit-select"
                            value={UNIT_OPTIONS.includes(it.unit) ? it.unit : "개"}
                            onChange={(e) => updateItemUnit(it.id, e.target.value)}
                          >
                            {UNIT_OPTIONS.map((u) => (
                              <option key={u} value={u}>
                                {u}
                              </option>
                            ))}
                          </select>
                        </div>

                        <p className="plate-item-macros">
                          {it.needsReestimation ? (
                            <span className="plate-item-reest">
                              저장 시 {round1(it.quantity)}{it.unit} 기준으로 재계산돼요
                            </span>
                          ) : (
                            <>
                              {Math.round(it.calories)}kcal · 탄 {round1(it.carbs)}g · 단{" "}
                              {round1(it.protein)}g · 지 {round1(it.fat)}g
                            </>
                          )}
                        </p>
                      </li>
                    ))}
                  </ul>

                  <button type="button" className="plate-add-btn" onClick={addItem}>
                    + 음식 추가
                  </button>

                  {/* 자연어 수정사항 */}
                  <div className="delta-box">
                    <label className="manual-field-label" htmlFor="delta-input">
                      수정사항을 문장으로 알려주세요
                    </label>
                    <div className="delta-row">
                      <input
                        id="delta-input"
                        className="delta-input"
                        type="text"
                        value={deltaText}
                        onChange={(e) => setDeltaText(cleanInput("delta", e.target.value))}
                        placeholder="예: 공기밥 반만 먹었어, 깍두기 30g 추가"
                        onKeyDown={(e) => {
                          if (e.key === "Enter") handleApplyDelta();
                        }}
                      />
                      <button
                        type="button"
                        className="delta-apply"
                        onClick={handleApplyDelta}
                        disabled={isApplyingDelta || !deltaText.trim()}
                      >
                        {isApplyingDelta ? "적용 중..." : "적용"}
                      </button>
                    </div>
                    {textHint("delta")}
                    {deltaNote && <p className="delta-note">{deltaNote}</p>}
                  </div>
                </section>
              )}

              {/* 3-B. 직접 입력 — 항목이 없을 때만 노출 */}
              {!hasItems && (
                <section className="meal-manual-input">
                  <p className="meal-manual-label">직접 입력</p>
                  <label className="manual-field manual-field-full">
                    <span className="manual-field-label">메뉴 이름</span>
                    <input
                      type="text"
                      value={manualEntry.menu}
                      onChange={(e) => handleManualChange("menu", cleanInput("menu", e.target.value))}
                      placeholder="예: 치킨샐러드"
                    />
                    {textHint("menu")}
                  </label>

                  <div className="manual-field-grid">
                    <label className="manual-field">
                      <span className="manual-field-label">칼로리</span>
                      <div className="manual-field-input-wrap">
                        <input
                          type="number"
                          inputMode="numeric"
                          min="0"
                          value={manualEntry.calories}
                          onChange={(e) => handleManualChange("calories", e.target.value)}
                          placeholder="0"
                        />
                        <span className="manual-field-unit">kcal</span>
                      </div>
                    </label>
                    <label className="manual-field">
                      <span className="manual-field-label">단백질</span>
                      <div className="manual-field-input-wrap">
                        <input
                          type="number"
                          inputMode="numeric"
                          min="0"
                          value={manualEntry.protein}
                          onChange={(e) => handleManualChange("protein", e.target.value)}
                          placeholder="0"
                        />
                        <span className="manual-field-unit">g</span>
                      </div>
                    </label>
                    <label className="manual-field">
                      <span className="manual-field-label">탄수화물</span>
                      <div className="manual-field-input-wrap">
                        <input
                          type="number"
                          inputMode="numeric"
                          min="0"
                          value={manualEntry.carbs}
                          onChange={(e) => handleManualChange("carbs", e.target.value)}
                          placeholder="0"
                        />
                        <span className="manual-field-unit">g</span>
                      </div>
                    </label>
                    <label className="manual-field">
                      <span className="manual-field-label">지방</span>
                      <div className="manual-field-input-wrap">
                        <input
                          type="number"
                          inputMode="numeric"
                          min="0"
                          value={manualEntry.fat}
                          onChange={(e) => handleManualChange("fat", e.target.value)}
                          placeholder="0"
                        />
                        <span className="manual-field-unit">g</span>
                      </div>
                    </label>
                  </div>
                </section>
              )}

              {/* 4. 저장 버튼 + 보상 피드백 */}
              <div className="meal-save-wrap">
                <button
                  type="button"
                  className={`meal-save-button ${showPointReward ? "is-saved" : ""}`}
                  onClick={handleSaveMeal}
                  disabled={isSaving || showPointReward}
                >
                  {showPointReward
                    ? editingMeal ? "수정 완료!" : "기록 완료!"
                    : isSaving ? "저장 중..." : editingMeal ? "수정 내용 저장" : "식단 기록 저장"}
                </button>

                {showPointReward && !editingMeal && earnedPoints > 0 && (
                  <>
                    <span className="point-reward-badge">+{earnedPoints}P</span>
                    <span className="reward-sparkle reward-sparkle-1">✨</span>
                    <span className="reward-sparkle reward-sparkle-2">✨</span>
                    <span className="reward-sparkle reward-sparkle-3">✨</span>
                  </>
                )}
              </div>

              {savedMessage && <p className="saved-toast">{savedMessage}</p>}
            </>
          )}
        </>
      )}
    </div>
  );
}

export default Diet;
