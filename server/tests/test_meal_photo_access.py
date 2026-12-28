"""식단 사진 보호 — 누가 볼 수 있는지, 무엇이 저장되는지, 언제 지워지는지.

버킷이 비공개라고 보고(tests/fake_s3.py) 진짜 로그인 토큰으로 API 를 부른다.
"""
import io
import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import boto3
import pytest
from botocore.config import Config
from botocore.exceptions import NoCredentialsError
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine, func, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base, get_db
from app.core.security import create_access_token, hash_password
from app.main import app
from app.models.meal import Meal, MealType
from app.models.meal_analysis_log import MealAnalysisLog
from app.models.meal_photo_deletion import MealPhotoDeletion
from app.models.site import Site, UserSite
from app.models.user import User
from app.routers import meals as meals_router
from app.scripts import retry_photo_deletions
from app.services import meal_photos, uploads
from tests.fake_s3 import KEY_ID, SECRET, FakeS3

BUCKET = "cheddar-0519"
BASE = f"https://{BUCKET}.s3.ap-northeast-2.amazonaws.com/"
LEGACY = "https://cheddar-diet-uploads.s3.ap-northeast-2.amazonaws.com/diet/" + "a" * 32 + ".jpeg"
TODAY = date(2026, 12, 28)


def _jpeg() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (40, 20), (200, 120, 30)).save(out, format="JPEG")
    return out.getvalue()


class World:
    def __init__(self, Session, s3, upload_dir):
        self.Session, self.s3, self.upload_dir = Session, s3, upload_dir
        self.client = TestClient(app)
        with Session() as s:
            s.add_all([Site(code="ssg", name="가 기관"), Site(code="kdj", name="나 기관")])
            s.flush()
            people = {
                "me": {}, "other": {},
                "ssg_admin": dict(is_admin=True, admin_site_code="ssg"),
                "kdj_admin": dict(is_admin=True, admin_site_code="kdj"),
                "ops": dict(is_admin=True),
            }
            rows = {
                n: User(user_id=n, password_hash="x", ai_consent_at=datetime.now(timezone.utc), **kw)
                for n, kw in people.items()
            }
            s.add_all(rows.values())
            s.flush()
            s.add(UserSite(user_id=rows["me"].id, site_code="ssg"))
            s.commit()
            self.ids = {n: u.id for n, u in rows.items()}

    def call(self, who, method, path, **kw):
        headers = {}
        if who:
            headers["Authorization"] = f"Bearer {create_access_token(self.ids[who])}"
        return self.client.request(method, path, headers=headers, **kw)

    def upload(self, who="me") -> str:
        """사진을 올려 분석하고, 앱이 받는 주소를 돌려준다."""
        r = self.call(who, "POST", "/api/meals/analyze", files={"file": ("a.jpg", _jpeg(), "image/jpeg")})
        assert r.status_code == 200, r.text
        return r.json()["image_path"]

    def save(self, image, who="me", **extra):
        return self.call(who, "POST", "/api/meals", json={"meal_type": "lunch", "menu": "밥", "image_path": image, **extra})

    def add_meal(self, image, who="me") -> int:
        """예전에 저장된 행을 그대로 넣는다."""
        with self.Session() as s:
            m = Meal(user_id=self.ids[who], meal_type=MealType.lunch, eaten_on=TODAY, menu="옛날", image_path=image)
            s.add(m)
            s.commit()
            return m.id

    def stored(self, meal_id):
        with self.Session() as s:
            return s.get(Meal, meal_id).image_path

    def pending(self) -> int:
        with self.Session() as s:
            return s.scalar(select(func.count()).select_from(MealPhotoDeletion))

    def has_file(self, url) -> bool:
        return (BUCKET, meal_photos.parse_photo_url(url).key) in self.s3.objects


@pytest.fixture
def deleting(monkeypatch):
    """파일 삭제를 켠 상태(기본은 끔)."""
    monkeypatch.setattr(uploads.settings, "meal_photo_delete_files", True)


