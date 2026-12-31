import threading
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from app.core.config import get_settings
from app.routers import admin as admin_router
from app.routers import admin_analytics as admin_analytics_router
from app.routers import site_admin as site_admin_router
from app.routers import auth as auth_router
from app.routers import chat as chat_router
from app.routers import emotion as emotion_router
from app.routers import exercise as exercise_router
from app.routers import inquiry as inquiry_router
from app.routers import meals as meals_router
from app.routers import health as health_router
from app.routers import motivation as motivation_router
from app.routers import points as points_router
from app.routers import reports as reports_router
from app.routers import rewards as rewards_router
from app.routers import sheet_sync as sheet_sync_router
from app.routers import sheet_sync_wearable as sheet_sync_wearable_router
from app.routers import survey as survey_router
from app.routers import telemetry as telemetry_router
from app.services.safety_alert import resend_missed

settings = get_settings()


@asynccontextmanager
async def lifespan(_: FastAPI):
    # 재시작 때문에 못 나간 위험 신호 알림을 뒤에서 다시 보낸다. 서버가 뜨는 것은 기다리지 않는다
    threading.Thread(target=resend_missed, name="safety-resend", daemon=True).start()
    yield


app = FastAPI(title="Cheddar API", version="0.1.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# 프로필 사진만 연다. uploads/meals 에는 AI 분석용 식단 사진 사본이 있어서
# /uploads 전체를 열면 S3 버킷을 비공개로 바꿔도 로그인 없이 받을 수 있다.
profile_path = Path(settings.upload_dir) / "profiles"
profile_path.mkdir(parents=True, exist_ok=True)
app.mount("/uploads/profiles", StaticFiles(directory=str(profile_path)), name="profiles")

app.include_router(auth_router.router)
app.include_router(meals_router.router)
app.include_router(exercise_router.router)
app.include_router(inquiry_router.router)
app.include_router(chat_router.router)
app.include_router(emotion_router.router)
app.include_router(points_router.router)
app.include_router(reports_router.router)
app.include_router(motivation_router.router)
app.include_router(health_router.router)
app.include_router(rewards_router.router)
app.include_router(survey_router.router)
app.include_router(telemetry_router.router)
app.include_router(admin_router.router)
app.include_router(admin_analytics_router.router)
app.include_router(site_admin_router.router)
app.include_router(sheet_sync_router.router)
app.include_router(sheet_sync_wearable_router.router)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
