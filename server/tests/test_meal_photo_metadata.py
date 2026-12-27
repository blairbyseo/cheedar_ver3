"""식단 사진 메타데이터 처리 — EXIF 제거(strip_image_metadata)와 촬영 시각 정리(clean_taken_at)."""
import io
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException
from PIL import Image

from app.models.meal_analysis_log import MealAnalysisLog
from app.services.record_dates import KST, clean_taken_at
from app.services.uploads import strip_image_metadata

GPS_IFD = 0x8825
EXIF_IFD = 0x8769
ORIENTATION = 0x0112
DATETIME_ORIGINAL = 0x9003


def _jpeg_with_exif(size=(40, 20), orientation=6) -> bytes:
    """GPS·촬영시각·회전 정보가 들어 있는 JPEG."""
    img = Image.new("RGB", size, (200, 30, 30))
    exif = Image.Exif()
    exif[ORIENTATION] = orientation
    exif[0x010F] = "TestPhoneMaker"
    exif.get_ifd(EXIF_IFD)[DATETIME_ORIGINAL] = "2026:11:22 19:12:05"
    exif.get_ifd(GPS_IFD)[1] = "N"
    exif.get_ifd(GPS_IFD)[2] = (37.0, 33.0, 59.0)
    out = io.BytesIO()
    img.save(out, format="JPEG", exif=exif)
    return out.getvalue()


def test_fixture_really_has_gps():
    exif = Image.open(io.BytesIO(_jpeg_with_exif())).getexif()
    assert exif.get_ifd(GPS_IFD)
    assert exif[ORIENTATION] == 6


def test_jpeg_exif_removed():
    raw = _jpeg_with_exif()
    cleaned = strip_image_metadata(raw, "image/jpeg")
    img = Image.open(io.BytesIO(cleaned))
    assert img.format == "JPEG"
    exif = img.getexif()
    assert len(exif) == 0
    assert not exif.get_ifd(GPS_IFD)
    assert not exif.get_ifd(EXIF_IFD)
    assert b"TestPhoneMaker" not in cleaned
    assert b"2026:11:22" not in cleaned


def test_orientation_applied_before_removal():
    # Orientation 6 = 시계 방향 90도 회전해서 보여야 함 → 가로 40x20 이 세로 20x40 으로.
    cleaned = strip_image_metadata(_jpeg_with_exif(size=(40, 20), orientation=6), "image/jpeg")
    assert Image.open(io.BytesIO(cleaned)).size == (20, 40)


def test_png_text_and_exif_removed():
    from PIL.PngImagePlugin import PngInfo

    img = Image.new("RGBA", (10, 10), (0, 255, 0, 128))
    info = PngInfo()
    info.add_text("Comment", "secret-location-note")
    exif = Image.Exif()
    exif[0x010F] = "TestPhoneMaker"
    out = io.BytesIO()
    img.save(out, format="PNG", pnginfo=info, exif=exif)
    assert b"secret-location-note" in out.getvalue()

    cleaned = strip_image_metadata(out.getvalue(), "image/png")
    result = Image.open(io.BytesIO(cleaned))
    assert result.format == "PNG"
    assert result.mode == "RGBA"  # 투명도 유지
    assert b"secret-location-note" not in cleaned
    assert b"TestPhoneMaker" not in cleaned


def test_webp_exif_removed():
    img = Image.new("RGB", (10, 10), (0, 0, 255))
    exif = Image.Exif()
    exif[0x010F] = "TestPhoneMaker"
    out = io.BytesIO()
    img.save(out, format="WEBP", exif=exif)
    cleaned = strip_image_metadata(out.getvalue(), "image/webp")
    assert Image.open(io.BytesIO(cleaned)).format == "WEBP"
    assert b"TestPhoneMaker" not in cleaned


def test_unreadable_file_rejected():
    with pytest.raises(HTTPException) as exc:
        strip_image_metadata(b"this is not an image", "image/jpeg")
    assert exc.value.status_code == 400


