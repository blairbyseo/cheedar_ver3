"""회원이 잠든·일어난 시각을 고치기(PUT/DELETE /api/health/sleep/{day}/times) 테스트."""
from datetime import date, datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base, get_db
from app.core.deps import get_current_user
from app.main import app
from app.models.daily_sleep import DailySleep
from app.models.user import User
from app.routers.health import edited_asleep_minutes

TODAY = date(2026, 12, 16)


@pytest.fixture
def db_session():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine, tables=[User.__table__, DailySleep.__table__])
    Session = sessionmaker(bind=engine)
    with Session() as session:
        user = User(user_id="sleeper", password_hash="x")
        other = User(user_id="other", password_hash="x")
        session.add_all([user, other])
        session.commit()
        session.refresh(user)
        session.refresh(other)
        yield session, user, other


@pytest.fixture
def client(db_session, monkeypatch):
    session, user, _ = db_session
    monkeypatch.setattr("app.routers.health.kst_today", lambda: TODAY)
    app.dependency_overrides[get_db] = lambda: session
    app.dependency_overrides[get_current_user] = lambda: user
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


def _utc(*args):
    return datetime(*args, tzinfo=timezone.utc)


def _night(session, user, day=TODAY, asleep=420, bed=(2026, 12, 15, 14, 0), wake=(2026, 12, 15, 22, 0)):
    """기본: KST 23:00 잠듦 → 07:00 일어남(8시간 중 7시간 잠)."""
    row = DailySleep(
        user_id=user.id, day=day, asleep_minutes=asleep, bed_start=_utc(*bed), wake_end=_utc(*wake),
        source="phone_mic", awake_minutes=60,
    )
    session.add(row)
    session.commit()
    return row


def _put(client, day="2026-12-16", bed="2026-12-15T13:30:00Z", wake="2026-12-15T22:30:00Z"):
    return client.put(f"/api/health/sleep/{day}/times", json={"bed_start": bed, "wake_end": wake})


def test_edit_keeps_app_values_and_shows_user_values(client, db_session):
    session, user, _ = db_session
    _night(session, user)

    # KST 22:30 → 07:30 으로 고침(앞뒤로 30분씩 늘림)
    res = _put(client)
    assert res.status_code == 200
    body = res.json()
    assert body["edited"] is True
    assert body["bed_start"].startswith("2026-12-15T13:30:00")
    assert body["wake_end"].startswith("2026-12-15T22:30:00")
    # 원래 8시간 중 7/8 잠 + 늘린 60분은 모두 잠 → 420 + 60
    assert body["asleep_minutes"] == 480
    assert body["app_asleep_minutes"] == 420
    assert body["app_bed_start"].startswith("2026-12-15T14:00:00")

    row = session.query(DailySleep).one()
    assert row.app_asleep_minutes == 420 and row.edited_at is not None

    # 주간 시트와 최근 밤도 회원 값으로 나온다
    week = client.get("/api/health/sleep/week").json()
    tue = next(d for d in week["days"] if d["day"] == "2026-12-16")
    assert tue["asleep_minutes"] == 480 and tue["edited"] and tue["editable"]
    latest = client.get("/api/health/sleep/latest").json()
    assert latest["day"] == "2026-12-16" and latest["edited"] and latest["source"] == "phone_mic"


def test_second_edit_keeps_first_app_values(client, db_session):
    session, user, _ = db_session
    _night(session, user)
    _put(client)
    # 두 번째: 원래 구간 안으로 줄임(KST 23:00 → 06:00) — 겹치는 7시간 × 7/8
    res = _put(client, bed="2026-12-15T14:00:00Z", wake="2026-12-15T21:00:00Z")
    body = res.json()
    assert body["asleep_minutes"] == round(420 * 7 / 8)
    assert body["app_asleep_minutes"] == 420
    assert body["app_wake_end"].startswith("2026-12-15T22:00:00")


def test_phone_reupload_does_not_overwrite_user_times(client, db_session):
    session, user, _ = db_session
    _night(session, user)
    _put(client)

    res = client.post(
        "/api/health/sleep",
        json={
            "source": "phone_mic",
            "nights": [{
                "day": "2026-12-16", "asleep_minutes": 430,
                "bed_start": "2026-12-15T14:05:00Z", "wake_end": "2026-12-15T22:05:00Z",
                "deep_minutes": 90,
            }],
        },
    )
    assert res.status_code == 200
    session.expire_all()
    row = session.query(DailySleep).one()
    assert row.asleep_minutes == 480  # 회원 값 그대로
    assert row.bed_start.replace(tzinfo=timezone.utc) == _utc(2026, 12, 15, 13, 30)
    assert row.app_asleep_minutes == 430  # 앱 값만 새로
    assert row.app_wake_end.replace(tzinfo=timezone.utc) == _utc(2026, 12, 15, 22, 5)
    assert row.deep_minutes == 90


