"""구글시트 동기화 주소(/api/sheet-sync) 테스트."""
from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import get_settings
from app.core.database import Base, get_db
from app.main import app
from app.models.daily_sleep import DailySleep
from app.models.daily_steps import DailySteps
from app.models.site import UserSite
from app.models.user import User

TOKEN = "t" * 40


class _FixedDatetime(datetime):
    @classmethod
    def now(cls, tz=None):
        return datetime(2026, 11, 27, 3, 0, tzinfo=timezone.utc).astimezone(tz)


@pytest.fixture
def ctx(monkeypatch):
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(
        engine, tables=[User.__table__, UserSite.__table__, DailySteps.__table__, DailySleep.__table__]
    )
    monkeypatch.setattr(get_settings(), "sheet_sync_token", TOKEN)
    monkeypatch.setattr("app.routers.sheet_sync.datetime", _FixedDatetime)
    Session = sessionmaker(bind=engine)
    with Session() as s:
        a = User(user_id="alice", nickname="앨리스", email="a@example.com", password_hash="x", xp=50)
        b = User(user_id="bob", password_hash="x", xp=300)
        gone = User(
            user_id="deleted#3", password_hash=None, xp=999,
            deleted_at=datetime(2026, 11, 1, tzinfo=timezone.utc),
        )
        s.add_all([a, b, gone])
        s.commit()
        s.add_all(
            [
                DailySteps(user_id=a.id, day=date(2026, 11, 26), steps=4000, source="phone_sensor"),
                DailySteps(user_id=a.id, day=date(2026, 11, 27), steps=6000, source="phone_sensor"),
                DailySleep(
                    user_id=a.id, day=date(2026, 11, 27), asleep_minutes=420,
                    bed_start=datetime(2026, 11, 26, 14, 30, tzinfo=timezone.utc),  # KST 23:30
                    wake_end=datetime(2026, 11, 26, 21, 30, tzinfo=timezone.utc),  # KST 06:30
                    source="phone_mic",
                    deep_minutes=90, light_minutes=270, rem_minutes=60, awake_minutes=20,
                    awakenings=2, sleep_efficiency=95, breathing_rate=14.5,
                    breathing_detected_pct=80, apnea_count=1, hypopnea_count=3,
                ),
                DailySleep(
                    user_id=a.id, day=date(2026, 11, 26), asleep_minutes=120,
                    bed_start=datetime(2026, 11, 25, 16, 30, tzinfo=timezone.utc),  # KST 01:30
                    wake_end=datetime(2026, 11, 25, 18, 30, tzinfo=timezone.utc),  # KST 03:30
                    source="phone_mic",
                ),
                DailySteps(user_id=gone.id, day=date(2026, 11, 27), steps=1, source="phone_sensor"),
            ]
        )
        s.commit()
        app.dependency_overrides[get_db] = lambda: s
        try:
            yield TestClient(app)
        finally:
            app.dependency_overrides.clear()


def test_requires_token(ctx):
    assert ctx.get("/api/sheet-sync").status_code == 401
    assert ctx.get("/api/sheet-sync", headers={"X-Sync-Token": "wrong"}).status_code == 401


def test_disabled_when_token_not_configured(ctx, monkeypatch):
    monkeypatch.setattr(get_settings(), "sheet_sync_token", None)
    assert ctx.get("/api/sheet-sync", headers={"X-Sync-Token": TOKEN}).status_code == 404


