"""현금 보상 노출 스위치 — 끔(기본)·켬·읽기 실패, 권한, 신청 거절, 규정 페이지.

DB 한 벌(기관·관리자·회원·기존 신청)은 test_site_scope 의 ctx 를 그대로 쓴다.
"""
from pathlib import Path

import pytest
from sqlalchemy import select

from app.main import app
from app.core.deps import get_current_user
from app.models.reward import RewardClaim, RewardClaimStatus
from app.models.reward_visibility import RewardVisibilityChange
from app.models.user import User
from tests.test_site_scope import ctx  # noqa: F401

SWITCH = "/api/admin/reward-visibility"
STATUS = "/api/rewards/final-level"
CLAIM = "/api/rewards/final-level/claim"
RULES = "/api/rewards/rules"
REPO = Path(__file__).resolve().parents[2]


@pytest.fixture
def achiever(ctx):  # noqa: F811
    """조건(Lv.4)을 달성했고 아직 신청하지 않은 회원."""
    user = User(user_id="lv4", password_hash="x", xp=700)
    ctx.s.add(user)
    ctx.s.commit()
    return user


def _set(ctx, enabled):  # noqa: F811
    res = ctx.as_(ctx.boss).put(SWITCH, json={"enabled": enabled})
    assert res.status_code == 200
    return res.json()


def _assert_hidden(ctx, user):  # noqa: F811
    client = ctx.as_(user)
    for path in (STATUS, RULES):
        res = client.get(path)
        assert res.status_code == 404 and res.json() == {"detail": "Not found"}
        assert res.headers["cache-control"] == "no-store"
    res = client.post(CLAIM)
    assert res.status_code == 409 and res.json() == {"detail": "reward_closed"}


def test_off_by_default_hides_everything_and_rejects_claims(ctx, achiever):  # noqa: F811
    _assert_hidden(ctx, achiever)
    assert ctx.s.scalar(select(RewardClaim).where(RewardClaim.user_id == achiever.id)) is None
    # 레벨·포인트는 그대로 나온다
    points = ctx.as_(achiever).get("/api/points/me")
    assert points.status_code == 200 and points.json()["level"] == 4


def test_on_restores_status_rules_and_claims(ctx, achiever):  # noqa: F811
    _set(ctx, True)
    client = ctx.as_(achiever)
    body = client.get(STATUS).json()
    assert body == {
        "enabled": True, "final_level": 4, "current_level": 4, "eligible": True,
        "reward_amount": 20000, "claim": None,
    }
    assert client.post(CLAIM).json()["status"] == "pending"
    assert client.post(CLAIM).json() == {"detail": "already_claimed"}
    app.dependency_overrides.pop(get_current_user)  # 규정은 로그인 없이도 열린다
    assert "20,000원" in ctx.client.get(RULES).json()["html"]


def test_turning_off_again_hides_but_keeps_claims_processable(ctx):  # noqa: F811
    _set(ctx, True)
    assert ctx.as_(ctx.old).get(STATUS).json()["claim"]["status"] == "pending"
    _set(ctx, False)
    _assert_hidden(ctx, ctx.old)

    claim = ctx.claims["old1"]
    staff = ctx.as_(ctx.ops)
    assert [c["id"] for c in staff.get("/api/admin/reward-claims").json()["items"]] == [claim.id]
    assert staff.patch(f"/api/admin/reward-claims/{claim.id}", json={"status": "paid"}).status_code == 200
    assert ctx.s.get(RewardClaim, claim.id).status == RewardClaimStatus.PAID


def test_unreadable_setting_counts_as_off(ctx, achiever):  # noqa: F811
    _set(ctx, True)
    RewardVisibilityChange.__table__.drop(ctx.s.get_bind())
    _assert_hidden(ctx, achiever)
    # 스위치 화면에는 '꺼짐'이라고 꾸미지 않고 오류로 알린다
    assert ctx.as_(ctx.boss).get(SWITCH).status_code == 500


def test_only_super_can_read_or_change(ctx, achiever):  # noqa: F811
    for account in (ctx.ops, ctx.ssg_admin, ctx.kdj_admin):
        client = ctx.as_(account)
        assert client.get(SWITCH).status_code == 403
        assert client.put(SWITCH, json={"enabled": True}).status_code == 403
    app.dependency_overrides.clear()
    from app.core.database import get_db

    app.dependency_overrides[get_db] = lambda: ctx.s
    assert ctx.client.put(SWITCH, json={"enabled": True}).status_code == 401  # 로그인 안 함
    app.dependency_overrides[get_current_user] = lambda: achiever  # 일반 회원
    assert ctx.client.put(SWITCH, json={"enabled": True}).status_code == 403
    assert ctx.s.scalar(select(RewardVisibilityChange)) is None


def test_site_accounts_see_claims_only_while_on(ctx):  # noqa: F811
    claims = "/api/admin/reward-claims"
    own = f"{claims}/{ctx.claims['ssg1'].id}"

    def check(open_):
        site = ctx.as_(ctx.ssg_admin)
        assert site.get("/api/admin/scope").json()["show_reward_claims"] is open_
        assert site.get(claims).status_code == (200 if open_ else 403)
        if not open_:
            assert site.patch(own, json={"status": "paid"}).status_code == 403
            assert ctx.s.get(RewardClaim, ctx.claims["ssg1"].id).status == RewardClaimStatus.PENDING
        for account in (ctx.ops, ctx.boss):  # 운영팀·슈퍼는 언제나 그대로
            client = ctx.as_(account)
            assert client.get("/api/admin/scope").json()["show_reward_claims"] is True
            assert client.get(claims).status_code == 200

    check(False)
    _set(ctx, True)
    check(True)
    _set(ctx, False)
    check(False)
    _set(ctx, True)
    RewardVisibilityChange.__table__.drop(ctx.s.get_bind())  # 읽기 실패
    check(False)


def test_history_records_who_and_what(ctx):  # noqa: F811
    assert ctx.as_(ctx.boss).get(SWITCH).json() == {"enabled": False, "history": []}
    _set(ctx, False)  # 이미 꺼짐 — 이력에 남기지 않는다
    _set(ctx, True)
    _set(ctx, True)
    body = _set(ctx, False)
    assert body["enabled"] is False
    assert [(h["enabled"], h["changed_by_login"]) for h in body["history"]] == [(False, "boss"), (True, "boss")]
    assert all(h["changed_at"] for h in body["history"])
    assert ctx.as_(ctx.boss).put(SWITCH, json={}).status_code == 422


def test_static_files_do_not_contain_rules():
    """웹 서버(S3)가 그대로 내주는 파일에 본문이 있으면 스위치로 숨길 수 없다."""
    shell = (REPO / "public" / "reward-rules.html").read_text(encoding="utf-8")
    for word in ("20,000", "현금", "보상", "챌린지", "Lv.4"):
        assert word not in shell
