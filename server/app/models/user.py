from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)

    # Kakao 고유 식별자 (string으로 저장 — Kakao id는 큰 정수).
    # 아이디/비밀번호 가입자는 카카오 ID가 없으므로 nullable.
    kakao_id: Mapped[str | None] = mapped_column(
        String(40), unique=True, index=True, nullable=True
    )

    # Sign in with Apple 고유 식별자(identity token 의 sub). 다른 가입자는 None.
    apple_sub: Mapped[str | None] = mapped_column(
        String(255), unique=True, index=True, nullable=True
    )
    # 탈퇴 시 Apple 토큰 revoke(App Store 5.1.1(v))에 쓰는 refresh token.
    # 서버에 Apple 키가 설정돼 있을 때만 채워진다.
    apple_refresh_token: Mapped[str | None] = mapped_column(
        String(512), nullable=True
    )

    # 카카오가 제공한 이메일(있을 때만). 아이디/비밀번호 가입자는 None.
    email: Mapped[str | None] = mapped_column(
        String(255), unique=True, index=True, nullable=True
    )

    # 로그인·화면 표시에 쓰는 아이디 (사용자가 설정에서 변경 가능)
    user_id: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    nickname: Mapped[str | None] = mapped_column(String(80), nullable=True)
    profile_image_path: Mapped[str | None] = mapped_column(String(255), nullable=True)

    # 아이디/비밀번호 가입자의 비밀번호 해시. 카카오 가입자는 None.
    password_hash: Mapped[str | None] = mapped_column(String(255), nullable=True)

    # --- 신체 정보 (회원가입 때 입력) --------------------------------------
    # 운동 소모 칼로리 계산(MET×체중×시간) 등에 쓰인다. 카카오 가입자는
    # 입력 단계가 없어 None 일 수 있고, 그 경우 기본 체중으로 폴백한다.
    age: Mapped[int | None] = mapped_column(Integer, nullable=True)
    height_cm: Mapped[float | None] = mapped_column(Float, nullable=True)
    weight_kg: Mapped[float | None] = mapped_column(Float, nullable=True)

    # --- 아이디 변경 제한 (첫 변경부터 30일간 최대 2회) ----------------------
    # 마지막으로 아이디를 바꾼 시각 (참고용)
    user_id_last_changed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # 현재 30일 제한 윈도우가 시작된 시각 (= 윈도우 내 첫 변경 시각)
    user_id_change_window_start: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # 현재 윈도우 안에서 아이디를 바꾼 횟수 (0~2)
    user_id_change_count: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )

    # --- 포인트/경험치 -----------------------------------------------------
    # 환자 1명마다 따로 쌓인다. 적립이 일어나면 둘이 '같은 값만큼' 함께 오른다.
    # xp: 누적 경험치. 레벨 판정 기준. 절대 줄지 않는다.
    # cp: 소비 가능한 포인트. 적립은 xp와 함께지만 이후 차감될 수 있다.
    xp: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    cp: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )

    # --- 관리자 여부 -------------------------------------------------------
    # 관리자 화면(frontend_admin) 접근 권한. 일반 회원은 False.
    # API 로는 못 바꾸게 막고, scripts/make_admin.py 로만 승격한다.
    is_admin: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )

    # --- 관리자 계정 종류 (기관 분리, app/core/scope.py) ---------------------
    # is_admin 이 True 인 계정에만 뜻이 있다.
    #   admin_site_code 가 있으면  → 기관 계정: 그 기관 회원만 본다
    #   없고 admin_role == 'super' → 슈퍼: 전부 + 기관 관리
    #   없고 admin_role == 'staff' → 기존 운영팀 (기본값)
    # API 로는 못 바꾸고 scripts/sites.py · make_admin.py 로만 바꾼다.
    admin_role: Mapped[str] = mapped_column(
        String(16), nullable=False, default="staff", server_default=text("'staff'")
    )
    admin_site_code: Mapped[str | None] = mapped_column(
        ForeignKey("sites.code"), nullable=True
    )

    @property
    def admin_kind(self) -> str:
        """관리자 계정 종류: 'site' | 'staff' | 'super' (is_admin 일 때만 뜻이 있다)."""
        if self.admin_site_code:
            return "site"
        return "super" if self.admin_role == "super" else "staff"

    # --- 설문(Survey) 트리거 상태 ------------------------------------------
    # onboarded: 회원가입 직후 온보딩 설문을 완료했는지. False 면 로그인 시
    #   /api/survey/next 가 onboarding 설문을 띄운다.
    # last_survey_at: 마지막으로 설문을 '완료'한 시각. 활성 스키마의
    #   trigger_interval_days 가 지나면 재설문(recurring)이 다시 뜬다.
    onboarded: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    last_survey_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    # --- 초대코드 ----------------------------------------------------------
    # 어떤 초대코드로 가입했는지. 코드에 그룹 라벨을 달아두면 참여자 분류에
    # 그대로 쓸 수 있다. 초대코드 도입 전에 가입한 계정은 NULL.
    invite_code_id: Mapped[int | None] = mapped_column(
        ForeignKey("invite_codes.id", ondelete="SET NULL"), nullable=True
    )

    # --- 회원탈퇴(익명화) -----------------------------------------------
    # 탈퇴 시 행을 지우지 않고 식별정보만 비운 뒤 이 시각을 찍는다
    # (식단·설문 기록은 연구 통계용으로 익명 상태로 남긴다).
    # None 이 아니면 탈퇴한 계정 → 로그인·랭킹에서 제외된다.
    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    # 외부 AI(OpenAI)로 데이터를 보내는 데 동의한 시각 (App Store 5.1.2(i)).
    # None 이면 미동의 → AI 분석·대화 엔드포인트가 403 AI_CONSENT_REQUIRED.
    ai_consent_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    # 마지막으로 접속한 기기 종류: "ios"(아이폰) | "android"(갤럭시 등) | "web".
    # 로그인된 요청이 올 때마다 값이 바뀌었으면 갱신한다(core/deps.py).
    # 이 컬럼이 생긴 뒤 한 번도 접속하지 않은 계정은 None.
    last_platform: Mapped[str | None] = mapped_column(String(16), nullable=True)

    # 최근 사용 시각 — 로그인된 요청이 오면 갱신한다(core/deps.py, 5분에 한 번만 저장).
    # 걸음·수면 자동 업로드(/api/health/*)는 '사용'으로 치지 않는다.
    # 컬럼 생기기 전 기록은 마이그레이션 0028 이 채팅·식단·화면 로그 등으로 채워 넣었다.
    last_active_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )

    @property
    def ai_consented(self) -> bool:
        return self.ai_consent_at is not None

    @property
    def has_password(self) -> bool:
        """아이디/비밀번호 계정이면 True, 카카오 전용 계정이면 False.

        프론트(설정 > 회원탈퇴)가 비밀번호 확인란을 띄울지 정하는 데 쓴다.
        해시 자체는 절대 밖으로 내보내지 않는다.
        """
        return self.password_hash is not None