# --- clean_taken_at ---------------------------------------------------------


def test_taken_at_none_stays_none():
    assert clean_taken_at(None) is None


def test_taken_at_naive_kept_as_wall_clock():
    assert clean_taken_at(datetime(2026, 11, 22, 19, 12, 5)) == datetime(2026, 11, 22, 19, 12, 5)


def test_taken_at_aware_converted_to_kst_wall_clock():
    utc = datetime(2026, 11, 22, 10, 12, 5, tzinfo=timezone.utc)
    assert clean_taken_at(utc) == datetime(2026, 11, 22, 19, 12, 5)


def test_taken_at_implausible_dropped():
    assert clean_taken_at(datetime(1970, 1, 1, 0, 0, 0)) is None
    future = datetime.now(KST).replace(tzinfo=None) + timedelta(days=3)
    assert clean_taken_at(future) is None


# --- API: 촬영 시각 저장·조회 -------------------------------------------------


@pytest.fixture
def api(monkeypatch):
    from fastapi.testclient import TestClient
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    from app.core.database import Base, get_db
    from app.core.deps import get_current_admin, get_current_user
    from app.main import app
    from app.models.user import User

    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    # SQLite 는 JSONB 를 모른다 — 식단 저장·포인트 적립에 필요 없는 JSONB 테이블은 건너뛴다.
    from sqlalchemy.dialects.postgresql import JSONB

    tables = [
        t
        for t in Base.metadata.tables.values()
        if not any(isinstance(c.type, JSONB) for c in t.columns)
    ]
    Base.metadata.create_all(engine, tables=tables)
    with sessionmaker(bind=engine)() as session:
        user = User(user_id="a", password_hash="x")
        session.add(user)
        session.commit()
        app.dependency_overrides[get_db] = lambda: session
        app.dependency_overrides[get_current_user] = lambda: user
        app.dependency_overrides[get_current_admin] = lambda: user
        try:
            yield TestClient(app), user
        finally:
            app.dependency_overrides.clear()


def app_session():
    from app.core.database import get_db
    from app.main import app

    return app.dependency_overrides[get_db]()


def _today_stamp(hour=12, minute=40):
    now = datetime.now(KST)
    return now.replace(hour=hour, minute=minute, second=10, microsecond=0, tzinfo=None)


def test_taken_at_saved_and_returned_to_user_and_admin(api):
    client, user = api
    stamp = _today_stamp().isoformat()
    photo = "https://cheddar-0519.s3.ap-northeast-2.amazonaws.com/meals/a.jpg"
    session = app_session()
    session.add(MealAnalysisLog(user_id=user.id, image_path=photo, ai_ms=1, total_ms=1))
    session.commit()
    res = client.post(
        "/api/meals",
        json={"meal_type": "lunch", "menu": "제육볶음", "image_path": photo, "taken_at": stamp},
    )
    assert res.status_code == 201, res.text
    assert res.json()["taken_at"] == stamp

    listed = client.get("/api/meals").json()
    assert listed[0]["taken_at"] == stamp

    admin = client.get(f"/api/admin/users/{user.id}/meals").json()
    assert admin[0]["taken_at"] == stamp


def test_taken_at_optional_and_bad_value_does_not_block_save(api):
    client, _ = api
    res = client.post("/api/meals", json={"meal_type": "snack", "menu": "사과"})
    assert res.status_code == 201
    assert res.json()["taken_at"] is None

    res = client.post(
        "/api/meals",
        json={"meal_type": "snack", "menu": "배", "taken_at": "1970-01-01T00:00:00"},
    )
    assert res.status_code == 201
    assert res.json()["taken_at"] is None


def test_edit_does_not_erase_taken_at(api):
    client, _ = api
    stamp = _today_stamp(8, 5).isoformat()
    meal = client.post(
        "/api/meals", json={"meal_type": "breakfast", "menu": "토스트", "taken_at": stamp}
    ).json()
    res = client.patch(f"/api/meals/{meal['id']}", json={"menu": "토스트와 우유", "taken_at": None})
    assert res.status_code == 200
    assert res.json()["menu"] == "토스트와 우유"
    assert res.json()["taken_at"] == stamp


