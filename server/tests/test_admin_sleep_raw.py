"""관리자 수면 원자료 내려받기(GET /api/admin/users/{id}/sleep-raw) 테스트."""
import io
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base, get_db
from app.core.deps import get_current_admin, get_current_user
from app.main import app
from app.models.daily_sleep import DailySleep
from app.models.sleep_empty_night import SleepEmptyNight
from app.models.user import User

KST = timezone(timedelta(hours=9))


def _series(start: datetime) -> dict:
    return {
        "v": 2, "start_ms": int(start.timestamp() * 1000), "t": [0, 30], "phase": [-1, 2],
        "lux": [None, 5], "move": [None, 8], "peak": [None, 25], "face": [None, -100],
        "rms": [None, 407], "rms_sd": [None, 565], "speech": [None, 25],
        "breath_ms": [None, 3500], "breath_cv": [None, 120], "pick": [[30, 4]],
    }


@pytest.fixture
def ctx():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(
        engine, tables=[User.__table__, DailySleep.__table__, SleepEmptyNight.__table__]
    )
    with sessionmaker(bind=engine)() as db:
        target = User(user_id="sleepy", password_hash="x", nickname="잠꾸러기")
        other = User(user_id="other", password_hash="x")
        db.add_all([target, other])
        db.commit()
        today = datetime.now(KST).replace(hour=0, minute=0, second=0, microsecond=0)
        for user, back, minutes in [(target, 0, 300), (target, 3, 111), (other, 0, 222)]:
            day = today - timedelta(days=back)
            db.add(DailySleep(user_id=user.id, day=day.date(), asleep_minutes=minutes,
                              source="phone_mic", sensor_series=_series(day)))
        night = today - timedelta(days=1)
        db.add(SleepEmptyNight(
            user_id=target.id, day=night.date(), started_at=night, ended_at=night + timedelta(hours=11),
            reason="stopped", measured_minutes=60, candidate_minutes=50, gap_minutes=384,
            exit_reason="=HYPERLINK(1)", interrupted=False, sensor_series=_series(night)))
        db.commit()
        app.dependency_overrides[get_db] = lambda: db
        app.dependency_overrides[get_current_admin] = lambda: target
        yield TestClient(app), target, other, today
    app.dependency_overrides.clear()


def test_recent_three_days_only_this_user(ctx):
    client, target, _, today = ctx
    res = client.get(f"/api/admin/users/{target.id}/sleep-raw")
    assert res.status_code == 200
    assert "spreadsheetml" in res.headers["content-type"]
    wb = load_workbook(io.BytesIO(res.content))
    rows = list(wb["하룻밤 요약"].iter_rows(min_row=2, values_only=True))
    # 오늘 결과 있는 밤 + 어제 결과 없는 밤. 사흘 전(범위 밖)과 다른 회원은 없다
    assert [(r[1], r[4]) for r in rows] == [("있음", 300), ("없음", None)]
    assert rows[1][16:19] == ("앱이 2시간 이상 꺼져 있어 못 잼", 60, 384)
    epochs = list(wb["30초 기록"].iter_rows(min_row=2, values_only=True))
    assert len(epochs) == 4
    assert epochs[1][1:] == (
        today.replace(tzinfo=None) + timedelta(seconds=30), "깊은 잠", 5, 8, 25, -100)
    assert wb.sheetnames == ["설명", "하룻밤 요약", "30초 기록"]
    # 소리·숨 항목은 파일에 넣지 않는다
    assert not any("소리" in h or "숨" in h for h in [c.value for c in wb["30초 기록"][1]])
    gone = today - timedelta(days=2)
    assert wb["설명"]["B3"].value == f"{gone.month}/{gone.day}"


def test_file_has_no_identity_and_no_formula(ctx):
    client, target, _, _ = ctx
    wb = load_workbook(io.BytesIO(client.get(f"/api/admin/users/{target.id}/sleep-raw").content))
    cells = [c for ws in wb for row in ws.iter_rows() for c in row]
    assert not any("sleepy" in str(c.value) or "잠꾸러기" in str(c.value) for c in cells)
    assert not any(c.data_type == "f" for c in cells)


def test_no_records_is_404_and_admin_only(ctx):
    client, target, other, _ = ctx
    db = app.dependency_overrides[get_db]()
    db.query(DailySleep).filter_by(user_id=other.id).delete()
    db.commit()
    assert client.get(f"/api/admin/users/{other.id}/sleep-raw").status_code == 404
    del app.dependency_overrides[get_current_admin]
    app.dependency_overrides[get_current_user] = lambda: target  # 일반 회원
    assert client.get(f"/api/admin/users/{target.id}/sleep-raw").status_code == 403