@pytest.fixture
def w(monkeypatch, tmp_path):
    s3 = FakeS3()

    def client(config=None):
        # 주소 서명은 진짜 S3 주소로, 올리기·지우기만 가짜 서버로 보낸다.
        endpoint = None if config is not None and config.signature_version else f"http://127.0.0.1:{s3.port}"
        return boto3.client(
            "s3", region_name="ap-northeast-2", endpoint_url=endpoint,
            aws_access_key_id=KEY_ID, aws_secret_access_key=SECRET,
            config=config if endpoint is None else Config(s3={"addressing_style": "path"}, retries={"total_max_attempts": 1}),
        )

    monkeypatch.setattr(uploads, "_s3_client", client)
    monkeypatch.setattr(uploads.settings, "upload_dir", str(tmp_path))
    monkeypatch.setattr(
        meals_router, "analyze_meal_image",
        lambda path, **k: {"items": [{"name": "김밥", "calories": Path(path).stat().st_size and 300}], "_model_used": "test"},
    )
    signer, signed_url = meal_photos._signer, meal_photos._signed_url  # 시험이 바꿔 끼워도 원래 것을 비운다
    signer.cache_clear()
    signed_url.cache_clear()
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine, tables=[
        t for t in Base.metadata.tables.values() if not any(isinstance(c.type, JSONB) for c in t.columns)
    ])
    Session = sessionmaker(bind=engine)

    def get_session():
        with Session() as s:
            yield s

    app.dependency_overrides[get_db] = get_session
    try:
        yield World(Session, s3, tmp_path)
    finally:
        app.dependency_overrides.clear()
        signer.cache_clear()
        signed_url.cache_clear()
        s3.close()


# -- 누가 볼 수 있나 ---------------------------------------------------------


def test_owner_gets_working_link_and_raw_address_is_closed(w):
    link = w.upload()
    saved = w.save(link).json()
    listed = w.call("me", "GET", "/api/meals").json()[0]["image_path"]
    one = w.call("me", "GET", f"/api/meals/{saved['id']}").json()["image_path"]
    for url in (link, saved["image_path"], listed, one):
        assert w.s3.fetch(url) == 200
    raw = w.stored(saved["id"])
    assert "?" not in raw and w.s3.fetch(raw) == 403  # DB 의 주소만으로는 못 연다


def test_who_can_see(w):
    meal = w.save(w.upload()).json()
    me = w.ids["me"]
    path = f"/api/admin/users/{me}/meals"
    # 자기 기관 관리자·운영팀은 사진이 열린다
    for who in ("ssg_admin", "ops"):
        r = w.call(who, "GET", path)
        assert r.status_code == 200 and w.s3.fetch(r.json()[0]["image_path"]) == 200
    # 다른 기관 관리자, 다른 회원, 비로그인은 주소 자체를 못 받는다
    for who, admin_code, own_code in (("kdj_admin", 404, 404), ("other", 403, 404), (None, 401, 401)):
        a, b = w.call(who, "GET", path), w.call(who, "GET", f"/api/meals/{meal['id']}")
        assert (a.status_code, b.status_code) == (admin_code, own_code)
        assert "amazonaws" not in a.text + b.text
    assert w.call("other", "GET", "/api/meals").json() == []


def test_admin_loses_access_when_member_moves_site(w):
    w.save(w.upload())
    with w.Session() as s:
        s.get(UserSite, w.ids["me"]).site_code = "kdj"
        s.commit()
    path = f"/api/admin/users/{w.ids['me']}/meals"
    assert w.call("ssg_admin", "GET", path).status_code == 404
    assert w.call("kdj_admin", "GET", path).status_code == 200


def test_link_expires_within_90_minutes_and_lasts_at_least_60(w):
    link = w.upload()
    w.s3.clock_offset = timedelta(minutes=59)
    assert w.s3.fetch(link) == 200
    w.s3.clock_offset = timedelta(minutes=91)
    assert w.s3.fetch(link) == 403


