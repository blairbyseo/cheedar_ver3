"""수면 수신(/api/health/sleep) · 맥락 변환(sleep_context) 단위 테스트."""
from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base, get_db
from app.core.deps import get_current_user
from app.main import app
from app.models.daily_sleep import DailySleep
from app.models.daily_steps import DailySteps
from app.models.user import User
from app.services import sleep_context


@pytest.fixture
def db_session():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(
        engine, tables=[User.__table__, DailySteps.__table__, DailySleep.__table__]
    )
    Session = sessionmaker(bind=engine)
    with Session() as session:
        user = User(user_id="sleeper", password_hash="x")
        session.add(user)
        session.commit()
        session.refresh(user)
        yield session, user


@pytest.fixture
def client(db_session):
    session, user = db_session
    app.dependency_overrides[get_db] = lambda: session
    app.dependency_overrides[get_current_user] = lambda: user
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


def test_sleep_sync_upserts_and_status(client, db_session, monkeypatch):
    session, user = db_session
    monkeypatch.setattr("app.routers.health.kst_today", lambda: date(2026, 10, 19))

    res = client.post(
        "/api/health/sleep",
        json={
            "nights": [
                {
                    "day": "2026-10-19",
                    "asleep_minutes": 390,
                    "bed_start": "2026-10-18T14:40:00Z",
                    "wake_end": "2026-10-18T22:05:00Z",
                },
                {"day": "2026-10-18", "asleep_minutes": 420},
            ]
        },
    )
    assert res.status_code == 200, res.text
    assert res.json() == {"saved": 2, "latest_day": "2026-10-19"}

    # 같은 밤을 다시 올리면 덮어쓴다
    client.post("/api/health/sleep", json={"nights": [{"day": "2026-10-19", "asleep_minutes": 400}]})
    rows = {r.day: r.asleep_minutes for r in session.query(DailySleep).filter_by(user_id=user.id)}
    assert rows == {date(2026, 10, 18): 420, date(2026, 10, 19): 400}

    status = client.get("/api/health/status").json()
    assert status["sleep_latest_day"] == "2026-10-19"
    assert status["sleep_latest_minutes"] == 400
    assert status["latest_day"] is None  # 걸음수는 아직 없음


def test_fmt_minutes():
    assert sleep_context.fmt_minutes(390) == "6시간 30분"
    assert sleep_context.fmt_minutes(420) == "7시간"
    assert sleep_context.fmt_minutes(45) == "45분"


def test_sleep_context_rules(db_session, monkeypatch):
    session, user = db_session
    today = date(2026, 10, 19)
    monkeypatch.setattr(sleep_context, "kst_today", lambda: today)

    assert sleep_context.build_sleep_context(session, user.id) == ""

    # 오늘 아침 390분, 어제 아침 30분(조각 — 평균 제외), 그제 450분
    for i, minutes in enumerate([390, 30, 450]):
        session.add(DailySleep(user_id=user.id, day=today - timedelta(days=i), asleep_minutes=minutes))
    session.commit()

    text = sleep_context.build_sleep_context(session, user.id)
    assert "어젯밤(오늘 2026-10-19 기상) 약 6시간 30분 잠" in text
    assert "밤 평균 약 7시간 30분" in text  # 30분짜리는 빠지고 450 만
    assert "칼로리" in text  # 금기 문구

    assert sleep_context.recent_avg_sleep_minutes(session, user.id) == 420  # (390+450)/2
    assert sleep_context.weekly_avg_sleep_minutes(session, user.id, date(2026, 10, 12)) == 450
    assert sleep_context.weekly_avg_sleep_minutes(session, user.id, date(2026, 10, 19)) == 390


def test_sleep_context_ignores_stale(db_session, monkeypatch):
    session, user = db_session
    monkeypatch.setattr(sleep_context, "kst_today", lambda: date(2026, 10, 19))
    session.add(DailySleep(user_id=user.id, day=date(2026, 10, 10), asleep_minutes=480))
    session.commit()
    assert sleep_context.build_sleep_context(session, user.id) == ""