def test_returns_two_sheets(ctx):
    data = ctx.get("/api/sheet-sync", headers={"X-Sync-Token": TOKEN}).json()

    # 참여율: XP 높은 순, 탈퇴 회원 제외, 이메일 없음
    assert data["participation"][0] == ["아이디", "닉네임 (카카오아이디)", "XP (참여율 높은 순)"]
    assert data["participation"][1:] == [["bob", "", 300], ["alice", "앨리스", 50]]
    assert "a@example.com" not in str(data)

    header, *rows = data["health"]
    assert len(rows) == 1  # 건강 기록 있는 회원만, 탈퇴 회원 제외
    row = dict(zip(header, rows[0]))
    assert row["아이디"] == "alice"
    assert row["최근 걸음수"] == 6000
    assert row["걸음 기록일수(180일)"] == 2
    assert row["평균 걸음수(180일)"] == 5000
    assert row["수면시간(분)"] == 420
    assert row["수면시간"] == "7시간 0분"
    assert row["잠든 시각"] == "2026-11-26 23:30"
    assert row["일어난 시각"] == "2026-11-27 06:30"
    assert "걸음 출처" not in header and "수면 출처" not in header
    # 걸음 열끼리, 수면 열끼리 모여 있다 (시트 머리글 색 구분용)
    import re

    kinds = [
        "steps" if "걸음" in h else "sleep" if re.search("수면|잠든|일어난", h) else "common"
        for h in header
    ]
    body = [k for k in kinds if k != "common"]
    assert body == sorted(body, key=lambda k: k != "steps")  # steps... 다음 sleep...
    assert kinds[:2] == ["common", "common"] and kinds[-1] == "common"
    # 23:30 과 01:30 의 평균은 자정을 넘어 00:30
    assert row["평균 잠든 시각(30일)"] == "00:30"
    assert row["평균 일어난 시각(30일)"] == "05:00"
    assert row["이상 수면 기록 수(180일, 3시간 미만·12시간 초과)"] == 1
    # 최근 밤 추가 지표
    assert row["깊은 수면(분)"] == 90
    assert row["렘수면(분, 추정)"] == 60
    assert row["수면 효율(%)"] == 95
    assert row["수면 중 호흡수(회/분)"] == 14.5
    assert row["수면 무호흡 의심(회)"] == 1
    assert row["수면 저호흡 의심(회)"] == 3
    assert all(len(r) == len(header) for r in rows)


def test_sleep_log_has_one_row_per_night(ctx):
    data = ctx.get("/api/sheet-sync", headers={"X-Sync-Token": TOKEN}).json()

    header, *rows = data["sleep_log"]
    assert all(len(r) == len(header) for r in rows)
    assert "수면 출처" not in header
    nights = [dict(zip(header, r)) for r in rows]
    # 지난 밤도 남는다 — 기상일 최신순
    assert [(n["기상일"], n["아이디"]) for n in nights] == [
        ("2026-11-27", "alice"),
        ("2026-11-26", "alice"),
    ]
    assert nights[0]["수면시간(분)"] == 420
    assert nights[0]["잠든 시각"] == "2026-11-26 23:30"
    assert nights[0]["수면 중 호흡수(회/분)"] == 14.5
    assert nights[1]["수면시간"] == "2시간 0분"
    assert nights[1]["깊은 수면(분)"] == ""  # 추가 지표 없는 밤은 빈칸


def test_sleep_log_keeps_nights_older_than_180_days_and_skips_deleted(ctx):
    s = app.dependency_overrides[get_db]()
    alice = s.query(User).filter_by(user_id="alice").one()
    gone = s.query(User).filter_by(user_id="deleted#3").one()
    s.add_all(
        [
            DailySleep(user_id=alice.id, day=date(2025, 12, 1), asleep_minutes=400, source="phone_mic"),
            DailySleep(user_id=gone.id, day=date(2026, 11, 27), asleep_minutes=300, source="phone_mic"),
        ]
    )
    s.commit()

    data = ctx.get("/api/sheet-sync", headers={"X-Sync-Token": TOKEN}).json()
    rows = data["sleep_log"][1:]
    assert [r[0] for r in rows] == ["2026-11-27", "2026-11-26", "2025-12-01"]
    assert {r[1] for r in rows} == {"alice"}


def test_admin_links_requires_admin_and_returns_url(monkeypatch):
    from app.core.deps import get_current_admin

    url = "https://docs.google.com/spreadsheets/d/example/edit"
    monkeypatch.setattr(get_settings(), "google_sheet_url", url)
    client = TestClient(app)
    assert client.get("/api/admin/links").status_code == 401  # 비로그인
    app.dependency_overrides[get_current_admin] = lambda: User(user_id="adm", is_admin=True, admin_role="staff")
    try:
        assert client.get("/api/admin/links").json() == {"google_sheet_url": url}
    finally:
        app.dependency_overrides.clear()


# -- 시트4: 수면 30초 기록 ---------------------------------------------------------


def _series(start_ms: int, n: int = 2) -> dict:
    return {
        "v": 2, "start_ms": start_ms, "t": [i * 30 for i in range(n)], "phase": [-1] + [2] * (n - 1),
        "lux": [None] + [5] * (n - 1), "move": [None] + [8] * (n - 1), "peak": [None] + [25] * (n - 1),
        "face": [None] + [-100] * (n - 1), "rms": [None] + [1] * (n - 1), "rms_sd": [None] + [1] * (n - 1),
        "speech": [None] + [1] * (n - 1), "breath_ms": [None] + [3000] * (n - 1),
        "breath_cv": [None] + [100] * (n - 1), "pick": [[30, 4]],
    }