def test_large_photo_resized_to_max_side():
    # 세로 사진(회전 6)도 회전을 반영한 뒤 긴 변 기준으로 줄인다.
    cleaned = strip_image_metadata(_jpeg_with_exif(size=(4000, 3000), orientation=6), "image/jpeg")
    with Image.open(io.BytesIO(cleaned)) as img:
        assert img.size == (768, 1024)


def test_small_photo_not_upscaled():
    cleaned = strip_image_metadata(_jpeg_with_exif(size=(40, 20), orientation=1), "image/jpeg")
    with Image.open(io.BytesIO(cleaned)) as img:
        assert img.size == (40, 20)


# ── 직접 찍은 사진인지 확인 (스크린샷·받은 사진 차단) ──────────────────────────


def _plain_jpeg() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (40, 20), (10, 120, 200)).save(out, format="JPEG")
    return out.getvalue()


def _jpeg_with(make: str | None, captured: str | None) -> bytes:
    exif = Image.Exif()
    if make:
        exif[0x010F] = make
    if captured:
        exif.get_ifd(EXIF_IFD)[DATETIME_ORIGINAL] = captured
    out = io.BytesIO()
    Image.new("RGB", (40, 20), (10, 120, 200)).save(out, format="JPEG", exif=exif)
    return out.getvalue()


def test_camera_photo_is_own_photo():
    from app.services.uploads import is_own_photo

    assert is_own_photo(_jpeg_with_exif(), "20261130_121500.jpg")


def test_photo_without_exif_is_rejected():
    from app.services.uploads import is_own_photo

    assert not is_own_photo(_plain_jpeg(), "download.jpg")


def test_png_screenshot_is_rejected():
    from app.services.uploads import is_own_photo

    out = io.BytesIO()
    Image.new("RGB", (10, 10)).save(out, format="PNG")
    assert not is_own_photo(out.getvalue(), "image.png")


def test_capture_time_alone_or_maker_alone_is_not_enough():
    from app.services.uploads import has_camera_capture_info

    assert not has_camera_capture_info(_jpeg_with(make=None, captured="2026:11:30 12:15:00"))
    assert not has_camera_capture_info(_jpeg_with(make="TestPhoneMaker", captured=None))
    assert has_camera_capture_info(_jpeg_with(make="TestPhoneMaker", captured="2026:11:30 12:15:00"))


def test_screenshot_file_name_is_rejected_even_with_exif():
    from app.services.uploads import is_own_photo

    assert not is_own_photo(_jpeg_with_exif(), "Screenshot_20261130_121500_Chrome.jpg")
    assert not is_own_photo(_jpeg_with_exif(), "스크린샷 2026-11-30.jpg")


def test_unreadable_file_is_rejected():
    from app.services.uploads import is_own_photo

    assert not is_own_photo(b"this is not an image", "photo.jpg")


# ── 막지 않고 판정만 기록 (2026-12-04 임시) ─────────────────────────────────


def test_screen_photo_records_each_signal():
    from app.services.uploads import screen_photo

    assert screen_photo(_jpeg_with_exif(), "20261130_121500.jpg") == {
        "check": "own", "has_capture_time": True, "has_camera_maker": True,
    }
    # 갤럭시 스크린샷: 촬영 시각은 있고 제조사만 없다
    assert screen_photo(_jpeg_with(make=None, captured="2026:11:30 12:15:00"), "a.jpg") == {
        "check": "no-camera-info", "has_capture_time": True, "has_camera_maker": False,
    }
    assert screen_photo(_plain_jpeg(), "download.jpg") == {
        "check": "no-camera-info", "has_capture_time": False, "has_camera_maker": False,
    }
    # 파일 이름이 스크린샷이면 촬영 정보가 있어도 screenshot — 신호는 그대로 남긴다
    assert screen_photo(_jpeg_with_exif(), "Screenshot_1.jpg") == {
        "check": "screenshot", "has_capture_time": True, "has_camera_maker": True,
    }


