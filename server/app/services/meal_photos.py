"""식단 사진의 주소·소유자·삭제를 다루는 곳.

원칙
1. DB 에는 언제나 **서명 없는 원래 주소**만 저장한다(canonical_url).
2. 화면에 내줄 때만 잠깐 쓸 수 있는 서명된 주소로 바꾼다(view_url).
   부르는 쪽(라우트)이 이미 권한을 확인한 응답에서만 쓴다 — schemas/meal.py 의 MealOut 등.
3. 앱은 받은 주소를 저장할 때 그대로 돌려보낸다. 서명을 떼고, 본인이 올린 사진인지
   확인한 뒤에만 저장한다(photo_for_save).
4. 식단이 지워지거나 사진이 바뀌면 파일도 지운다. 지울 목록을 식단 변경과 같은
   트랜잭션에 적어 두므로(queue_photo_deletion) 파일 삭제가 실패해도 다시 시도할 수 있다.
   settings.meal_photo_delete_files 가 꺼져 있으면(기본) 적어 두기만 하고 파일은 남긴다.
"""

import logging
import re
import time
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from typing import NamedTuple
from urllib.parse import unquote, urlsplit

from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from fastapi import HTTPException, status
from sqlalchemy import delete, or_, select
from sqlalchemy.orm import Session

from app.models.meal import Meal
from app.models.meal_analysis_log import MealAnalysisLog
from app.models.meal_photo_deletion import MealPhotoDeletion
from app.services import uploads

logger = logging.getLogger(__name__)
settings = uploads.settings

NOT_YOUR_PHOTO_MESSAGE = "본인이 올린 사진만 저장할 수 있어요. 사진을 다시 올려 주세요."


# -- 주소 -------------------------------------------------------------------


class PhotoRef(NamedTuple):
    bucket: str
    key: str


# {버킷}.s3.{지역}.amazonaws.com · {버킷}.s3.amazonaws.com · {버킷}.s3-{지역}… · dualstack
_VIRTUAL_HOST = re.compile(
    r"^(?P<bucket>[a-z0-9][a-z0-9.-]*)\.s3(?:[.-](?:dualstack\.)?[a-z0-9-]+)?\.amazonaws\.com$"
)
# s3.{지역}.amazonaws.com/{버킷}/… · s3.amazonaws.com/{버킷}/…
_PATH_HOST = re.compile(r"^s3(?:[.-](?:dualstack\.)?[a-z0-9-]+)?\.amazonaws\.com$")
_SAFE_KEY = re.compile(r"^(?:[A-Za-z0-9_-][A-Za-z0-9._-]*/)+[A-Za-z0-9_-][A-Za-z0-9._-]*$")


def parse_photo_url(url: str | None) -> PhotoRef | None:
    """저장돼 있거나 앱이 보낸 주소 → 어느 버킷의 어느 파일인지. S3 주소가 아니면 None.

    서명(물음표 뒤)은 버린다. 서명이 만료됐거나 틀려도 상관없다 — 권한은 서명이 아니라
    로그인한 사람과 DB 기록으로 판단한다.
    """
    if not url:
        return None
    if url.startswith(("/uploads/meals/", "uploads/meals/")):
        # 서버 사본의 경로. 사본과 S3 파일은 이름이 같다(save_meal_image).
        bucket, key = settings.s3_bucket, url.split("uploads/", 1)[1].split("?", 1)[0]
    else:
        try:
            parts = urlsplit(url)
            host = (parts.hostname or "").lower()
        except ValueError:
            return None
        if parts.scheme not in ("http", "https"):
            return None
        path = unquote(parts.path).lstrip("/")
        if _PATH_HOST.match(host):
            bucket, _, key = path.partition("/")
        elif m := _VIRTUAL_HOST.match(host):
            bucket, key = m["bucket"], path
        else:
            return None
    return PhotoRef(bucket, key) if bucket and _SAFE_KEY.match(key) else None


def is_our_photo(ref: PhotoRef | None) -> bool:
    """이 서버가 올린(= 지워도 되는) 식단 사진인지."""
    return ref is not None and ref.bucket == settings.s3_bucket and ref.key.startswith("meals/")


