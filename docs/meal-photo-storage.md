# 식단 사진 저장소 (비공개 S3)

버킷 `cheddar-0519` 에는 이용자의 식단 사진이 있다. **공개 읽기 정책을 다시 적용하지 않는다.**
예전에 저장소에 있던 `bucket-policy.json`·`new.json`(누구나 읽기)은 그래서 지웠다.

## 동작

- DB(`meals.image_path`)에는 서명 없는 원래 주소만 저장한다.
- API 응답(`MealOut`, `AIAnalysisResult`)이 나갈 때 60~90분짜리 서명된 주소로 바뀐다. 라우트가 본인·관리자 권한을 먼저 확인한다.
- 앱이 돌려보낸 주소는 서명을 떼고, 본인이 올린 사진일 때만 저장한다(아니면 400).
- 식단 삭제·사진 교체 때 지울 파일을 `meal_photo_deletions` 에 적는다. **실제로 지울지는 `MEAL_PHOTO_DELETE_FILES` 가 정한다.**
  - 끔(기본, 2026-12-28~): 파일을 연구용으로 S3 와 서버에 그대로 남긴다. 재시도 명령도 지우지 않는다.
  - 켬: 바로 지운다. 다른 식단이 쓰면 남긴다. 실패하면 목록에 남아 다음 삭제 때 다시 시도한다.
    꺼져 있는 동안 쌓인 것은 다음 식단 삭제 때 3개씩, 또는 `python -m app.scripts.retry_photo_deletions --run` 으로 한꺼번에 지운다.
- **회원이 탈퇴하면 이 설정과 상관없이 그 회원의 사진을 모두 지운다.** 식단에 붙은 사진과, 전에 지우거나 바꿔서 남겨 둔 사진
  (`meal_photo_deletions.user_id`)이 대상이다. 탈퇴하지 않은 다른 회원이 쓰거나 그 회원 몫으로 남겨 둔 파일은 남긴다.
  실패하면 목록에 남아 다음 식단 삭제 때 조금씩, 또는 `python -m app.scripts.retry_photo_deletions --run` 으로 다시 지운다.
- 코드: `server/app/services/meal_photos.py`, 시험: `server/tests/test_meal_photo_access.py`

서버 계정에 필요한 권한: `arn:aws:s3:::cheddar-0519/meals/*` 의 `s3:PutObject`, `s3:GetObject`, `s3:DeleteObject`.

## 비공개로 바꾸기 — 새 서버를 배포하고 사진이 뜨는지 확인한 뒤에만

```bash
B=cheddar-0519
# 0) 지금 설정 보관 (저장소 밖에)
aws s3api get-bucket-policy --bucket $B --query Policy --output text > ~/cheddar-0519-policy-backup.json
aws s3api get-public-access-block --bucket $B        # 없다는 오류가 나면 그것도 기록
# 1) 공개 차단을 켠다. 정책이 남아 있어도 로그인 없는 읽기가 막힌다 (되돌리기 쉬운 단계)
aws s3api put-public-access-block --bucket $B --public-access-block-configuration \
  BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true
# 2) 시험 계정의 가짜 사진으로 확인: 앱·관리자 화면은 보이고, 주소에서 ? 뒤를 지우면 403
# 3) 하루쯤 문제가 없으면 공개 정책을 지운다 (보관본에 PublicReadGetObject 말고 다른 항목이 없는지 먼저 확인)
aws s3api delete-bucket-policy --bucket $B
```

되돌리기: 1)만 했다면 `aws s3api delete-public-access-block --bucket $B`.
3)까지 했다면 이어서 `aws s3api put-bucket-policy --bucket $B --policy file://$HOME/cheddar-0519-policy-backup.json`.

## 옛 서버의 버킷

2026년 6월에 옮겨 온 식단은 다른 버킷 `cheddar-diet-uploads` 를 가리킬 수 있다. 그 사진은 예전 주소 그대로 내준다.
그 버킷도 닫으려면 서버 계정에 `s3:GetObject` 를 준 뒤 `S3_LEGACY_PHOTO_BUCKETS=cheddar-diet-uploads` 를 넣는다.
옛 서버의 AI 분석은 공개 주소로 사진을 읽으므로, 옛 서버를 쓰는 동안 닫으면 그쪽 분석이 깨진다.
이 버킷의 파일은 새 서버가 지우지 않는다.

## 서버를 옛 코드로 되돌릴 때

옛 코드에는 `0039_meal_photo_deletions` 가 없어 부팅이 실패한다. 새 컨테이너에서 먼저
`alembic downgrade 0038_sites` 를 하고(못 지운 파일 목록이 사라지므로 개수를 먼저 확인) 옛 코드로 바꾼다.
버킷이 비공개면 옛 코드에서는 사진이 안 보이므로 버킷부터 되돌린다.