@pytest.fixture
def raw(ctx):
    from sqlalchemy import JSON

    from app.models.sleep_empty_night import SleepEmptyNight

    global JSON_NULL
    JSON_NULL = JSON.NULL

    db = app.dependency_overrides[get_db]()
    SleepEmptyNight.__table__.create(db.get_bind())
    alice, bob, gone = db.query(User).order_by(User.id).all()
    night = datetime(2026, 11, 26, 15, 0, tzinfo=timezone.utc)  # KST 11/27 00:00
    db.query(DailySleep).filter_by(user_id=alice.id, day=date(2026, 11, 27)).update(
        {"sensor_series": _series(int(night.timestamp() * 1000))}
    )
    db.add_all(
        [
            # 같은 날 결과 없이 끊긴 앞부분 — 같은 밤으로 합쳐진다
            SleepEmptyNight(
                user_id=alice.id, day=date(2026, 11, 27), started_at=night, ended_at=night,
                reason="stopped", measured_minutes=1, candidate_minutes=0, gap_minutes=0,
                interrupted=True, sensor_series=_series(int(night.timestamp() * 1000) - 3600_000, 1),
            ),
            DailySleep(user_id=bob.id, day=date(2026, 11, 27), asleep_minutes=300, source="phone_mic",
                       sensor_series=_series(int(night.timestamp() * 1000))),
            # 예전 앱: 기록이 JSON null 로 저장된 밤, 움직임 최대·폰 자세가 없는 예전 형식(v1) 밤
            DailySleep(user_id=bob.id, day=date(2026, 11, 25), asleep_minutes=300, source="phone_mic",
                       sensor_series=JSON_NULL),
            DailySleep(user_id=bob.id, day=date(2026, 11, 26), asleep_minutes=300, source="phone_mic",
                       sensor_series={"v": 1, "start_ms": int((night - timedelta(days=1)).timestamp() * 1000), "t": [0],
                                      "phase": [2], "lux": [3], "move": [4]}),
            DailySleep(user_id=gone.id, day=date(2026, 11, 27), asleep_minutes=300, source="phone_mic",
                       sensor_series=_series(int(night.timestamp() * 1000))),
        ]
    )
    db.commit()
    return ctx, alice, bob


def test_sleep_raw_list_has_versions_and_skips_deleted_or_empty(raw):
    client, alice, bob = raw
    assert client.get("/api/sheet-sync/sleep-raw").status_code == 401
    data = client.get("/api/sheet-sync/sleep-raw", headers={"X-Sync-Token": TOKEN}).json()
    header = data["header"]
    # 밤 9시부터 오전 11시까지 30초 칸
    assert header[:5] == ["아이디", "날짜(일어난 날)", "21:00", "21:00:30", "21:01"]
    assert len(header) == 2 + 1680 and header[-1] == "10:59:30"
    # 30초 기록이 없는 밤(alice 11/26, bob 11/25 의 JSON null)과 탈퇴 회원은 없다
    assert [(n["key"], n["uid"]) for n in data["nights"]] == [
        ("bob|2026-11-26", bob.id), ("alice|2026-11-27", alice.id), ("bob|2026-11-27", bob.id)]
    assert all(n["ver"] for n in data["nights"])


def test_sleep_raw_rows_one_row_per_night_with_phases_across(raw):
    client, alice, _ = raw
    res = client.post(
        "/api/sheet-sync/sleep-raw", headers={"X-Sync-Token": TOKEN},
        json={"nights": [{"uid": alice.id, "day": "2026-11-27"}, {"uid": 3, "day": "2026-11-27"}]},
    )
    nights = res.json()["nights"]
    assert len(nights) == 1  # 탈퇴 회원 밤은 빠진다
    assert nights[0]["key"] == "alice|2026-11-27"
    [row] = nights[0]["rows"]
    assert row[:2] == ["alice", "2026-11-27"] and len(row) == 2 + 1680
    cells = row[2:]
    # 23:00 = 21:00 부터 240칸(결과 없는 앞부분), 00:00 = 360칸, 00:00:30 = 361칸
    assert (cells[240], cells[360], cells[361]) == ("켜", "켜", "깊")
    assert sum(1 for c in cells if c) == 3
    # 판정 글자만 — 밝기·움직임 숫자는 없다
    assert set(cells) <= {"", "켜", "깸", "얕", "깊", "렘"}