def test_reused_link_still_has_an_hour_left(w, monkeypatch):
    now = 1_800_000_000 // 1800 * 1800
    monkeypatch.setattr(meal_photos.time, "time", lambda: now)
    first = meal_photos.view_url(BASE + "meals/x.jpg")
    monkeypatch.setattr(meal_photos.time, "time", lambda: now + 1799)
    assert meal_photos.view_url(BASE + "meals/x.jpg") == first  # 같은 시간대: 같은 주소(다시 안 받음)
    calls = []
    monkeypatch.setattr(meal_photos, "_signed_url", lambda ref, ttl, window: calls.append(window) or "x")
    meal_photos.view_url(BASE + "meals/x.jpg")
    monkeypatch.setattr(meal_photos.time, "time", lambda: now + 1800)
    meal_photos.view_url(BASE + "meals/x.jpg")
    assert calls[1] == calls[0] + 1


def test_tampered_link_is_rejected(w):
    a, b = w.upload(), w.upload()
    swapped = a.replace(meal_photos.parse_photo_url(a).key, meal_photos.parse_photo_url(b).key)
    assert w.s3.fetch(swapped) == 403


def test_server_copy_is_not_public(w):
    link = w.upload()
    key = meal_photos.parse_photo_url(link).key
    assert (w.upload_dir / key).is_file()  # AI 분석용 사본은 있다
    # app 이 만들어질 때의 폴더에도 파일을 두고, 옛 공개 경로로 못 여는지 본다
    assert [r.path for r in app.routes if r.path.startswith("/uploads")] == ["/uploads/profiles"]
    for path in (f"/uploads/{key}", f"/uploads/profiles/../{key}", f"/uploads/profiles/%2e%2e/{key}"):
        assert w.client.get(path).status_code == 404


# -- 무엇을 저장하나 ---------------------------------------------------------


def test_signed_address_never_reaches_db(w):
    link = w.upload()
    meal = w.save(link).json()
    assert w.stored(meal["id"]) == link.split("?")[0]
    # 수정 화면은 받은 (서명된) 주소를 그대로 돌려보낸다
    r = w.call("me", "PATCH", f"/api/meals/{meal['id']}", json={"menu": "국", "image_path": meal["image_path"]})
    assert r.status_code == 200 and w.s3.fetch(r.json()["image_path"]) == 200
    assert w.stored(meal["id"]) == link.split("?")[0]
    assert w.pending() == 0
    with w.Session() as s:
        assert "X-Amz" not in json.dumps(list(s.scalars(select(MealAnalysisLog.image_path))))


def test_expired_or_broken_signature_can_still_be_saved_by_owner(w):
    link = w.upload()
    assert w.save(link.replace("X-Amz-Signature=", "X-Amz-Signature=00")).status_code == 201
    assert w.save(link.split("?")[0]).status_code == 201  # 예전 서버에서 받은 서명 없는 주소


def test_cannot_save_someone_elses_photo(w):
    theirs = w.upload("other")
    w.save(theirs, who="other")
    mine = w.save(w.upload()).json()
    before = w.stored(mine["id"])
    for url in (theirs, theirs.split("?")[0], "/uploads/" + meal_photos.parse_photo_url(theirs).key):
        assert w.save(url).status_code == 400
        assert w.call("me", "PATCH", f"/api/meals/{mine['id']}", json={"image_path": url}).status_code == 400
    assert w.stored(mine["id"]) == before and w.has_file(theirs)


@pytest.mark.parametrize("url", [
    "https://evil.example/meals/a.jpg",
    "https://evil.s3.ap-northeast-2.amazonaws.com/meals/a.jpg",
    f"https://{BUCKET}.s3.ap-northeast-2.amazonaws.com.evil.example/meals/a.jpg",
    BASE + "meals/../secret", BASE + "meals/%2e%2e/secret", BASE, "javascript:alert(1)", "http://[", "x",
    BASE + "meals/none.jpg", "s3://cheddar-0519/meals/a.jpg", BASE + "meals/%25.jpg",
])
def test_unknown_addresses_are_rejected(w, url):
    assert w.save(url).status_code == 400