def _post(client, source, minutes):
    return client.post(
        "/api/health/sleep",
        json={"source": source, "nights": [{"day": "2026-11-09", "asleep_minutes": minutes}]},
    )


def test_health_app_never_overwrites_mic_measurement(client, db_session, monkeypatch):
    """소리 측정(phone_mic)이 있는 날은 건강 앱 수면이 덮어쓰지 못한다. 반대는 덮어쓴다."""
    session, user = db_session
    monkeypatch.setattr("app.routers.health.kst_today", lambda: date(2026, 11, 9))

    def row():
        session.expire_all()
        return session.query(DailySleep).filter_by(user_id=user.id, day=date(2026, 11, 9)).one()

    assert _post(client, "health_connect", 480).status_code == 200
    assert (row().source, row().asleep_minutes) == ("health_connect", 480)

    assert _post(client, "phone_mic", 410).status_code == 200  # 측정이 건강 앱 기록을 덮음
    assert (row().source, row().asleep_minutes) == ("phone_mic", 410)

    assert _post(client, "health_connect", 395).status_code == 200  # 건강 앱은 측정을 못 덮음
    assert (row().source, row().asleep_minutes) == ("phone_mic", 410)

    assert _post(client, "phone_mic", 420).status_code == 200  # 같은 출처끼리는 더 긴 쪽으로
    assert row().asleep_minutes == 420

    assert _post(client, "phone_mic", 5).status_code == 200  # 같은 날 짧은 조각은 긴 기록을 못 덮음
    assert row().asleep_minutes == 420


def test_sleep_detail_metrics_saved_and_cleared(client, db_session, monkeypatch):
    """소리 측정 추가 지표(2026-11-27)는 저장되고, 지표 없는 기록으로 덮이면 NULL 로 비워진다."""
    session, user = db_session
    monkeypatch.setattr("app.routers.health.kst_today", lambda: date(2026, 11, 27))
    detail = {
        "deep_minutes": 80,
        "light_minutes": 250,
        "rem_minutes": 60,
        "awake_minutes": 25,
        "awakenings": 3,
        "sleep_efficiency": 94,
        "breathing_rate": 14.5,
        "breathing_detected_pct": 72,
        "apnea_count": 2,
        "hypopnea_count": 5,
    }
    res = client.post(
        "/api/health/sleep",
        json={"source": "phone_mic", "nights": [{"day": "2026-11-27", "asleep_minutes": 390, **detail}]},
    )
    assert res.status_code == 200, res.text
    session.expire_all()
    row = session.query(DailySleep).filter_by(user_id=user.id, day=date(2026, 11, 27)).one()
    assert {k: getattr(row, k) for k in detail} == detail

    # 예전 앱(지표 없음)의 더 긴 같은 출처 기록이 덮으면 지표는 비워진다
    client.post(
        "/api/health/sleep",
        json={"source": "phone_mic", "nights": [{"day": "2026-11-27", "asleep_minutes": 400}]},
    )
    session.expire_all()
    row = session.query(DailySleep).filter_by(user_id=user.id, day=date(2026, 11, 27)).one()
    assert row.asleep_minutes == 400
    assert all(getattr(row, k) is None for k in detail)

    # 범위 밖 값은 거절
    bad = client.post(
        "/api/health/sleep",
        json={"source": "phone_mic", "nights": [{"day": "2026-11-27", "asleep_minutes": 500, "sleep_efficiency": 150}]},
    )
    assert bad.status_code == 422


# ── 밝기·움직임 센서 기록(sensor_series) — 기록 전용 ─────────────────────────


def _series(**over):
    base = {
        "v": 1,
        "start_ms": 1_796_000_000_000,
        "t": [0, 30, 60],
        "phase": [-1, 1, 2],
        "lux": [None, 12, 0],
        "move": [None, 35, 40],
        "peak": [None, 80, 2100],
        "face": [None, 98, -97],
    }
    base.update(over)
    return base


