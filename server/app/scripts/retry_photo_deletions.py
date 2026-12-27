"""못 지운 식단 사진 파일을 다시 지운다.

식단을 지울 때 S3 가 실패하면 meal_photo_deletions 에 남는다. 다음 식단 삭제 때 몇 개씩
저절로 다시 시도하지만, 한꺼번에 처리하려면 이 스크립트를 돌린다.

    docker exec <컨테이너> python -m app.scripts.retry_photo_deletions           # 남은 개수만
    docker exec <컨테이너> python -m app.scripts.retry_photo_deletions --run     # 실제로 다시 시도

MEAL_PHOTO_DELETE_FILES 가 꺼져 있으면(기본) --run 을 줘도 지우지 않는다.
이미 지우기로 정해진 파일만 다룬다. 저장하지 않은 사진이나 옛 파일을 찾아 지우지 않는다.
"""
import argparse

from sqlalchemy import func, select

from app.core.config import get_settings
from app.core.database import SessionLocal
from app.models.meal_photo_deletion import MealPhotoDeletion
from app.services.meal_photos import retry_pending


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--run", action="store_true", help="실제로 다시 시도한다")
    parser.add_argument("--limit", type=int, default=500)
    args = parser.parse_args()
    with SessionLocal() as db:
        if args.run and not get_settings().meal_photo_delete_files:
            print("파일 삭제가 꺼져 있어 지우지 않았습니다(MEAL_PHOTO_DELETE_FILES).")
        elif args.run:
            done, failed = retry_pending(db, limit=args.limit)
            print(f"끝남 {done}개, 실패 {failed}개")
        left = db.scalar(select(func.count()).select_from(MealPhotoDeletion))
        print(f"남은 파일 {left}개")


if __name__ == "__main__":
    main()
