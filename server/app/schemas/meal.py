from datetime import date as DateType
from datetime import datetime

import unicodedata

from pydantic import BaseModel, Field, field_serializer, field_validator, model_validator

from app.models.meal import MealType
from app.services.meal_photos import view_url

# 이모지·기호로 보는 유니코드 분류(2026-12-17 사용자 요청: 식단 기록에 이모지·특수 문자 막기).
# 화면은 한글·영어·숫자·공백·쉼표·마침표·괄호만 받고, 서버는 예전 앱 대비로 이모지·기호만 지운다
# (AI 가 만든 메뉴 설명의 '·', '/' 같은 문장부호는 그대로 둔다).
_SYMBOL_CATEGORIES = {"So", "Sk", "Cs", "Co", "Cn", "Cf"}
_EMOJI_PARTS = {"\u20e3"} | {chr(c) for c in range(0xFE00, 0xFE10)}  # 키캡·이모지 모양 선택자


def clean_food_text(value: str | None) -> str | None:
    """이모지·기호를 지우고 앞뒤 공백을 자른다. 남는 게 없으면 None(공백만 입력한 칸)."""
    if value is None:
        return None
    kept = "".join(
        ch for ch in value
        if ch not in _EMOJI_PARTS and unicodedata.category(ch) not in _SYMBOL_CATEGORIES
    )
    kept = kept.strip()
    return kept or None


def _named_items(items: list["MealItem"] | None) -> list["MealItem"] | None:
    """이름이 비어(공백만·이모지만) 남지 않은 항목은 뺀다. 하나도 없으면 None."""
    if items is None:
        return None
    named = [it for it in items if it.name]
    return named or None


class MealItem(BaseModel):
    """분석된 음식 항목 하나. (Cheddar_Team_26 DietAnalyzeItem 이식)

    영양소 필드는 항목 단위 명칭(carbs/protein/fat)을 쓴다. 식사 전체 합계는
    Meal 의 calories/protein_g/carbs_g/fat_g 컬럼에 별도로 저장된다.
    """

    name: str
    calories: float | None = None
    carbs: float | None = None
    protein: float | None = None
    fat: float | None = None
    quantity: float | None = None
    unit: str | None = None
    is_ingredient: bool | None = None

    @field_validator("name")
    @classmethod
    def _clean_name(cls, v: str) -> str:
        return clean_food_text(v) or ""  # 빈 이름 항목은 저장 때 뺀다(_named_items)


class MealCreate(BaseModel):
    meal_type: MealType
    eaten_on: DateType | None = None  # default to today server-side
    taken_at: datetime | None = None  # 사진 촬영 시각(기기 현지 시각). 없으면 None
    menu: str | None = Field(default=None, max_length=120)
    calories: int | None = Field(default=None, ge=0)
    protein_g: float | None = Field(default=None, ge=0)
    carbs_g: float | None = Field(default=None, ge=0)
    fat_g: float | None = Field(default=None, ge=0)
    image_path: str | None = None
    ai_summary: str | None = None
    ai_comment: str | None = None
    ai_notes: str | None = None
    ai_confidence: float | None = None
    items: list[MealItem] | None = None  # AI 분석 항목들 (DB엔 JSON 문자열로 저장)

    _clean_menu = field_validator("menu")(lambda cls, v: clean_food_text(v))

    @model_validator(mode="after")
    def _not_empty(self) -> "MealCreate":
        # 공백만·이모지만 입력한 기록은 받지 않는다 — 빈 기록에 포인트가 쌓이지 않게
        self.items = _named_items(self.items)
        if self.menu is None and self.calories is None and not self.items and not self.image_path:
            raise ValueError("기록할 내용이 없어요. 메뉴 이름이나 사진을 넣어 주세요.")
        return self


class MealUpdate(BaseModel):
    meal_type: MealType | None = None
    menu: str | None = Field(default=None, max_length=120)
    calories: int | None = Field(default=None, ge=0)
    protein_g: float | None = Field(default=None, ge=0)
    carbs_g: float | None = Field(default=None, ge=0)
    fat_g: float | None = Field(default=None, ge=0)
    image_path: str | None = None
    ai_summary: str | None = None
    ai_comment: str | None = None
    items: list[MealItem] | None = None  # 보내면 항목 전체를 교체 (null 이면 항목 삭제)

    _clean_menu = field_validator("menu")(lambda cls, v: clean_food_text(v))

    @model_validator(mode="after")
    def _drop_unnamed_items(self) -> "MealUpdate":
        if "items" in self.model_fields_set:
            self.items = _named_items(self.items)
        return self


class MealOut(BaseModel):
    id: int
    meal_type: MealType
    eaten_on: DateType
    taken_at: datetime | None = None
    menu: str | None
    calories: int | None
    protein_g: float | None
    carbs_g: float | None
    fat_g: float | None
    image_path: str | None
    ai_summary: str | None
    ai_comment: str | None
    ai_notes: str | None = None
    ai_confidence: float | None = None
    items: str | None = None  # 항목 JSON 문자열 (프론트에서 JSON.parse)
    points_earned: int = 0  # 이 요청으로 새로 적립된 포인트 (생성 응답에서만 채워짐)
    created_at: datetime
    updated_at: datetime

    # DB 의 원래 주소를 잠깐 쓸 수 있는 서명된 주소로 바꿔 내보낸다. 이 응답을 돌려주는
    # 라우트는 반드시 본인 또는 볼 권한이 있는 관리자인지 먼저 확인해야 한다.
    _sign_photo = field_serializer("image_path")(view_url)

    class Config:
        from_attributes = True


class DailyStatusItem(BaseModel):
    meal_type: MealType
    state: str  # "done" | "missing" | "upcoming"


class DailyStatusResponse(BaseModel):
    date: DateType
    recorded_count: int
    total: int
    items: list[DailyStatusItem]


class AIAnalysisResult(BaseModel):
    """/api/meals/analyze 응답 — 음식 항목별 분석 결과."""

    analysis_id: str  # 매 분석마다 서버 생성 (편집 세션 식별용, 저장은 안 함)
    image_path: str | None = None
    items: list[MealItem] = []
    suggested_description: str | None = None
    calories: float | None = None
    carbs: float | None = None
    protein: float | None = None
    fat: float | None = None
    foods: list[str] = []
    confidence: float | None = None
    notes: str | None = None

    _sign_photo = field_serializer("image_path")(view_url)


class AnalyzeItemRequest(BaseModel):
    """단일 음식 항목 영양소 재추정 요청."""

    name: str
    quantity: float | None = None
    unit: str | None = None


class AnalyzeItemResponse(BaseModel):
    calories: float | None = None
    carbs: float | None = None
    protein: float | None = None
    fat: float | None = None
    notes: str | None = None


class ApplyDeltaRequest(BaseModel):
    """저장된 항목에 자연어 수정지시를 적용하는 요청."""

    items: list[MealItem]
    delta_text: str = Field(..., max_length=2000)


class ApplyDeltaResponse(BaseModel):
    items: list[MealItem]
    notes: str | None = None
