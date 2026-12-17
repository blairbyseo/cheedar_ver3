"""식단 기록 글자 규칙 — 이모지·기호 지우기, 공백만인 기록 막기(2026-12-17)."""
import pytest
from pydantic import ValidationError

from app.schemas.meal import MealCreate, MealUpdate, clean_food_text


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("  치킨🍗 샐러드 ❤️ ", "치킨 샐러드"),
        ("Salad ✨", "Salad"),
        ("1️⃣ 김밥", "1 김밥"),
        ("👨‍👩‍👧", None),  # 이모지만 → 빈칸
        ("   ", None),  # 공백만 → 빈칸
        ("제육볶음 (1인분)·공기밥 1/2", "제육볶음 (1인분)·공기밥 1/2"),  # AI 문장부호는 그대로
        (None, None),
    ],
)
def test_clean_food_text(raw, expected):
    assert clean_food_text(raw) == expected


def test_create_rejects_whitespace_only_record():
    with pytest.raises(ValidationError, match="기록할 내용이 없어요"):
        MealCreate(meal_type="lunch", menu="   ")
    with pytest.raises(ValidationError, match="기록할 내용이 없어요"):
        MealCreate(meal_type="lunch", menu="😋", items=[{"name": "  "}, {"name": "🍙"}])


def test_create_cleans_menu_and_drops_unnamed_items():
    meal = MealCreate(meal_type="lunch", menu="김밥😋", items=[{"name": "🍙"}, {"name": " 김밥 "}])
    assert meal.menu == "김밥"
    assert [it.name for it in meal.items] == ["김밥"]


def test_create_allows_nutrition_or_photo_without_menu():
    assert MealCreate(meal_type="lunch", menu=" ", calories=500).menu is None
    assert MealCreate(meal_type="lunch", image_path="uploads/a.jpg").image_path == "uploads/a.jpg"


def test_update_cleans_but_keeps_partial():
    upd = MealUpdate(menu="  라면🍜 ")
    assert upd.model_dump(exclude_unset=True) == {"menu": "라면"}
    upd = MealUpdate(items=[{"name": "   "}])
    assert upd.model_dump(exclude_unset=True) == {"items": None}
