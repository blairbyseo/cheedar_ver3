# 기관 분리 (2026-12-23)

한 서비스(DB·서버 하나)를 여러 기관이 같이 쓰되, 관리자 화면에서 서로의 회원이 섞이지 않게 한다.
신세계병원 환자를 기존 참여자와 따로 관리하려고 넣었다. 마음일기 2.0 의 같은 기능을 옮긴 것이다.

분리 수준은 **화면·권한**이다. DB 와 서버는 하나다.

## 계정 종류

| 계정 | 회원 목록 | 메뉴 |
|---|---|---|
| 기관 계정 (site) | 그 기관 회원만. 다른 회원은 주소를 알아도 404 | 대시보드, 회원 관리, 건강 데이터, 위험 신호, 현금 보상 신청(보상 노출 스위치가 켜져 있을 때만), 문의하기 |
| 운영팀 (staff) | 기관 회원은 기본으로 숨김. "○○ 포함"을 체크하면 함께 봄 | 위 + 초대코드, 구글시트 |
| 슈퍼 (super) | 운영팀과 같음 | 위 + 기관 관리, 현금 보상 노출 스위치 |

- 기존 관리자 계정은 전부 운영팀이다 (마이그레이션 기본값). 보이는 범위가 전과 같다.
- 기관 계정의 제한은 **보안 경계**, 운영팀의 '기본 숨김'은 **화면 정리**다. 운영팀은 회원 주소를 직접 열면 본다.
- 기관 계정에게 닫아 둔 것: 회원 강제 탈퇴(되돌릴 수 없음), 초대코드, 구글시트 바로가기, 기관 관리, 현금 보상 노출 스위치.

## 회원이 기관에 붙는 방법

초대코드에 기관을 달아 둔다(`invite_codes.site_code`). 그 코드로 가입하면 가입과 같은 트랜잭션에서
`user_sites` 에 한 행이 생긴다. 행이 없으면 기관 없는(기존) 회원이다.
이미 가입한 회원은 슈퍼가 기관 관리 화면이나 `tag-user` 로 옮긴다.

## 코드 위치

| 무엇 | 어디 |
|---|---|
| 범위 판정 (유일한 곳) | `server/app/core/scope.py` |
| 기관 계정 허용 경로 목록 | `scope.py` 의 `SITE_OPEN` |
| 기관·소속 표 | `server/app/models/site.py`, 마이그레이션 `0038_sites` |
| 내 범위 조회·기관 관리 API | `server/app/routers/site_admin.py` |
| 가입 시 소속 붙이기 | `server/app/routers/auth.py` `_add_new_user` |
| 운영 명령 | `server/app/scripts/sites.py` |
| 전 라우트 순회 테스트 | `server/tests/test_site_scope.py` |
| 화면: 포함 체크·기관 표시 | `frontend_admin/src/sites/` |
| 화면: 기관 관리 | `frontend_admin/src/pages/SiteAdmin.jsx` |

### 새 관리자 엔드포인트를 만들 때

`/api/admin/*` 라우터에는 `site_gate` 가 걸려 있어, 새 경로는 기관 계정에게 **기본으로 닫혀 있다**(403).
기관 계정에게 열려면 `SITE_OPEN` 에 적고, 아래 셋 중 하나로 범위를 건다.

- 목록·집계: `scope: Scope = Depends(get_scope)` 를 받아 쿼리에 `scope.clause(회원 id 열)`
- 경로에 `{user_id}` 가 있음: `site_gate` 가 알아서 검사한다 (남의 회원이면 404)
- 다른 id 로 찾은 자원: 찾은 뒤 `scope.require(db, 자원.user_id)`

순회 테스트가 이것을 강제한다. 열어 놓고 범위를 안 걸면 테스트가 실패한다.

## 화면 밖 경로

| 경로 | 처리 |
|---|---|
| 구글시트 동기화 (`/api/sheet-sync`, 10분마다) | 기관 회원 제외 |
| 앱 안 XP 랭킹 (`/api/points/ranking`) | 같은 묶음끼리만 (같은 기관, 또는 기관 없는 회원끼리) |
| 운영팀 대시보드·분석·건강 현황 | 기본 제외, "포함" 체크 시 합산 |
| 회원 CSV 내보내기 | 화면 목록과 같은 범위 |
| 알림 메일 | 자살 위험 신호만 보낸다. 회원의 기관에 적어 둔 알림 메일(`sites.alert_emails`, 기관 관리 화면)로만 간다. 기관 없는 회원 것은 같은 화면의 '기관 없는 회원' 줄에 적은 주소(`app_settings`)로 간다. 비어 있으면 메일 없이 관리자 화면에만 남는다 |
| 채팅 맥락·주간 리포트·동기 점검 | 회원 본인 기록만 쓰므로 가를 것이 없다 |
| 레거시 가져오기 스크립트 (`import_legacy_*`) | 가르지 않음. 가져온 회원은 기관 없는 회원이 된다 |

## 이번에 넣지 않은 것

- 기관별 추가 설문 문항 (마음일기 안내서 4.4절). 병원에서 문구를 받으면 추가한다.

## 배포 순서

1. 마이그레이션 먼저: `docker exec cheddar-backend alembic upgrade head` (추가만 하는 변경이라 옛 서버 코드는 영향 없음)
2. 서버 → 관리자 화면 (앱은 바꿀 것이 없다)
3. 운영 데이터:

```bash
docker exec cheddar-backend python -m app.scripts.sites add-site ssg "신세계병원"
docker exec cheddar-backend python -m app.scripts.sites add-invite ssg --code <가입코드>
docker exec cheddar-backend python -m app.scripts.sites add-admin <병원 관리자 아이디> --site ssg
docker exec cheddar-backend python -m app.scripts.sites add-admin <슈퍼 아이디> --role super
docker exec cheddar-backend python -m app.scripts.sites list-sites
```

- 비밀번호는 `add-admin` 이 만들 때 한 번만 나온다. `--password-file <경로>` 를 주면 화면에 찍지 않고 파일에만 쓴다.
- 있는 계정을 바꾸려면 `set-admin <아이디> --site ssg` 또는 `--role super|staff`.
- 회원을 옮기려면 `tag-user <아이디> --site ssg` 또는 `--none`.

4. 확인: 병원 계정으로 로그인해 병원 환자만 보이는지, 기존 운영팀 계정의 회원 수가 배포 전과 같은지,
   병원 가입코드로 가입한 계정이 병원 계정 목록에 뜨는지.

열어 둔 관리자 화면 탭은 옛 화면을 그대로 쓴다. 배포 후 메뉴가 안 바뀌면 강력 새로고침한다.