@pytest.mark.parametrize("old", [
    BASE + "meals/old1.jpg",
    f"https://{BUCKET}.s3.amazonaws.com/meals/old1.jpg",
    f"https://{BUCKET}.s3-ap-northeast-2.amazonaws.com/meals/old1.jpg",
    f"https://{BUCKET}.s3.dualstack.ap-northeast-2.amazonaws.com/meals/old1.jpg",
    f"https://s3.ap-northeast-2.amazonaws.com/{BUCKET}/meals/old1.jpg",
    f"https://s3.amazonaws.com/{BUCKET}/meals/old1.jpg",
    BASE.replace("https", "http") + "meals/old1.jpg",
    BASE + "meals/old1.jpg?X-Amz-Expires=60&X-Amz-Signature=abc",
    "/uploads/meals/old1.jpg", "uploads/meals/old1.jpg",
])
def test_old_address_forms(w, deleting, old):
    """이미 저장된 모양이 달라도 보이고, 고칠 수 있고, 지우면 파일도 지워진다."""
    w.s3.objects[(BUCKET, "meals/old1.jpg")] = (_jpeg(), "image/jpeg")
    meal_id = w.add_meal(old)
    shown = w.call("me", "GET", f"/api/meals/{meal_id}").json()["image_path"]
    assert w.s3.fetch(shown) == 200
    r = w.call("me", "PATCH", f"/api/meals/{meal_id}", json={"menu": "수정", "image_path": shown})
    assert r.status_code == 200 and w.stored(meal_id) == BASE + "meals/old1.jpg"
    assert (BUCKET, "meals/old1.jpg") in w.s3.objects and w.pending() == 0
    assert w.save(shown, who="other").status_code == 400
    assert w.call("me", "DELETE", f"/api/meals/{meal_id}").status_code == 204
    assert (BUCKET, "meals/old1.jpg") not in w.s3.objects


@pytest.mark.parametrize("old", [LEGACY, "https://somewhere.example/a.jpg"])
def test_photos_outside_our_bucket_keep_working_as_before(w, old):
    meal_id = w.add_meal(old)
    assert w.call("me", "GET", f"/api/meals/{meal_id}").json()["image_path"] == old
    r = w.call("me", "PATCH", f"/api/meals/{meal_id}", json={"menu": "수정", "image_path": old})
    assert r.status_code == 200 and w.stored(meal_id) == old
    assert w.call("me", "DELETE", f"/api/meals/{meal_id}").status_code == 204
    assert w.pending() == 0  # 옛 서버의 파일은 건드리지 않는다


def test_legacy_bucket_is_signed_only_when_enabled(w, monkeypatch):
    monkeypatch.setattr(uploads.settings, "s3_legacy_photo_buckets", "cheddar-diet-uploads")
    ref = meal_photos.parse_photo_url(LEGACY)
    w.s3.objects[tuple(ref)] = (_jpeg(), "image/jpeg")
    meal_id = w.add_meal(LEGACY)
    shown = w.call("me", "GET", f"/api/meals/{meal_id}").json()["image_path"]
    assert shown != LEGACY and w.s3.fetch(shown) == 200 and w.s3.fetch(LEGACY) == 403
    assert w.call("me", "PATCH", f"/api/meals/{meal_id}", json={"image_path": shown}).status_code == 200
    assert w.stored(meal_id) == LEGACY
    w.call("me", "DELETE", f"/api/meals/{meal_id}")
    assert tuple(ref) in w.s3.objects


def test_signing_failure_does_not_hide_the_photo(w, monkeypatch):
    """None 을 주면 앱이 '사진 없음'으로 되돌려 보내 사진이 지워진다 — 원래 주소를 준다."""
    meal = w.save(w.upload()).json()
    meal_photos._signed_url.cache_clear()

    def boom(*a, **k):
        raise NoCredentialsError()

    monkeypatch.setattr(meal_photos, "_signer", boom)
    assert w.call("me", "GET", f"/api/meals/{meal['id']}").json()["image_path"] == w.stored(meal["id"])