def _post_night(client, series):
    return client.post(
        "/api/health/sleep",
        json={
            "source": "phone_mic",
            "nights": [{"day": "2026-10-19", "asleep_minutes": 400, "sensor_series": series}],
        },
    )


def test_sleep_sensor_series_saved_and_replaced(client, db_session, monkeypatch):
    session, user = db_session
    monkeypatch.setattr("app.routers.health.kst_today", lambda: date(2026, 10, 19))

    assert _post_night(client, _series()).status_code == 200
    row = session.query(DailySleep).filter_by(user_id=user.id).one()
    assert row.sensor_series == _series()

    # 같은 밤을 센서 기록 없이 다시 올리면 예전 묶음이 남지 않는다
    res = client.post(
        "/api/health/sleep",
        json={"source": "phone_mic", "nights": [{"day": "2026-10-19", "asleep_minutes": 410}]},
    )
    assert res.status_code == 200
    session.expire_all()
    row = session.query(DailySleep).filter_by(user_id=user.id).one()
    assert row.asleep_minutes == 410
    assert row.sensor_series is None


@pytest.mark.parametrize(
    "bad",
    [
        "not-a-dict",
        _series(v=2),
        _series(start_ms=0),
        _series(lux=[None, 12]),  # 길이가 다름
        _series(phase=[-1, 1, 9]),  # 범위 밖
        _series(t=[0, None, 60]),  # 시각은 비울 수 없음
        _series(move=[None, 3.5, 40]),  # 정수가 아님
        _series(t=list(range(2001)), phase=[1] * 2001, lux=[0] * 2001,
                move=[0] * 2001, peak=[0] * 2001, face=[0] * 2001),  # 너무 김
    ],
)
def test_sleep_bad_sensor_series_dropped_but_night_saved(client, db_session, monkeypatch, bad):
    session, user = db_session
    monkeypatch.setattr("app.routers.health.kst_today", lambda: date(2026, 10, 19))

    res = _post_night(client, bad)
    assert res.status_code == 200, res.text
    row = session.query(DailySleep).filter_by(user_id=user.id).one()
    assert row.asleep_minutes == 400
    assert row.sensor_series is None


def _series_v2(**over):
    base = _series(
        v=2,
        rms=[None, 10000, 3000],
        rms_sd=[None, 2000, 1000],
        speech=[None, 250, 0],
        breath_ms=[None, 4000, None],
        breath_cv=[None, 200, None],
    )
    base.update(over)
    return base


def test_sleep_sensor_series_v2_keeps_sound_features(client, db_session, monkeypatch):
    session, user = db_session
    monkeypatch.setattr("app.routers.health.kst_today", lambda: date(2026, 10, 19))

    assert _post_night(client, _series_v2()).status_code == 200
    row = session.query(DailySleep).filter_by(user_id=user.id).one()
    assert row.sensor_series == _series_v2()
    assert row.sensor_series["breath_ms"] == [None, 4000, None]


def test_sleep_sensor_series_keeps_pickup_light(client, db_session, monkeypatch):
    """엎어 둔 폰을 집은 순간의 밝기(pick)는 선택 항목 — 있으면 저장하고, 형식이 틀리면 그 항목만 버린다."""
    session, user = db_session
    monkeypatch.setattr("app.routers.health.kst_today", lambda: date(2026, 10, 19))

    assert _post_night(client, _series_v2(pick=[[7200, 64], [9000, 0]])).status_code == 200
    row = session.query(DailySleep).filter_by(user_id=user.id).one()
    assert row.sensor_series["pick"] == [[7200, 64], [9000, 0]]

    assert _post_night(client, _series_v2(pick=[[7200, "밝음"]])).status_code == 200
    session.expire_all()
    row = session.query(DailySleep).filter_by(user_id=user.id).one()
    assert row.sensor_series == _series_v2()


