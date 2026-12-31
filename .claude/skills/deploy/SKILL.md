---
name: deploy
description: Cheddar 프로덕션(api.cheddar-care.com) 배포 런북. EC2 백엔드 + S3/CloudFront 프론트 3종을 git pull → 빌드 → 배포 → 헬스체크 순으로 수행한다. 사용자가 "배포해", "deploy", "prod 올려", "cheddar 배포" 등을 요청할 때 사용. 기준 레포는 blairbyseo/cheedar_ver3, 작업 전 git pull 필수.
---

# Cheddar 배포 작업

⚠️ **기준 레포**: `https://github.com/blairbyseo/cheedar_ver3` (작업·배포 모두 `main`, 2026-12-31 사용자 결정), 로컬 `/Users/macbook/Desktop/연구실 프로젝트/cheedar_ver3`. 예전 `dbrua/Cheddar_Team_26` 기준은 폐기됐다(2026-12-31 사용자 결정). `cheedar_ver3_copy`에서는 배포하지 않는다.

⛔ **무엇을 하든 먼저 `git pull`** — 코드 수정·빌드·배포 전에 반드시 기준 레포를 최신으로 받는다(사용자 지시). pull 이 충돌하거나 실패하면 멈추고 사용자에게 보고한다.

아래 인프라 정보와 절차를 정확히 따른다.

## 인프라 정보

**Backend (EC2)**
- Host: `ubuntu@54.116.79.208` (인스턴스 `i-08904118c574d7a3d`, Name `CHEDDAR26`, region `ap-northeast-2`)
- SSH key: `~/.keys/cheddar/cheddar-key.pem`
- Repo path on EC2: `~/new_backend` (origin `blairbyseo/cheedar_ver3`, **브랜치 `main`**) — 2026-12-31 확인
- Compose 파일: `~/new_backend/server/docker-compose.prod.yml`
- Container: `cheddar_new_backend` (포트 8001), DB `cheddar_new_db` (docker-compose v1 — `docker-compose` 하이픈 필수)
- API public: `https://api.cheddar-care.com` (Nginx → 127.0.0.1:**8001**)
- ⚠️ `~/Cheddar_Team_26`·`cheddar_backend`(8000)·`cheddar_db`는 옛 서버다. 아직 떠 있지만 Nginx 가 보내지 않는다. 건드리지 않는다.

**Frontend (S3 + CloudFront)** — AWS 계정 `716643471145`

| 디렉토리 | S3 버킷 | CloudFront ID |
|---|---|---|
| `frontend/` (사용자 메인) | `cheddar-frontend` | `E1IEVWG4XAD4IZ` |
| `frontend_admin/` (관리자) | `cheddar-admin-frontend` | `E1HJ9YBU491NTG` |
| `frontend_admin_former/` (구 관리자) | `cheddar-former-frontend` | `E2WMIFNZJ0U14I` |

**Repo (로컬)**
- Path: `/Users/macbook/Desktop/연구실 프로젝트/cheedar_ver3`
- Origin: `https://github.com/blairbyseo/cheedar_ver3` (작업·배포 모두 `main`, 2026-12-31 사용자 결정)
- 폴더: 백엔드 `server/`(Dockerfile·docker-compose.yml), 사용자 프론트 = 레포 루트(`npm run build` → `dist/`), 관리자 `frontend_admin/`(→ `dist/`). `frontend_admin_former/`는 이 레포에 없다.

**작업·배포 브랜치는 `main`** — 서버는 `origin/main` 을 받는다. 서버 작업은 `main` 에서 시작한다(2026-12-31 사용자 결정). `app` 브랜치는 `main` 과 갈라져 있어(2026-12-31 기준 app 에만 14개) 거기 있는 변경은 `main` 에 합쳐야 배포된다.

**⚠️ 아직 확인 안 된 것**
- S3 버킷·CloudFront 매핑이 이 레포 프론트와 그대로인지.
- 홈 폴더의 `pre-deploy-YYYYMMDD.dump` 는 배포 전 DB 백업으로 보인다. 정확한 명령은 확인 전이다 — 백엔드 배포 전에 사용자에게 백업 방법을 묻는다.

## 함정 / 주의사항