def test_ownership_survives_analysis_log_failure(w, monkeypatch):
    real = meals_router.MealAnalysisLog

    def flaky(**fields):
        if "photo_check" in fields:
            raise RuntimeError("bad column")
        return real(**fields)

    monkeypatch.setattr(meals_router, "MealAnalysisLog", flaky)
    assert w.save(w.upload()).status_code == 201


# -- 언제 지우나 -------------------------------------------------------------


def test_delete_meal_deletes_file_and_server_copy(w, deleting):
    link = w.upload()
    meal = w.save(link).json()
    copy = w.upload_dir / meal_photos.parse_photo_url(link).key
    assert w.has_file(link) and copy.is_file()
    assert w.call("me", "DELETE", f"/api/meals/{meal['id']}").status_code == 204
    assert not w.has_file(link) and not copy.exists() and w.pending() == 0


def test_others_cannot_delete(w):
    link = w.upload()
    meal = w.save(link).json()
    assert w.call("other", "DELETE", f"/api/meals/{meal['id']}").status_code == 404
    assert w.has_file(link)


@pytest.mark.parametrize("remove", [False, True])
def test_changing_or_removing_photo_deletes_old_file(w, deleting, remove):
    old, new = w.upload(), w.upload()
    meal = w.save(old).json()
    r = w.call("me", "PATCH", f"/api/meals/{meal['id']}", json={"image_path": None if remove else new})
    assert r.status_code == 200
    assert not w.has_file(old) and w.has_file(new)


def test_edit_without_photo_field_keeps_file(w):
    link = w.upload()
    meal = w.save(link).json()
    assert w.call("me", "PATCH", f"/api/meals/{meal['id']}", json={"menu": "국"}).status_code == 200
    assert w.has_file(link)


def test_file_shared_by_two_meals_is_deleted_with_the_last_one(w, deleting):
    link = w.upload()
    a = w.save(link).json()["id"]
    b = w.add_meal(f"https://s3.amazonaws.com/{BUCKET}/" + meal_photos.parse_photo_url(link).key)  # 모양이 달라도
    w.call("me", "DELETE", f"/api/meals/{a}")
    assert w.has_file(link) and w.pending() == 0
    w.call("me", "DELETE", f"/api/meals/{b}")
    assert not w.has_file(link)


def test_failed_file_delete_keeps_meal_deleted_and_is_retried(w, deleting):
    first, second = w.upload(), w.upload()
    a, b = w.save(first).json()["id"], w.save(second).json()["id"]
    w.s3.fail_deletes = True
    assert w.call("me", "DELETE", f"/api/meals/{a}").status_code == 204
    assert w.call("me", "GET", f"/api/meals/{a}").status_code == 404
    assert w.has_file(first) and w.pending() == 1
    w.s3.fail_deletes = False
    # 방금 실패한 것은 바로 다시 하지 않는다(10분 뒤)
    w.call("me", "DELETE", f"/api/meals/{b}")
    assert not w.has_file(second) and w.pending() == 1
    with w.Session() as s:
        assert s.scalar(select(MealPhotoDeletion.attempts)) == 1
        assert meal_photos.retry_pending(s, limit=10) == (1, 0)  # 스크립트가 하는 일
    assert not w.has_file(first) and w.pending() == 0


def test_old_failures_are_retried_on_next_delete(w, deleting):
    first, second = w.upload(), w.upload()
    a, b = w.save(first).json()["id"], w.save(second).json()["id"]
    w.s3.fail_deletes = True
    w.call("me", "DELETE", f"/api/meals/{a}")
    w.s3.fail_deletes = False
    with w.Session() as s:
        row = s.scalar(select(MealPhotoDeletion))
        row.created_at -= timedelta(hours=1)
        row.last_tried_at -= timedelta(hours=1)
        s.commit()
    w.call("me", "DELETE", f"/api/meals/{b}")
    assert not w.has_file(first) and w.pending() == 0


def test_unexpected_error_while_deleting_does_not_break_the_response(w, deleting, monkeypatch):
    meal = w.save(w.upload()).json()

    def boom(*a, **k):
        raise RuntimeError("unexpected")

    monkeypatch.setattr(meal_photos, "delete_meal_image", boom)
    assert w.call("me", "DELETE", f"/api/meals/{meal['id']}").status_code == 204
    assert w.pending() == 1


