from functools import lru_cache

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # --- Database ----------------------------------------------------------
    # Accepts either `postgresql://...` or `postgresql+psycopg://...`.
    # We normalize to psycopg3 driver via field_validator below.
    database_url: str = Field(
        default="postgresql+psycopg://cheddar:cheddar_dev@localhost:5432/cheddar"
    )

    # --- App / auth --------------------------------------------------------
    secret_key: str = Field(default="dev-secret-change-me")
    access_token_expire_minutes: int = 60 * 24 * 30  # 30일 — 쓰는 동안엔 deps 에서 자동 연장

    # Cookie used to store the JWT on the browser
    auth_cookie_name: str = "cheddar_auth"
    # In prod (https) we want Secure cookies; locally we don't.
    cookie_secure: bool = False
    cookie_samesite: str = "lax"  # 'lax' | 'strict' | 'none'

    # --- CORS --------------------------------------------------------------
    # Real .env uses CORS_ALLOW_ORIGINS — accept either name.
    cors_allow_origins: str = Field(
        # 5173: 사용자 프론트(Vite), 3000: 카카오 redirect, 3001: 관리자 프론트
        default="http://localhost:5173,http://localhost:3000,http://localhost:3001",
        validation_alias="CORS_ALLOW_ORIGINS",
    )

    @field_validator("cors_allow_origins", mode="before")
    @classmethod
    def _strip_duplicate_prefix(cls, v: str) -> str:
        # Tolerate the historical typo: `CORS_ALLOW_ORIGINS=CORS_ALLOW_ORIGINS=...`
        if isinstance(v, str) and v.lower().startswith("cors_allow_origins="):
            return v.split("=", 1)[1]
        return v

    # --- Uploads -----------------------------------------------------------
    upload_dir: str = "./uploads"   # 로컬 임시 저장 (S3 업로드 실패 시 fallback 용도)
    max_upload_mb: int = 10
    # 식단 사진을 저장·분석하기 전에 줄일 긴 변 길이(px). 0 이면 줄이지 않는다.
    meal_image_max_side: int = 1024
    # 사진 출처(source)를 안 보내는 예전 앱의 식단 사진도 '직접 찍은 사진인지' 검사할지.
    # 켜면 예전 앱에서 촬영 정보 없는 사진이 모두 막힌다 — 예전 앱이 거의 사라진 뒤에 켠다.
    meal_photo_check_unknown_source: bool = False
    # 직접 찍은 사진이 아니면(스크린샷·받은 사진) 식단 사진을 막을지.
    # 2026-12-04 사용자 결정: 임시로 막지 않고 판정 결과만 meal_analysis_logs 에 남긴다.
    # 다시 막으려면 True (.env 의 MEAL_PHOTO_BLOCK_NOT_OWN=true) — 앱은 서버의 422 를 그대로 안내한다.
    meal_photo_block_not_own: bool = False

    # --- Exercise ----------------------------------------------------------
    # 운동 소모 칼로리 계산(MET×체중×시간)용 기본 체중(kg). 회원가입 때 체중을
    # 입력하지 않은 사용자(예: 카카오 가입자)에게 폴백으로 쓰인다.
    default_weight_kg: float = 70.0

    # --- 현금 보상 (목표 레벨 도달) -----------------------------------------
    # 자격 = '현재 레벨 >= final_level'. 레벨은 XP 로만 오른다(services/points).
    # 실제 판정 로직은 services/rewards.py, 관리자가 확인 후 수동 지급한다
    # (CP 와 무관한 별도 1회성 상금).
    #   final_level               : 보상 목표 레벨. '2주쯤 꾸준히 기록하면
    #                               도달하는 레벨'을 기준으로 잡는다. 레벨 누적
    #                               XP(points.py: Lv.4=600XP)와 2주치 적립량을
    #                               맞춰 4로 둔다(빡세게 가려면 5).
    #   final_level_reward_amount : 지급 현금(원). 표시·기록용 스냅샷 값.
    final_level: int = 4
    final_level_reward_amount: int = 20000

    # --- AWS / S3 ----------------------------------------------------------
    # boto3 가 AWS 자격증명을 찾는 우선순위:
    #   1) .env 또는 환경변수 (AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY)
    #   2) ~/.aws/credentials  (aws configure 로 만든 파일)
    #   3) EC2 / ECS IAM Role
    # 로컬 개발에선 2번(aws configure)이면 충분하므로 키는 None 으로 둠.
    aws_region: str = "ap-northeast-2"
    s3_bucket: str = "cheddar-0519"
    # 식단 사진 주소의 유효 시간. 서버는 같은 사진에 reuse 초 동안 같은 주소를 주므로
    # 받은 주소에 남은 시간은 (ttl - reuse) ~ ttl 이다. 기본 60~90분.
    meal_photo_url_ttl_seconds: int = Field(default=5400, ge=60, le=43200)
    meal_photo_url_reuse_seconds: int = Field(default=1800, ge=1)
    # 식단을 지우거나 사진을 바꿀 때 사진 파일(S3 + 서버 사본)도 지울지. 끄면 파일은 그대로 두고
    # meal_photo_deletions 에 적기만 한다(재시도 명령도 탈퇴한 회원 것만 지운다). 켜면 쌓인 것부터 지워진다.
    # 2026-12-28 결정: 지운 식단의 사진은 연구용으로 남긴다 → 끔을 유지한다.
    # 회원이 탈퇴하면 이 설정과 상관없이 남겨 둔 것까지 모두 지운다.
    meal_photo_delete_files: bool = False
    # 옛 체다 서버에서 옮겨 온 식단 사진이 든 버킷(쉼표 구분). 여기 적은 버킷의 사진도 서명해서 준다.
    # 서버 계정에 그 버킷의 s3:GetObject 권한을 준 뒤에만 적는다 — 없으면 사진이 안 열린다.
    # 이 버킷의 파일은 지우지 않는다.
    s3_legacy_photo_buckets: str = ""
    aws_access_key_id: str | None = None
    aws_secret_access_key: str | None = None

    # --- Kakao OAuth -------------------------------------------------------
    kakao_rest_api_key: str | None = None
    kakao_client_secret: str | None = None
    kakao_redirect_uri: str = "http://localhost:3000/oauth/kakao/callback"

    # --- Sign in with Apple -------------------------------------------------
    # apple_client_id: iOS 앱 번들 ID. identity token 의 aud 와 일치해야 한다.
    # 아래 세 값은 탈퇴 시 Apple 토큰 revoke(App Store 5.1.1(v))에 쓴다.
    # Apple Developer → Keys 에서 'Sign in with Apple' 키(.p8)를 만들어 채운다.
    # 비어 있으면 로그인은 되지만 refresh token 을 받지 않고 revoke 도 건너뛴다.
    apple_client_id: str = "com.cheddar.care"
    apple_team_id: str | None = None
    apple_key_id: str | None = None
    apple_private_key: str | None = None  # .p8 내용. 한 줄로 넣을 땐 줄바꿈을 \n 으로

    # --- 구글시트 자동 동기화 (/api/sheet-sync) --------------------------------
    # 구글시트 Apps Script 가 X-Sync-Token 헤더로 이 값을 보내야 데이터를 준다.
    # 비어 있으면 동기화 주소 자체가 꺼진다(404). 32자 이상 무작위 값으로.
    sheet_sync_token: str | None = None
    # 관리자 사이드바 '구글시트 연결' 버튼 주소. 레포·관리자 번들이 공개라 코드에 넣지 않고
    # 여기(.env)에만 두고, 관리자 로그인 후 /api/admin/links 로만 내려준다.
    google_sheet_url: str | None = None

    # --- OpenAI ------------------------------------------------------------
    openai_api_key: str | None = None
    openai_model: str = "gpt-6-luna"

    # 식단 사진 분석용 vision 모델. 기본은 openai_model 과 동일 계열.
    #   openai_vision_model          : 1차 분석 모델(사진 인식).
    #   openai_flagship_vision_model : 1차가 음식을 0개 인식했을 때 1회 재시도할
    #                                  상위 모델. 비우면 재시도하지 않는다.
    openai_vision_model: str = "gpt-6-luna"
    openai_flagship_vision_model: str = "gpt-5.4"

    # 대화 위험 채점(services/chat_safety.py) 모델. 바꾸면 위험한 말을 놓치지 않는지 다시 시험한다.
    chat_safety_model: str = "gpt-6-luna"

    # --- 위험 신호 알림 메일 (services/safety_alert.py) ------------------------
    # 셋 중 하나라도 비어 있으면 메일은 나가지 않고 관리자 화면에만 남는다.
    # 기본 수신자, 쉼표 구분. 기관 회원 알림은 기관 관리 화면에 적은 주소로 가고, 거기가 비었을 때만 여기로 온다
    safety_alert_emails: str = ""
    gmail_smtp_user: str | None = None
    gmail_smtp_password: str | None = None  # Gmail 앱 비밀번호
    admin_url: str = "https://admin.cheddar-care.com"

    @property
    def safety_alert_recipients(self) -> list[str]:
        return [e.strip() for e in self.safety_alert_emails.split(",") if e.strip()]

    # When true, /api/meals/analyze returns a fixed mock instead of calling OpenAI.
    ai_mock_mode: bool = False

    # When true, /api/auth/dev-login endpoint is enabled — bypasses Kakao for
    # local testing. Must be False in production.
    allow_dev_login: bool = False

    @model_validator(mode="after")
    def _photo_url_times(self) -> "Settings":
        if self.meal_photo_url_reuse_seconds >= self.meal_photo_url_ttl_seconds:
            raise ValueError("MEAL_PHOTO_URL_REUSE_SECONDS 는 TTL 보다 짧아야 합니다.")
        return self

    @property
    def legacy_photo_buckets(self) -> frozenset[str]:
        return frozenset(b.strip() for b in self.s3_legacy_photo_buckets.split(",") if b.strip())

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_allow_origins.split(",") if o.strip()]

    @property
    def normalized_database_url(self) -> str:
        """SQLAlchemy URL using the psycopg3 driver."""
        url = self.database_url
        if url.startswith("postgresql://"):
            return "postgresql+psycopg://" + url[len("postgresql://"):]
        return url


@lru_cache
def get_settings() -> Settings:
    return Settings()