1. **SSH key는 `BatchMode=yes` 쓰지 마라** — 이전에 `Connection reset by peer` 발생. 평범하게 `ssh -o ConnectTimeout=10 -o ServerAliveInterval=10 -o StrictHostKeyChecking=accept-new -i ~/.keys/cheddar/cheddar-key.pem ubuntu@54.116.79.208 '<cmd>'` 형태로.
2. **옛 EC2 IP `13.124.236.6`은 죽었다** — 현재 prod는 `54.116.79.208`. 옛 IP 절대 쓰지 마라.
3. **`docker-compose` 하이픈** — v1만 설치돼 있음. `docker compose`(v2 스페이스) 호출하면 `unknown command` 에러.
4. **SSH로 `docker logs` tail 같은 streaming 명령은 hang 가능** — 짧은 단일 명령만 SSH로 보내고, 필요하면 `--tail N` 옵션으로 한계 설정.
5. **CloudFront invalidation은 1~3분 소요** — 즉시 반영 안 됨. 사용자에게 강력새로고침(Cmd+Shift+R) 안내.

## 배포 절차

### 0. git pull (필수, 생략 금지)

```bash
cd "/Users/macbook/Desktop/연구실 프로젝트/cheedar_ver3" && git fetch origin && git checkout main && git pull origin main && git status -s && git log -1 --oneline
```

pull 실패·충돌이나 커밋 안 된 변경이 있으면 멈추고 보고.

### 0-1. 영향 범위 판단

```bash
cd "/Users/macbook/Desktop/연구실 프로젝트/cheedar_ver3" && git log --stat -10
```

마지막 배포 이후 변경 파일 보고:
- `server/` 변경 있음 → Backend 배포 필요
- 루트 `src/` 변경 있음 → 메인 frontend 배포 필요
- `frontend_admin/src/` 변경 있음 → Admin 배포 필요

해당 없으면 그 단계는 skip.

### 2. Backend 배포 (backend 변경 시)

EC2에 SSH로 git pull + docker rebuild. 한 번에 호출:

```bash
ssh -o ConnectTimeout=10 -o ServerAliveInterval=10 -o StrictHostKeyChecking=accept-new -i ~/.keys/cheddar/cheddar-key.pem ubuntu@54.116.79.208 'cd new_backend && git pull origin main 2>&1 | tail -10 && echo "---HEAD---" && git log -1 --oneline && cd server && echo "---REBUILD---" && docker-compose -f docker-compose.prod.yml up -d --build 2>&1 | tail -30 && echo "---STATUS---" && docker-compose -f docker-compose.prod.yml ps'
```

성공 기준:
- `git log -1` 출력이 로컬 `main` HEAD와 일치
- `docker-compose ps`에 `cheddar_new_backend` Up 상태

타임아웃은 5분으로 잡아라 (이미지 빌드 ~1분, pip install ~30초).

### 3. Frontend 빌드 (어느 frontend든 변경 시)

해당 디렉토리에서 빌드. 동시에 여러 개 빌드해도 됨:

```bash
cd "/Users/macbook/Desktop/연구실 프로젝트/cheedar_ver3" && npm run build
# 필요 시:
cd "/Users/macbook/Desktop/연구실 프로젝트/cheedar_ver3/frontend_admin" && npm run build
```

빌드 시간 ~3초. 결과는 각 디렉토리의 `dist/`에. 1MB 넘는 chunk 경고는 정상 (무시).

### 4. S3 sync + CloudFront invalidate

해당 frontend별로 한 줄씩 실행:

```bash
# 메인 frontend
cd "/Users/macbook/Desktop/연구실 프로젝트/cheedar_ver3" && \
  aws s3 sync dist/ s3://cheddar-frontend --delete && \
  aws cloudfront create-invalidation --distribution-id E1IEVWG4XAD4IZ --paths "/*"

# Admin frontend
cd "/Users/macbook/Desktop/연구실 프로젝트/cheedar_ver3/frontend_admin" && \
  aws s3 sync dist/ s3://cheddar-admin-frontend --delete && \
  aws cloudfront create-invalidation --distribution-id E1HJ9YBU491NTG --paths "/*"

```

성공 기준:
- `aws s3 sync` 출력에 `upload: ...` 라인 + (옛 파일이 있다면) `delete: ...`
- `create-invalidation` JSON 응답에 `"Status": "InProgress"` + Invalidation ID

### 5. 헬스체크

```bash
curl -s -o /dev/null -w "HTTP %{http_code} (%{time_total}s)\n" https://api.cheddar-care.com/docs
curl -s -o /dev/null -w "HTTP %{http_code} (%{time_total}s)\n" https://api.cheddar-care.com/
```

둘 다 HTTP 200이어야 통과. 5xx면 SSH로 들어가서 `docker logs cheddar_new_backend --tail 50` 확인.

### 6. 보고

사용자에게 표 형태로 보고:
- 배포된 커밋 SHA + 메시지
- Backend 상태 (skip 또는 deployed)
- 각 frontend 상태 (skip 또는 deployed + Invalidation ID)
- 헬스체크 결과 (HTTP 코드)