def test_withdrawal_queues_photos_it_could_not_delete(w):
    link = w.upload()
    w.save(link)
    w.s3.fail_deletes = True
    assert w.call("ops", "POST", f"/api/admin/users/{w.ids['me']}/withdraw").status_code == 204
    assert w.has_file(link) and w.pending() == 1
    w.s3.fail_deletes = False
    with w.Session() as s:
        assert meal_photos.retry_pending(s, limit=10) == (1, 0)
    assert not w.has_file(link)


# -- 파일 삭제를 끈 상태(기본) ------------------------------------------------


def test_deleting_is_off_by_default():
    from app.core.config import Settings

    assert Settings.model_fields["meal_photo_delete_files"].default is False


def test_off_keeps_files_and_only_records_them(w, monkeypatch):
    monkeypatch.setattr(
        meal_photos, "delete_meal_image", lambda p: pytest.fail("파일을 지우려 했다")
    )
    a, b, c = w.upload(), w.upload(), w.upload()
    first, second = w.save(a).json()["id"], w.save(b).json()["id"]
    assert w.call("me", "DELETE", f"/api/meals/{first}").status_code == 204
    assert w.call("me", "PATCH", f"/api/meals/{second}", json={"image_path": c}).status_code == 200
    with w.Session() as s:  # 오래된 기록이 있어도 다음 삭제·재시도 명령이 지우지 않는다
        for row in s.scalars(select(MealPhotoDeletion)):
            row.created_at -= timedelta(days=1)
        s.commit()
        assert meal_photos.retry_pending(s, limit=10) == (0, 0)
    assert w.call("me", "DELETE", f"/api/meals/{second}").status_code == 204
    assert w.pending() == 3
    for url in (a, b, c):
        assert w.has_file(url) and (w.upload_dir / meal_photos.parse_photo_url(url).key).is_file()
    with w.Session() as s:
        assert "X-Amz" not in "".join(s.scalars(select(MealPhotoDeletion.image_path)))


def test_recorded_files_are_deleted_after_turning_on(w, monkeypatch):
    link = w.upload()
    meal = w.save(link).json()["id"]
    w.call("me", "DELETE", f"/api/meals/{meal}")
    assert w.has_file(link) and w.pending() == 1
    monkeypatch.setattr(uploads.settings, "meal_photo_delete_files", True)
    with w.Session() as s:
        assert meal_photos.retry_pending(s, limit=10) == (1, 0)
    assert not w.has_file(link) and w.pending() == 0


def test_off_does_not_record_file_still_used_by_another_meal(w):
    link = w.upload()
    a, b = w.save(link).json()["id"], w.save(link).json()["id"]
    w.call("me", "DELETE", f"/api/meals/{a}")
    assert w.pending() == 0
    w.call("me", "DELETE", f"/api/meals/{b}")
    assert w.has_file(link) and w.pending() == 1


# -- 회원 탈퇴: 설정이 꺼져 있어도 그 회원의 사진은 모두 지운다 ----------------


def withdraw(w, who="me", by="admin"):
    if by == "self":
        with w.Session() as s:
            s.get(User, w.ids[who]).password_hash = hash_password("pw-for-test")
            s.commit()
        r = w.call(who, "POST", "/api/auth/me/withdraw", json={"password": "pw-for-test"})
    else:
        r = w.call("ops", "POST", f"/api/admin/users/{w.ids[who]}/withdraw")
    assert r.status_code == 204, r.text


def keep_photo(w, who="me") -> str:
    """식단을 지워서 연구용으로 남은 사진."""
    link = w.upload(who)
    assert w.call(who, "DELETE", f"/api/meals/{w.save(link, who).json()['id']}").status_code == 204
    assert w.has_file(link)
    return link