def test_sleep_raw_rows_old_format_and_empty_series(raw):
    client, _, bob = raw
    res = client.post(
        "/api/sheet-sync/sleep-raw", headers={"X-Sync-Token": TOKEN},
        json={"nights": [{"uid": bob.id, "day": "2026-11-26"}, {"uid": bob.id, "day": "2026-11-25"}]},
    )
    assert res.status_code == 200
    nights = res.json()["nights"]
    assert [n["key"] for n in nights] == ["bob|2026-11-26"]
    assert nights[0]["rows"][0][2 + 360] == "깊"


def test_sleep_raw_rows_limit(raw):
    client, alice, _ = raw
    many = [{"uid": alice.id, "day": "2026-11-27"}] * 41
    res = client.post("/api/sheet-sync/sleep-raw", headers={"X-Sync-Token": TOKEN}, json={"nights": many})
    assert res.status_code == 422


def test_sleep_check_lists_only_answered_nights(ctx):
    s = app.dependency_overrides[get_db]()
    alice = s.query(User).filter_by(user_id="alice").one()
    bob = s.query(User).filter_by(user_id="bob").one()
    gone = s.query(User).filter_by(user_id="deleted#3").one()
    # alice 11/27 — 고침: 앱 23:30~06:30(420분) → 회원 23:00~07:00(480분)
    edited = s.query(DailySleep).filter_by(user_id=alice.id, day=date(2026, 11, 27)).one()
    edited.app_bed_start, edited.app_wake_end, edited.app_asleep_minutes = (
        edited.bed_start, edited.wake_end, edited.asleep_minutes,
    )
    edited.bed_start = datetime(2026, 11, 26, 14, 0, tzinfo=timezone.utc)
    edited.wake_end = datetime(2026, 11, 26, 22, 0, tzinfo=timezone.utc)
    edited.asleep_minutes = 480
    edited.edited_at = datetime(2026, 11, 27, 0, 10, tzinfo=timezone.utc)  # KST 09:10
    # bob 11/27 — 맞음
    s.add_all([
        DailySleep(
            user_id=bob.id, day=date(2026, 11, 27), asleep_minutes=400, source="phone_mic",
            bed_start=datetime(2026, 11, 26, 15, 0, tzinfo=timezone.utc),
            wake_end=datetime(2026, 11, 26, 22, 0, tzinfo=timezone.utc),
            confirmed_at=datetime(2026, 11, 27, 0, 5, tzinfo=timezone.utc),
        ),
        DailySleep(  # 탈퇴 회원은 빠진다
            user_id=gone.id, day=date(2026, 11, 27), asleep_minutes=300, source="phone_mic",
            confirmed_at=datetime(2026, 11, 27, 0, 5, tzinfo=timezone.utc),
        ),
    ])
    s.commit()

    data = ctx.get("/api/sheet-sync", headers={"X-Sync-Token": TOKEN}).json()
    header, *rows = data["sleep_check"]
    nights = {r[1]: dict(zip(header, r)) for r in rows}
    assert set(nights) == {"alice", "bob"}  # 답하지 않은 alice 11/26 밤은 없다

    a = nights["alice"]
    assert a["회원 응답"] == "고침"
    assert a["응답 시각"] == "2026-11-27 09:10"
    assert (a["앱이 잰 잠든 시각"], a["앱이 잰 수면시간(분)"]) == ("2026-11-26 23:30", 420)
    assert (a["회원 기준 잠든 시각"], a["회원 기준 수면시간(분)"]) == ("2026-11-26 23:00", 480)
    assert (a["잠든 시각 차이(분)"], a["일어난 시각 차이(분)"], a["수면시간 차이(분)"]) == (-30, 30, 60)

    b = nights["bob"]
    assert b["회원 응답"] == "맞음"
    assert b["앱이 잰 잠든 시각"] == b["회원 기준 잠든 시각"] == "2026-11-27 00:00"
    assert (b["잠든 시각 차이(분)"], b["수면시간 차이(분)"]) == (0, 0)


def test_sleep_check_header_only_when_nobody_answered(ctx):
    data = ctx.get("/api/sheet-sync", headers={"X-Sync-Token": TOKEN}).json()
    assert len(data["sleep_check"]) == 1
    assert data["sleep_check"][0][3] == "회원 응답"