def canonical_url(ref: PhotoRef) -> str:
    """DB 에 저장하는 모양. save_meal_image 가 만드는 주소와 같다."""
    return f"https://{ref.bucket}.s3.{settings.aws_region}.amazonaws.com/{ref.key}"


@lru_cache(maxsize=1)
def _signer():
    """서명 전용 클라이언트. 서명은 통신 없이 계산만 하므로 하나를 계속 쓴다."""
    return uploads._s3_client(
        Config(signature_version="s3v4", s3={"addressing_style": "virtual"})
    )


@lru_cache(maxsize=4096)
def _signed_url(ref: PhotoRef, ttl: int, window: int) -> str:
    # window 는 캐시 키로만 쓴다: 같은 시간대에는 같은 주소를 줘서 화면을 다시 열 때마다
    # 사진을 새로 받지 않게 한다.
    return _signer().generate_presigned_url(
        "get_object", Params={"Bucket": ref.bucket, "Key": ref.key}, ExpiresIn=ttl
    )


def view_url(stored: str | None) -> str | None:
    """저장된 주소 → 화면에 띄울 주소. 권한을 확인한 응답에서만 부른다.

    남은 시간은 언제나 (ttl - reuse) ~ ttl (기본 60~90분).
    서명할 수 없으면 원래 주소를 준다. 비공개 버킷에서는 안 열릴 뿐이고, 여기서 None 을 주면
    앱이 '사진 없음'으로 다시 저장해 사진이 지워진다.
    """
    ref = parse_photo_url(stored)
    if ref is None:
        return stored
    if not is_our_photo(ref) and ref.bucket not in settings.legacy_photo_buckets:
        return stored  # 우리가 서명할 권한이 없는 버킷(옛 서버 등) — 예전처럼 그대로
    try:
        window = int(time.time() // settings.meal_photo_url_reuse_seconds)
        return _signed_url(ref, settings.meal_photo_url_ttl_seconds, window)
    except (BotoCoreError, ClientError, ValueError):
        logger.exception("meal photo signing failed")
        return canonical_url(ref)


# -- 저장 -------------------------------------------------------------------


def _rows_with(column, ref: PhotoRef):
    """그 파일을 가리킬 수 있는 행의 조건(주소 모양이 여러 가지라 파일 이름으로 좁힌다)."""
    name = ref.key.rsplit("/", 1)[-1]
    return or_(
        column.endswith(f"/{name}", autoescape=True),
        column.contains(f"/{name}?", autoescape=True),
    )


def _owns_photo(db: Session, user_id: int, ref: PhotoRef) -> bool:
    """이 회원이 올린 사진인지 — 분석 기록(올릴 때 남는다)이나 본인의 기존 식단으로 확인."""
    for model in (MealAnalysisLog, Meal):
        paths = db.scalars(
            select(model.image_path).where(
                model.user_id == user_id, _rows_with(model.image_path, ref)
            )
        )
        if any(parse_photo_url(p) == ref for p in paths):
            return True
    return False


def photo_for_save(
    db: Session, user_id: int, sent: str | None, current: str | None = None
) -> str | None:
    """앱이 보낸 사진 주소 → DB 에 저장할 주소. 본인 사진이 아니면 400.

    current: 수정 중인 식단에 이미 저장된 주소. 같은 사진이면 그대로 통과시킨다.
    403 이 아니라 400 인 이유: 웹 앞단(CloudFront)이 403·404 를 index.html(200)로 바꿔서
    화면이 저장에 성공한 줄 안다.
    """
    if not sent:
        return None
    ref = parse_photo_url(sent)
    if current and (sent == current or (ref and ref == parse_photo_url(current))):
        return canonical_url(ref) if is_our_photo(ref) else current
    if ref is not None and _owns_photo(db, user_id, ref):
        return canonical_url(ref)
    raise HTTPException(status.HTTP_400_BAD_REQUEST, NOT_YOUR_PHOTO_MESSAGE)


# -- 삭제 -------------------------------------------------------------------

_DELETE_CONFIG = Config(connect_timeout=3, read_timeout=5, retries={"total_max_attempts": 2})
_RETRY_AFTER = timedelta(minutes=10)


def delete_meal_image(stored: str | None) -> bool:
    """식단 사진 파일(S3 + 서버 사본)을 지운다. 예외를 던지지 않는다.

    반환: 다시 시도해야 하면 False. 우리가 올린 파일이 아니면(옛 서버 버킷 등) 지우지 않고 True.
    """
    ref = parse_photo_url(stored)
    if not is_our_photo(ref):
        return True
    try:
        uploads._s3_client(_DELETE_CONFIG).delete_object(Bucket=ref.bucket, Key=ref.key)
        (Path(settings.upload_dir) / ref.key).unlink(missing_ok=True)
    except (BotoCoreError, ClientError, OSError) as exc:
        # 파일 이름은 남기지 않는다 — 로그에서 사진 주소가 새지 않게.
        logger.warning("meal photo delete failed: %s", _error_name(exc))
        return False
    return True


def _error_name(exc: Exception) -> str:
    if isinstance(exc, ClientError):
        return str(exc.response.get("Error", {}).get("Code", "ClientError"))
    return type(exc).__name__


def queue_photo_deletion(db: Session, stored: str | None) -> int | None:
    """지울 사진을 적어 둔다(commit 은 부르는 쪽). 지울 것이 없으면 None."""
    ref = parse_photo_url(stored)
    if not is_our_photo(ref):
        return None
    row = MealPhotoDeletion(image_path=canonical_url(ref))
    db.add(row)
    db.flush()
    return row.id


def _photo_in_use(db: Session, ref: PhotoRef) -> bool:
    paths = db.scalars(select(Meal.image_path).where(_rows_with(Meal.image_path, ref)))
    return any(parse_photo_url(p) == ref for p in paths)


def _try_deletion(db: Session, row: MealPhotoDeletion) -> bool:
    ref = parse_photo_url(row.image_path)
    # 다른 식단이 같은 파일을 쓰면 지우지 않는다. 그 식단이 지워질 때 다시 적힌다.
    in_use = _photo_in_use(db, ref)
    if not in_use and not settings.meal_photo_delete_files:
        return False  # 적어 둔 채로 남긴다
    done = in_use or delete_meal_image(row.image_path)
    if done:
        db.execute(delete(MealPhotoDeletion).where(MealPhotoDeletion.id == row.id))
    else:
        row.attempts += 1
        row.last_tried_at = datetime.now(timezone.utc)
    db.commit()
    return done


def retry_pending(db: Session, limit: int, min_age: timedelta = timedelta(0)) -> tuple[int, int]:
    """남은 삭제를 오래된 것부터 다시 시도한다. (끝난 수, 실패한 수)

    파일 삭제가 꺼져 있으면 아무것도 하지 않는다.
    """
    if not settings.meal_photo_delete_files:
        return 0, 0
    before = datetime.now(timezone.utc) - min_age
    rows = db.scalars(
        select(MealPhotoDeletion)
        .where(
            or_(
                MealPhotoDeletion.last_tried_at.is_(None),
                MealPhotoDeletion.last_tried_at <= before,
            ),
            MealPhotoDeletion.created_at <= before,
        )
        .order_by(MealPhotoDeletion.id)
        .limit(limit)
    ).all()
    results = [_try_deletion(db, row) for row in rows]
    return results.count(True), results.count(False)


def run_photo_deletion(db: Session, row_id: int | None) -> None:
    """식단 변경을 commit 한 뒤에 부른다. 무엇이 실패해도 예외를 던지지 않는다.

    이번 파일이 지워졌으면 전에 실패해 남은 것도 몇 개 다시 시도한다.
    """
    if row_id is None:
        return
    try:
        row = db.get(MealPhotoDeletion, row_id)
        if row is not None and _try_deletion(db, row):
            retry_pending(db, limit=3, min_age=_RETRY_AFTER)
    except Exception:
        db.rollback()
        logger.exception("meal photo deletion failed")