def age_rows(w):
    """모든 기록을 하루 전 것으로 돌린다(저절로 다시 시도하는 대상이 되게)."""
    with w.Session() as s:
        for row in s.scalars(select(MealPhotoDeletion)):
            row.created_at -= timedelta(days=1)
            if row.last_tried_at:
                row.last_tried_at -= timedelta(days=1)
        s.commit()


def run_script(w, monkeypatch, capsys, *args) -> str:
    monkeypatch.setattr(retry_photo_deletions, "SessionLocal", w.Session)
    monkeypatch.setattr("sys.argv", ["retry_photo_deletions", *args])
    retry_photo_deletions.main()
    return capsys.readouterr().out


@pytest.mark.parametrize("by", ["self", "admin"])
@pytest.mark.parametrize("on", [False, True])
def test_withdrawal_deletes_current_and_kept_photos(w, monkeypatch, by, on):
    kept = keep_photo(w)
    before, now = w.upload(), w.upload()
    meal = w.save(before).json()["id"]
    assert w.call("me", "PATCH", f"/api/meals/{meal}", json={"image_path": now}).status_code == 200
    others = keep_photo(w, "other")
    monkeypatch.setattr(uploads.settings, "meal_photo_delete_files", on)
    withdraw(w, by=by)
    for url in (kept, before, now):
        assert not w.has_file(url)
        assert not (w.upload_dir / meal_photos.parse_photo_url(url).key).exists()
    assert w.stored(meal) is None
    assert w.has_file(others) and w.pending() == 1


def test_kept_photos_of_members_who_stay_are_never_deleted(w, monkeypatch, capsys):
    kept = [keep_photo(w, "other"), keep_photo(w, "other")]
    age_rows(w)
    keep_photo(w)
    withdraw(w)
    keep_photo(w, "ops")  # 다른 회원의 식단 삭제(저절로 다시 시도)
    out = run_script(w, monkeypatch, capsys, "--run")
    assert "끝남 0개, 실패 0개" in out and "남겨 둔 사진 3개" in out
    assert all(w.has_file(url) for url in kept)


@pytest.mark.parametrize("how", ["script", "next_delete"])
def test_failed_withdrawal_deletes_are_retried_while_off(w, monkeypatch, capsys, how):
    links = [keep_photo(w), keep_photo(w), w.upload()]
    w.save(links[2])
    others = keep_photo(w, "other")
    w.s3.fail_deletes = True
    withdraw(w)
    assert all(w.has_file(url) for url in links)
    assert "못 지운 사진 3개" in run_script(w, monkeypatch, capsys)
    # 저장소가 응답하지 않으면 두 번만 시도하고 탈퇴를 끝낸다
    assert [m for m, _, _ in w.s3.log].count("DELETE") == 2
    w.s3.fail_deletes = False
    if how == "script":
        assert "끝남 3개, 실패 0개" in run_script(w, monkeypatch, capsys, "--run")
    else:
        age_rows(w)
        keep_photo(w, "other")
    assert not any(w.has_file(url) for url in links) and w.has_file(others)


def test_withdrawal_survives_unexpected_error(w, monkeypatch):
    link = w.upload()
    w.save(link)
    with monkeypatch.context() as m:
        m.setattr(meal_photos, "delete_meal_image", lambda p: 1 / 0)
        withdraw(w)
    with w.Session() as s:
        assert s.get(User, w.ids["me"]).deleted_at is not None
        assert meal_photos.retry_pending(s, limit=10) == (1, 0)
    assert not w.has_file(link)


def test_withdrawal_leaves_file_used_by_another_member(w):
    link = w.upload()
    w.save(link)
    theirs = w.add_meal(w.stored(w.save(link).json()["id"]), "other")
    withdraw(w)
    assert w.has_file(link) and w.stored(theirs) and w.pending() == 0
    # 남은 회원이 식단을 지우면 그 회원 몫으로 남고, 그 회원까지 탈퇴하면 지워진다
    w.call("other", "DELETE", f"/api/meals/{theirs}")
    assert w.has_file(link) and w.pending() == 1
    withdraw(w, "other")
    assert not w.has_file(link) and w.pending() == 0