@pytest.mark.parametrize(
    "bad",
    [
        {k: v for k, v in _series_v2().items() if k != "rms"},  # v2 인데 소리 배열이 빠짐
        _series_v2(speech=[None, 1001, 0]),  # 범위 밖
        _series_v2(breath_ms=[None, 4000]),  # 길이가 다름
    ],
)
def test_sleep_bad_sensor_series_v2_dropped_but_night_saved(client, db_session, monkeypatch, bad):
    session, user = db_session
    monkeypatch.setattr("app.routers.health.kst_today", lambda: date(2026, 10, 19))

    assert _post_night(client, bad).status_code == 200
    row = session.query(DailySleep).filter_by(user_id=user.id).one()
    assert row.asleep_minutes == 400 and row.sensor_series is None


def _night(session, user, day, minutes, bed=None, wake=None):
    session.add(
        DailySleep(user_id=user.id, day=day, asleep_minutes=minutes, bed_start=bed, wake_end=wake)
    )
    session.commit()


def test_sleep_week_lists_seven_days_with_card_average(client, db_session, monkeypatch):
    session, user = db_session
    # 오늘을 수요일(12/16)로 두면 이번 주는 12/14(월)~12/20(일)
    monkeypatch.setattr("app.routers.health.kst_today", lambda: date(2026, 12, 16))
    _night(
        session, user, date(2026, 12, 14), 410,
        bed=datetime(2026, 12, 13, 15, 20, tzinfo=timezone.utc),
        wake=datetime(2026, 12, 13, 22, 10, tzinfo=timezone.utc),
    )
    _night(session, user, date(2026, 12, 15), 30)  # 너무 짧게 잡힌 밤
    _night(session, user, date(2026, 12, 13), 500)  # 지난주 일요일 — 이번 주에 안 섞임

    res = client.get("/api/health/sleep/week")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["start"] == "2026-12-14" and body["end"] == "2026-12-20"
    assert [d["day"] for d in body["days"]][0] == "2026-12-14"
    assert len(body["days"]) == 7
    mon, tue, wed = body["days"][:3]
    assert mon["asleep_minutes"] == 410 and mon["counted"] is True
    assert mon["bed_start"].startswith("2026-12-13T15:20") and mon["wake_end"].startswith("2026-12-13T22:10")
    assert tue["asleep_minutes"] == 30 and tue["counted"] is False
    assert wed["asleep_minutes"] is None and wed["counted"] is False
    # 짧은 밤은 평균에서 빠진다 — 주간 리포트 카드(weekly_avg_sleep_minutes)와 같은 값
    assert body["avg_minutes"] == 410
    assert body["avg_minutes"] == sleep_context.weekly_avg_sleep_minutes(session, user.id, date(2026, 12, 14))


def test_sleep_week_previous_week_and_clamps(client, db_session, monkeypatch):
    session, user = db_session
    monkeypatch.setattr("app.routers.health.kst_today", lambda: date(2026, 12, 16))
    _night(session, user, date(2026, 12, 13), 500)

    prev = client.get("/api/health/sleep/week", params={"start": "2026-12-10"}).json()
    assert prev["start"] == "2026-12-07"
    assert prev["days"][-1]["asleep_minutes"] == 500
    assert prev["avg_minutes"] == 500

    # 미래 주는 이번 주로, 너무 먼 과거는 8주 전으로 당긴다
    assert client.get("/api/health/sleep/week", params={"start": "2027-01-20"}).json()["start"] == "2026-12-14"
    assert client.get("/api/health/sleep/week", params={"start": "2026-01-01"}).json()["start"] == "2026-10-26"


def test_sleep_week_empty_user(client, monkeypatch):
    monkeypatch.setattr("app.routers.health.kst_today", lambda: date(2026, 12, 16))
    body = client.get("/api/health/sleep/week").json()
    assert body["avg_minutes"] is None
    assert all(d["asleep_minutes"] is None for d in body["days"])