@pytest.fixture
def analyze_api(api, monkeypatch, tmp_path):
    """/api/meals/analyze 를 S3·OpenAI 없이 부른다."""
    from app.core.deps import get_ai_consented_user
    from app.main import app
    from app.routers import meals as meals_router
    from app.services import uploads

    client, user = api

    class _FakeS3:
        def put_object(self, **kwargs):
            return {}

    real_client = uploads._s3_client
    monkeypatch.setattr(
        uploads, "_s3_client", lambda config=None: real_client(config) if config else _FakeS3()
    )
    monkeypatch.setattr(uploads.settings, "upload_dir", str(tmp_path))
    monkeypatch.setattr(
        meals_router,
        "analyze_meal_image",
        lambda *a, **k: {"items": [{"name": "김밥", "calories": 300}], "_model_used": "test"},
    )
    app.dependency_overrides[get_ai_consented_user] = lambda: user
    return client


def _last_log(client):
    from app.core.database import get_db
    from app.main import app
    from app.models.meal_analysis_log import MealAnalysisLog

    session = app.dependency_overrides[get_db]()
    return session.query(MealAnalysisLog).order_by(MealAnalysisLog.id.desc()).first()


def _analyze(client, contents, name, source=None, mime="image/jpeg"):
    data = {"meal_time": "점심"}
    if source is not None:
        data["source"] = source
    return client.post("/api/meals/analyze", files={"file": (name, contents, mime)}, data=data)


def test_not_own_gallery_photo_is_analyzed_and_recorded(analyze_api):
    res = _analyze(analyze_api, _plain_jpeg(), "download.jpg", source="gallery")
    assert res.status_code == 200, res.text
    assert res.json()["items"][0]["name"] == "김밥"
    log = _last_log(analyze_api)
    assert (log.photo_source, log.photo_check) == ("gallery", "no-camera-info")
    assert (log.photo_has_capture_time, log.photo_has_camera_maker) == (False, False)
    # 기록에는 원래 주소, 앱에는 같은 파일의 서명된 주소
    assert "?" not in log.image_path
    assert res.json()["image_path"].startswith(log.image_path + "?X-Amz-")


def test_own_photo_and_old_app_without_source_recorded(analyze_api):
    assert _analyze(analyze_api, _jpeg_with_exif(), "IMG_1.jpg", source="camera").status_code == 200
    log = _last_log(analyze_api)
    assert (log.photo_source, log.photo_check) == ("camera", "own")
    assert (log.photo_has_capture_time, log.photo_has_camera_maker) == (True, True)

    assert _analyze(analyze_api, _jpeg_with_exif(), "Screenshot_2.jpg").status_code == 200
    log = _last_log(analyze_api)
    assert (log.photo_source, log.photo_check) == (None, "screenshot")


def test_description_only_analysis_has_no_photo_record(analyze_api):
    res = analyze_api.post("/api/meals/analyze", data={"description": "김밥 한 줄"})
    assert res.status_code == 200, res.text
    log = _last_log(analyze_api)
    assert (log.photo_source, log.photo_check, log.photo_has_capture_time) == (None, None, None)


def test_blocking_can_be_turned_back_on(analyze_api, monkeypatch):
    from app.services import uploads

    monkeypatch.setattr(uploads.settings, "meal_photo_block_not_own", True)
    res = _analyze(analyze_api, _plain_jpeg(), "download.jpg", source="gallery")
    assert res.status_code == 422
    assert "직접 찍은 사진만" in res.json()["detail"]
    # 앱에서 방금 찍은 사진과 직접 찍은 갤러리 사진은 그대로 통과
    assert _analyze(analyze_api, _plain_jpeg(), "a.jpg", source="camera").status_code == 200
    assert _analyze(analyze_api, _jpeg_with_exif(), "IMG_1.jpg", source="gallery").status_code == 200