def test_shorter_phone_reupload_compares_with_app_value(client, db_session):
    session, user, _ = db_session
    _night(session, user)
    # 회원이 짧게 고쳐도(4시간) 앱 값(420)보다 짧은 조각은 여전히 무시한다
    _put(client, bed="2026-12-15T18:00:00Z", wake="2026-12-15T22:00:00Z")
    client.post(
        "/api/health/sleep",
        json={"source": "phone_mic", "nights": [{"day": "2026-12-16", "asleep_minutes": 300}]},
    )
    session.expire_all()
    assert session.query(DailySleep).one().app_asleep_minutes == 420


def test_reset_restores_app_values(client, db_session):
    session, user, _ = db_session
    _night(session, user)
    _put(client)
    res = client.delete("/api/health/sleep/2026-12-16/times")
    assert res.status_code == 200
    body = res.json()
    assert body["edited"] is False and body["asleep_minutes"] == 420
    assert body["app_asleep_minutes"] is None
    assert body["bed_start"].startswith("2026-12-15T14:00:00")
    session.expire_all()
    row = session.query(DailySleep).one()
    assert row.edited_at is None and row.app_bed_start is None


@pytest.mark.parametrize(
    "bed,wake",
    [
        ("2026-12-15T22:00:00Z", "2026-12-15T14:00:00Z"),  # 거꾸로
        ("2026-12-15T21:50:00Z", "2026-12-15T22:00:00Z"),  # 10분
        ("2026-12-15T04:00:00Z", "2026-12-15T22:00:00Z"),  # 18시간
        ("2026-12-14T14:00:00Z", "2026-12-14T22:00:00Z"),  # 하루 전 아침에 일어남
    ],
)
def test_edit_rejects_bad_times(client, db_session, bed, wake):
    session, user, _ = db_session
    _night(session, user)
    assert _put(client, bed=bed, wake=wake).status_code == 422
    session.expire_all()
    assert session.query(DailySleep).one().edited_at is None


def test_edit_needs_own_recent_night(client, db_session):
    session, user, other = db_session
    _night(session, other)  # 다른 회원의 밤
    assert _put(client).status_code == 404
    old = _put(client, day="2026-11-20", bed="2026-11-19T14:00:00Z", wake="2026-11-19T22:00:00Z")
    assert old.status_code == 400


def test_latest_empty_user(client):
    res = client.get("/api/health/sleep/latest")
    assert res.status_code == 200 and res.json() is None


def test_edited_asleep_minutes_without_app_times():
    bed, wake = _utc(2026, 12, 15, 14), _utc(2026, 12, 15, 21)
    assert edited_asleep_minutes(None, None, 300, bed, wake) == 420


def _reupload(client, asleep=430, bed="2026-12-15T14:00:00Z", wake="2026-12-15T22:00:00Z"):
    return client.post(
        "/api/health/sleep",
        json={"source": "phone_mic", "nights": [
            {"day": "2026-12-16", "asleep_minutes": asleep, "bed_start": bed, "wake_end": wake},
        ]},
    )


def test_confirm_marks_night_and_latest_shows_it(client, db_session):
    session, user, _ = db_session
    _night(session, user)
    assert client.get("/api/health/sleep/latest").json()["confirmed"] is False

    res = client.post("/api/health/sleep/2026-12-16/confirm")
    assert res.status_code == 200
    body = res.json()
    assert body["confirmed"] is True and body["edited"] is False
    assert body["asleep_minutes"] == 420  # 값은 그대로
    assert client.get("/api/health/sleep/latest").json()["confirmed"] is True


def test_confirm_survives_same_times_reupload(client, db_session):
    session, user, _ = db_session
    _night(session, user)
    client.post("/api/health/sleep/2026-12-16/confirm")

    assert _reupload(client).status_code == 200  # 시각 그대로, 잔 시간만 조금 늘어남
    session.expire_all()
    assert session.query(DailySleep).one().confirmed_at is not None


def test_confirm_cleared_when_phone_moves_times(client, db_session):
    session, user, _ = db_session
    _night(session, user)
    client.post("/api/health/sleep/2026-12-16/confirm")

    assert _reupload(client, wake="2026-12-15T23:10:00Z").status_code == 200
    session.expire_all()
    row = session.query(DailySleep).one()
    assert row.confirmed_at is None  # 확인한 값이 아니게 됐으니 다시 묻는다
    assert row.wake_end.replace(tzinfo=timezone.utc) == _utc(2026, 12, 15, 23, 10)


def test_confirm_needs_own_recent_night(client, db_session):
    session, user, _ = db_session
    assert client.post("/api/health/sleep/2026-12-16/confirm").status_code == 404
    _night(session, user, day=date(2026, 11, 1))
    assert client.post("/api/health/sleep/2026-11-01/confirm").status_code == 400
