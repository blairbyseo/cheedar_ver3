"""결과가 없는 밤(/api/health/sleep-empty) — 저장 · 다시 보내기 · 수면 기록과 분리 · 탈퇴 삭제 테스트."""
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base, get_db
from app.core.deps import get_current_user
from app.main import app
from app.models.daily_sleep import DailySleep
from app.models.daily_steps import DailySteps
from app.models.meal import Meal
from app.models.meal_photo_deletion import MealPhotoDeletion
from app.models.sleep_empty_night import SleepEmptyNight
from app.models.sleep_reference import SleepReferenceSession
from app.models.step_reference import StepReferenceDay
from app.models.user import User
from app.services import account

SERIES = {"v": 1, "start_ms": 1796731230000, "t": [0, 30], "phase": [-1, 0],
          "lux": [None, 3], "move": [None, 80], "peak": [None, 200], "face": [None, 100]}
NIGHT = {
    "day": "2026-12-09",
    "started_at": "2026-12-08T12:00:00Z",
    "ended_at": "2026-12-09T02:00:00Z",
    "reason": "split",
    "measured_minutes": 400,
    "candidate_minutes": 300,
    "interrupted": False,
    "sensor_series": SERIES,
}


@pytest.fixture
def env(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    models = (User, DailySteps, DailySleep, Meal, MealPhotoDeletion, SleepReferenceSession, StepReferenceDay, SleepEmptyNight)
    Base.metadata.create_all(engine, tables=[m.__table__ for m in models])
    monkeypatch.setattr("app.routers.health.kst_today", lambda: date(2026, 12, 9))
    with sessionmaker(bind=engine)() as session:
        user = User(user_id="sleeper", password_hash="x")
        session.add(user)
        session.commit()
        app.dependency_overrides[get_db] = lambda: session
        app.dependency_overrides[get_current_user] = lambda: user
        try:
            yield TestClient(app), session, user
        finally:
            app.dependency_overrides.clear()


def test_saved_apart_from_daily_sleep_and_resend_overwrites(env):
    client, session, _ = env
    assert client.post("/api/health/sleep-empty", json=NIGHT).json() == {"saved": 1, "latest_day": "2026-12-09"}
    # 같은 측정을 다른 시간대 표기로 다시 보내도 한 줄
    again = {**NIGHT, "started_at": "2026-12-08T21:00:00+09:00", "reason": "awake"}
    assert client.post("/api/health/sleep-empty", json=again).status_code == 200
    row = session.execute(select(SleepEmptyNight)).scalar_one()
    assert (row.reason, row.measured_minutes, row.candidate_minutes) == ("awake", 400, 300)
    assert row.sensor_series["phase"] == [-1, 0]
    assert session.query(DailySleep).count() == 0


def test_stopped_night_keeps_when_and_why_the_app_died(env):
    client, session, _ = env
    died = {**NIGHT, "reason": "stopped", "gap_minutes": 384,
            "exit_reason": "package_updated", "exit_at": "2026-12-08T17:30:00Z"}
    assert client.post("/api/health/sleep-empty", json=died).json()["saved"] == 1
    row = session.execute(select(SleepEmptyNight)).scalar_one()
    assert (row.reason, row.gap_minutes, row.exit_reason) == ("stopped", 384, "package_updated")
    assert row.exit_at is not None


def test_bad_series_keeps_reason_and_old_day_is_dropped(env):
    client, session, _ = env
    assert client.post("/api/health/sleep-empty", json={**NIGHT, "sensor_series": {"v": 9}}).json()["saved"] == 1
    assert session.execute(select(SleepEmptyNight)).scalar_one().sensor_series is None
    assert client.post("/api/health/sleep-empty", json={**NIGHT, "day": "2026-01-01"}).json()["saved"] == 0


def test_withdraw_deletes_empty_nights(env):
    client, session, user = env
    client.post("/api/health/sleep-empty", json=NIGHT)
    account.anonymize_user(session, user)
    assert session.query(SleepEmptyNight).count() == 0