def test_withdrawal_leaves_file_kept_for_another_member(w):
    """내가 지운 식단의 사진을 다른 회원 식단이 쓰다가 그 회원이 탈퇴해도, 내 몫은 남는다."""
    link = w.upload()
    meal = w.save(link).json()["id"]
    w.add_meal(w.stored(meal), "other")
    w.call("me", "DELETE", f"/api/meals/{meal}")
    withdraw(w, "other")
    assert w.has_file(link) and w.pending() == 1
    withdraw(w)
    assert not w.has_file(link) and w.pending() == 0


def test_rows_without_owner_are_left_alone(w, monkeypatch, capsys):
    """주인을 모르는 기록은 탈퇴로도 재시도 명령으로도 지우지 않고, 개수만 알려 준다."""
    link = keep_photo(w)
    with w.Session() as s:
        s.scalars(select(MealPhotoDeletion)).one().user_id = None
        s.commit()
    withdraw(w)
    assert "주인을 모르는 사진 1개" in run_script(w, monkeypatch, capsys, "--run")
    assert w.has_file(link)


def test_file_also_listed_without_owner_is_kept(w):
    """같은 파일이 주인을 모르는 기록에도 있으면 다른 회원 것일 수 있어 남긴다."""
    link = w.upload()
    meal = w.save(link).json()["id"]
    with w.Session() as s:
        s.add(MealPhotoDeletion(image_path=s.get(Meal, meal).image_path))
        s.commit()
    withdraw(w)
    assert w.has_file(link) and w.pending() == 1


def test_withdrawal_does_not_touch_old_bucket(w):
    ref = meal_photos.parse_photo_url(LEGACY)
    w.s3.objects[(ref.bucket, ref.key)] = (b"old", "image/jpeg")
    meal = w.add_meal(LEGACY)
    withdraw(w)
    assert (ref.bucket, ref.key) in w.s3.objects
    assert not [m for m, _, _ in w.s3.log if m == "DELETE"]
    assert w.stored(meal) is None and w.pending() == 0


def test_analysis_log_address_matches_deletion_list(w):
    """0040 이 예전 기록의 주인을 찾는 근거 — 두 표의 주소가 글자까지 같다."""
    keep_photo(w)
    with w.Session() as s:
        row = s.scalars(select(MealPhotoDeletion)).one()
        log = s.scalars(select(MealAnalysisLog)).one()
        assert (row.image_path, row.user_id) == (log.image_path, log.user_id)


# -- 프로필 사진 · 저장소 ----------------------------------------------------


def test_profile_photo_loses_location_but_not_size(w):
    from tests.test_meal_photo_metadata import GPS_IFD, _jpeg_with_exif

    raw = _jpeg_with_exif(size=(1600, 1200), orientation=1)
    r = w.call("me", "PATCH", "/api/auth/me/profile-image", files={"file": ("p.jpg", raw, "image/jpeg")})
    assert r.status_code == 200, r.text
    path = r.json()["profile_image_path"]
    assert path.startswith("/uploads/profiles/")
    data = (w.upload_dir / "profiles" / path.rsplit("/", 1)[-1]).read_bytes()
    with Image.open(io.BytesIO(data)) as img:
        assert len(img.getexif()) == 0 and not img.getexif().get_ifd(GPS_IFD)
        assert img.size == (1600, 1200)
    assert b"TestPhoneMaker" not in data
    bad = w.call("me", "PATCH", "/api/auth/me/profile-image", files={"file": ("p.jpg", b"nope", "image/jpeg")})
    assert bad.status_code == 400


def test_repo_has_no_public_bucket_policy():
    """공개 읽기 정책 파일이 저장소에 다시 들어오면 누군가 적용할 수 있다."""
    for path in Path(__file__).resolve().parents[2].glob("*.json"):
        doc = json.loads(path.read_text(encoding="utf-8-sig"))
        for statement in doc.get("Statement", []) if isinstance(doc, dict) else []:
            assert statement.get("Effect") != "Allow" or statement.get("Principal") not in ("*", {"AWS": "*"}), path.name
