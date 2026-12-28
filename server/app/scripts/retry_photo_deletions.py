"""지우다 실패해 남은 식단 사진 파일을 다시 지운다.

파일 삭제가 실패하면 meal_photo_deletions 에 남는다. 다음 식단 삭제 때 몇 개씩 저절로
다시 시도하지만, 한꺼번에 처리하려면 이 스크립트를 돌린다.

    docker exec <컨테이너> python -m app.scripts.retry_photo_deletions           # 남은 개수만
    docker exec <컨테이너> python -m app.scripts.retry_photo_deletions --run     # 실제로 다시 시도

MEAL_PHOTO_DELETE_FILES 가 꺼져 있으면(기본) 탈퇴한 회원의 사진만 지운다.
연구용으로 남겨 둔 사진, 주인을 모르는 사진, 목록에 없는 파일은 건드리지 않는다.
"""
import argparse

from app.core.config import get_settings
from app.core.database import SessionLocal
from app.services.meal_photos import pending_counts, retry_pending


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--run", action="store_true", help="실제로 다시 시도한다")
    parser.add_argument("--limit", type=int, default=500)
    args = parser.parse_args()
    with SessionLocal() as db:
        if args.run:
            if get_settings().meal_photo_delete_files:
                print("주의: MEAL_PHOTO_DELETE_FILES 가 켜져 있어 남겨 둔 사진도 지웁니다.")
            done, failed = retry_pending(db, limit=args.limit)
            print(f"끝남 {done}개, 실패 {failed}개")
        withdrawn, kept, unknown = pending_counts(db)
        print(f"탈퇴한 회원의 못 지운 사진 {withdrawn}개")
        print(f"탈퇴하지 않은 회원의 남겨 둔 사진 {kept}개, 주인을 모르는 사진 {unknown}개")


if __name__ == "__main__":
    main()
