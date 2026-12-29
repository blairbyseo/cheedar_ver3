"""기관 분리(app/core/scope.py) — 관리자 계정 종류별 열람 범위 테스트.

가장 중요한 것은 맨 위의 **전 라우트 순회 테스트**다. /api/admin/* 의 모든 경로를
기관 계정으로 부르고, 경로의 id 는 '실제로 있는 남의 회원' 것으로 채운다.
허용 목록(SITE_OPEN)에 없는 경로가 403 이 아니거나, 열린 경로가 남의 자원에 404 가 아니면
실패한다. 새 엔드포인트를 만들면 이 테스트가 먼저 막는다.
"""
from datetime import date, datetime, timezone

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base, get_db
from app.core.deps import get_current_admin, get_current_user
from app.core.scope import SITE_OPEN
from app.main import app
from app.models.chat import ChatMessage, ChatRole
from app.models.daily_steps import DailySteps
from app.models.inquiry import Inquiry
from app.models.invite_code import InviteCode
from app.models.meal import Meal, MealType
from app.models.points import PointHistory
from app.models.reward import KIND_FINAL_LEVEL, RewardClaim, RewardClaimStatus
from app.models.reward_visibility import RewardVisibilityChange
from app.models.safety import RiskLevel, SafetyEvent
from app.models.site import Site, UserSite
from app.models.user import User

TODAY = date(2026, 12, 23)


class Ctx:
    """테스트용 DB 한 벌: 기관 2곳, 관리자 4종, 회원 3명(기관 없음·ssg·kdj)과 각자의 기록."""

    def __init__(self, session):
        s = self.s = session
        s.add_all([Site(code="ssg", name="신세계병원"), Site(code="kdj", name="김대진 교수님")])
        s.commit()
        self.ops = User(user_id="ops", password_hash="x", is_admin=True)
        self.boss = User(user_id="boss", password_hash="x", is_admin=True, admin_role="super")
        self.ssg_admin = User(user_id="ssg_admin", password_hash="x", is_admin=True, admin_site_code="ssg")
        self.kdj_admin = User(user_id="kdj_admin", password_hash="x", is_admin=True, admin_site_code="kdj")
        self.old = User(user_id="old1", password_hash="x", xp=100)
        self.ssg = User(user_id="ssg1", password_hash="x", xp=300)
        self.kdj = User(user_id="kdj1", password_hash="x", xp=200)
        s.add_all([self.ops, self.boss, self.ssg_admin, self.kdj_admin, self.old, self.ssg, self.kdj])
        s.commit()
        s.add_all([UserSite(user_id=self.ssg.id, site_code="ssg"), UserSite(user_id=self.kdj.id, site_code="kdj")])
        self.events, self.claims, self.inquiries = {}, {}, {}
        for u in (self.old, self.ssg, self.kdj):
            ev = SafetyEvent(user_id=u.id, risk_level=RiskLevel.HIGH, detected_category="survey_x")
            claim = RewardClaim(
                user_id=u.id, kind=KIND_FINAL_LEVEL, amount=20000, level_at_claim=4, xp_at_claim=u.xp,
            )
            inq = Inquiry(user_id=u.id, content=f"{u.user_id} 문의")
            s.add_all(
                [
                    ev, claim, inq,
                    Meal(user_id=u.id, meal_type=MealType.lunch, eaten_on=TODAY, menu=f"{u.user_id} 점심"),
                    ChatMessage(user_id=u.id, role=ChatRole.user, text=f"{u.user_id} 채팅"),
                    DailySteps(user_id=u.id, day=TODAY, steps=1000, source="phone_sensor"),
                    PointHistory(user_id=u.id, rule="meal", amount=10, label="식단", dedup_key=f"k{u.id}"),
                ]
            )
            self.events[u.user_id], self.claims[u.user_id], self.inquiries[u.user_id] = ev, claim, inq
        s.add(InviteCode(code="SSG123", label="신세계병원", site_code="ssg"))
        s.add(InviteCode(code="OPEN2026", label="일반"))
        s.commit()
        self.client = TestClient(app, raise_server_exceptions=False)

    def as_(self, account):
        app.dependency_overrides[get_current_admin] = lambda: account
        app.dependency_overrides[get_current_user] = lambda: account
        return self.client


@pytest.fixture
def ctx():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    # 설문 표는 postgres 전용(JSONB 기본값)이라 뺀다
    tables = [t for name, t in Base.metadata.tables.items() if not name.startswith("survey_")]
    Base.metadata.create_all(engine, tables=tables)
    with sessionmaker(bind=engine)() as session:
        app.dependency_overrides[get_db] = lambda: session
        try:
            yield Ctx(session)
        finally:
            app.dependency_overrides.clear()


def show_rewards(ctx):
    """현금 보상 노출 스위치를 켠다 — 기관 계정의 보상 신청 경로는 켜져 있을 때만 열린다."""
    ctx.s.add(RewardVisibilityChange(enabled=True, changed_by_login="boss"))
    ctx.s.commit()


def _admin_routes():
    for route in app.routes:
        if isinstance(route, APIRoute) and route.path.startswith("/api/admin"):
            for method in sorted(route.methods - {"HEAD", "OPTIONS"}):
                yield method, route.path


def _ids(c: Ctx, owner: str) -> dict:
    """경로의 {…} 자리에 넣을 값 — owner 회원의 것."""
    user = {"old1": c.old, "ssg1": c.ssg, "kdj1": c.kdj}[owner]
    return {
        "user_id": user.id,
        "member_id": user.id,
        "event_id": c.events[owner].id,
        "claim_id": c.claims[owner].id,
        "inquiry_id": c.inquiries[owner].id,
        "invite_id": 1,
        "code": "kdj",
    }


# 몸통이 필요한 요청에 넣을 값 (403/404 는 몸통 검증보다 먼저 나야 하지만, 그래도 유효한 값을 보낸다)
_BODIES = {
    "/api/admin/safety-events/{event_id}": {"status": "resolved"},
    "/api/admin/reward-claims/{claim_id}": {"status": "paid"},
    "/api/admin/inquiries/{inquiry_id}": {"is_resolved": True},
    "/api/admin/reward-visibility": {"enabled": True},
    "/api/admin/invite-codes": {"code": "NEWCODE1"},
    "/api/admin/invite-codes/{invite_id}": {"is_active": False},
    "/api/admin/sites": {"code": "new", "name": "새 기관"},
    "/api/admin/sites/{code}": {"name": "바꾼 이름"},
    "/api/admin/sites/members/{member_id}": {"site_code": "ssg"},
}


# -- 전 라우트 순회 -----------------------------------------------------------

@pytest.mark.parametrize("rewards_on", [False, True])
@pytest.mark.parametrize("foreign", ["kdj1", "old1"])  # 다른 기관 회원 / 기관 없는 회원
def test_site_account_every_admin_route_is_closed_or_scoped(ctx, foreign, rewards_on):
    if rewards_on:
        show_rewards(ctx)
    client = ctx.as_(ctx.ssg_admin)
    routes = list(_admin_routes())
    closed = [r for r in routes if r not in SITE_OPEN]
    assert len(closed) >= 9, "닫힌 경로가 너무 적다 — 순회가 실제로 돌았는지 확인"
    assert SITE_OPEN <= set(routes), f"허용 목록에 없는 경로가 적혀 있다: {SITE_OPEN - set(routes)}"

    ids = _ids(ctx, foreign)
    for method, path in routes:
        res = client.request(method, path.format(**ids), json=_BODIES.get(path))
        hidden = "/reward-claims" in path and not rewards_on
        if (method, path) not in SITE_OPEN or hidden:
            assert res.status_code == 403, f"{method} {path} → {res.status_code} (닫힌 경로는 403)"
        elif "{" in path:
            assert res.status_code == 404, f"{method} {path} → {res.status_code} (남의 자원은 404)"

    # 남의 자원이 바뀌지 않았다
    ctx.s.expire_all()
    assert ctx.events[foreign].is_resolved is False
    assert ctx.claims[foreign].status == RewardClaimStatus.PENDING
    assert ctx.inquiries[foreign].is_resolved is False
    assert ctx.s.get(User, ids["user_id"]).deleted_at is None


def test_every_site_open_route_declares_how_it_is_scoped():
    """열린 경로는 {user_id}(site_gate 가 검사)이거나 scope 를 받는 라우트여야 한다."""
    import inspect

    from app.core.scope import Scope

    for route in app.routes:
        if not isinstance(route, APIRoute):
            continue
        for method in route.methods:
            if (method, route.path) not in SITE_OPEN or route.path == "/api/admin/scope":
                continue
            takes_scope = any(
                p.annotation is Scope or p.annotation == "Scope"
                for p in inspect.signature(route.endpoint).parameters.values()
            )
            assert takes_scope or "{user_id}" in route.path, f"{method} {route.path} 가 범위를 걸지 않는다"


# -- 기관 계정 ---------------------------------------------------------------

def test_site_account_lists_only_its_members(ctx):
    show_rewards(ctx)
    client = ctx.as_(ctx.ssg_admin)

    users = client.get("/api/admin/users").json()
    assert [u["user_id"] for u in users["items"]] == ["ssg1"] and users["total"] == 1
    assert users["items"][0]["site_code"] is None  # 기관 계정에게는 기관 표시를 붙이지 않는다

    csv_text = client.get("/api/admin/users/export").text
    assert "ssg1" in csv_text and "kdj1" not in csv_text and "old1" not in csv_text

    assert [e["account_id"] for e in client.get("/api/admin/safety-events?status=all").json()] == ["ssg1"]
    claims = client.get("/api/admin/reward-claims").json()
    assert [c["user_login_id"] for c in claims["items"]] == ["ssg1"]
    assert claims["counts"]["pending"] == 1
    assert [i["account_id"] for i in client.get("/api/admin/inquiries?status=all").json()] == ["ssg1"]

    stats = client.get("/api/admin/stats/dashboard").json()
    assert stats["total_users"] == 1 and stats["total_chat_messages"] == 1
    assert stats["total_points_awarded"] == 10 and stats["unresolved_safety_count"] == 1
    assert stats["admin_count"] == 0

    overview = client.get("/api/admin/health/overview").json()
    assert [u["user_id"] for u in overview["users"]] == ["ssg1"]

    weekly = client.get(f"/api/admin/analytics/activity-weekly?from={TODAY}&to={TODAY}").json()
    assert weekly["items"][0]["users"] == 1 and weekly["items"][0]["records"] == 1


def test_site_account_cannot_widen_scope_with_sites_param(ctx):
    client = ctx.as_(ctx.ssg_admin)
    users = client.get("/api/admin/users?sites=kdj,ssg").json()
    assert [u["user_id"] for u in users["items"]] == ["ssg1"]
    assert client.get("/api/admin/users?q=kdj1").json()["total"] == 0  # 검색도 같은 범위


def test_site_account_own_member_detail_and_foreign_is_404_not_403(ctx):
    client = ctx.as_(ctx.ssg_admin)
    assert client.get(f"/api/admin/users/{ctx.ssg.id}").status_code == 200
    assert client.get(f"/api/admin/users/{ctx.ssg.id}/meals").json()[0]["menu"] == "ssg1 점심"
    for other in (ctx.kdj.id, ctx.old.id, 999999):  # 다른 기관 / 기관 없음 / 없는 회원 — 구분되지 않는다
        res = client.get(f"/api/admin/users/{other}")
        assert res.status_code == 404 and res.json() == {"detail": "User not found"}


def test_site_account_can_handle_its_own_events_claims_inquiries(ctx):
    show_rewards(ctx)
    client = ctx.as_(ctx.ssg_admin)
    assert client.patch(
        f"/api/admin/safety-events/{ctx.events['ssg1'].id}", json={"status": "resolved"}
    ).json()["is_resolved"] is True
    assert client.patch(
        f"/api/admin/reward-claims/{ctx.claims['ssg1'].id}", json={"status": "paid"}
    ).json()["status"] == "paid"
    assert client.patch(
        f"/api/admin/inquiries/{ctx.inquiries['ssg1'].id}", json={"is_resolved": True}
    ).json()["is_resolved"] is True


def test_scope_endpoint_per_kind(ctx):
    assert ctx.as_(ctx.ssg_admin).get("/api/admin/scope").json() == {
        "kind": "site", "site": {"code": "ssg", "name": "신세계병원"}, "sites": [],
        "show_reward_claims": False,
    }
    staff = ctx.as_(ctx.ops).get("/api/admin/scope").json()
    assert staff["kind"] == "staff" and staff["site"] is None
    assert {s["code"] for s in staff["sites"]} == {"ssg", "kdj"}
    assert ctx.as_(ctx.boss).get("/api/admin/scope").json()["kind"] == "super"


# -- 운영팀 (기본 숨김 + 포함) -------------------------------------------------

def test_staff_default_list_hides_site_members(ctx):
    client = ctx.as_(ctx.ops)
    ids = {u["user_id"] for u in client.get("/api/admin/users?page_size=100").json()["items"]}
    assert "old1" in ids and not ids & {"ssg1", "kdj1"}
    assert client.get("/api/admin/users?q=ssg1").json()["total"] == 0
    assert "ssg1" not in client.get("/api/admin/users/export").text
    assert [e["account_id"] for e in client.get("/api/admin/safety-events?status=all").json()] == ["old1"]
    assert client.get("/api/admin/reward-claims").json()["counts"]["pending"] == 1
    assert [i["account_id"] for i in client.get("/api/admin/inquiries?status=all").json()] == ["old1"]
    assert client.get("/api/admin/stats/dashboard").json()["total_chat_messages"] == 1
    assert [u["user_id"] for u in client.get("/api/admin/health/overview").json()["users"]] == ["old1"]


def test_staff_include_shows_chosen_sites_with_chip(ctx):
    client = ctx.as_(ctx.ops)
    items = client.get("/api/admin/users?sites=ssg&page_size=100").json()["items"]
    by_id = {u["user_id"]: u["site_code"] for u in items}
    assert by_id["ssg1"] == "ssg" and by_id["old1"] is None and "kdj1" not in by_id
    assert client.get("/api/admin/users?sites=ssg&q=ssg1").json()["total"] == 1  # 검색도 같은 범위
    both = client.get("/api/admin/users?sites=ssg,kdj&page_size=100").json()["items"]
    assert {"ssg1", "kdj1", "old1"} <= {u["user_id"] for u in both}
    events = client.get("/api/admin/safety-events?status=all&sites=ssg").json()
    assert {e["account_id"] for e in events} == {"old1", "ssg1"}
    assert client.get("/api/admin/stats/dashboard?sites=ssg,kdj").json()["total_chat_messages"] == 3


def test_staff_can_open_site_member_detail_directly(ctx):
    """운영팀의 '기본 숨김'은 화면 정리일 뿐 — 대상을 정해 부르면 본다."""
    client = ctx.as_(ctx.ops)
    detail = client.get(f"/api/admin/users/{ctx.ssg.id}").json()
    assert detail["user_id"] == "ssg1" and detail["site_code"] == "ssg"
    assert client.patch(
        f"/api/admin/safety-events/{ctx.events['ssg1'].id}", json={"status": "reviewing"}
    ).status_code == 200


# -- 슈퍼 전용 ---------------------------------------------------------------

def test_site_management_is_super_only(ctx):
    for account in (ctx.ops, ctx.ssg_admin):
        client = ctx.as_(account)
        assert client.get("/api/admin/sites").status_code == 403
        assert client.post("/api/admin/sites", json={"code": "x1", "name": "X"}).status_code == 403
        assert client.patch("/api/admin/sites/ssg", json={"name": "X"}).status_code == 403
        assert client.put(f"/api/admin/sites/members/{ctx.old.id}", json={"site_code": "ssg"}).status_code == 403
    assert ctx.s.get(UserSite, ctx.old.id) is None and ctx.s.get(Site, "x1") is None


def test_super_manages_sites_and_members(ctx):
    client = ctx.as_(ctx.boss)
    sites = {s["code"]: s for s in client.get("/api/admin/sites").json()}
    assert sites["ssg"]["member_count"] == 1
    assert sites["ssg"]["admin_accounts"] == ["ssg_admin"] and sites["ssg"]["invite_codes"] == ["SSG123"]

    assert client.post("/api/admin/sites", json={"code": " NEW_1 ", "name": "새 기관"}).json()["code"] == "new_1"
    assert client.post("/api/admin/sites", json={"code": "new_1", "name": "중복"}).status_code == 409
    assert client.post("/api/admin/sites", json={"code": "한글", "name": "X"}).status_code == 400
    assert client.patch("/api/admin/sites/ssg", json={"name": "신세계"}).json()["name"] == "신세계"

    # 알림 메일: 이름과 따로 바뀌고, 이상한 주소는 거절한다
    assert sites["ssg"]["alert_emails"] == []
    def set_mail(*emails):
        return client.patch("/api/admin/sites/ssg", json={"alert_emails": list(emails)})
    saved = set_mail(" a@h.kr", "b@h.kr", "a@h.kr ", "").json()
    assert saved["alert_emails"] == ["a@h.kr", "b@h.kr"] and saved["name"] == "신세계"
    for bad in ("주소아님", "a@h.kr,b@h.kr", "a@h", "a@h.kr\nBcc: x@h.kr"):
        assert set_mail(bad).status_code == 400
    assert client.patch("/api/admin/sites/ssg", json={"name": "신세계"}).json()["alert_emails"] == ["a@h.kr", "b@h.kr"]
    assert ctx.as_(ctx.ssg_admin).patch("/api/admin/sites/ssg", json={"alert_emails": []}).status_code == 403
    assert ctx.as_(ctx.boss).patch("/api/admin/sites/ssg", json={"alert_emails": []}).json()["alert_emails"] == []

    # 기관 없는 회원의 알림 메일 — 슈퍼만 보고 바꾼다
    before = client.get("/api/admin/no-site").json()
    assert before["member_count"] >= 1 and before["alert_emails"] == []
    put = lambda c, *emails: c.put("/api/admin/no-site/alert-emails", json={"alert_emails": list(emails)})  # noqa: E731
    assert put(client, "a@h.kr", " b@h.kr").json() == {**before, "alert_emails": ["a@h.kr", "b@h.kr"]}
    assert put(client, "주소아님").status_code == 400
    assert put(client).json()["alert_emails"] == []
    assert put(ctx.as_(ctx.ssg_admin), "x@h.kr").status_code == 403
    client = ctx.as_(ctx.boss)

    # 기관 없는 회원을 ssg 로 → 기관 계정 목록에 나타난다
    assert client.put(f"/api/admin/sites/members/{ctx.old.id}", json={"site_code": "ssg"}).json()["site_code"] == "ssg"
    seen = ctx.as_(ctx.ssg_admin).get("/api/admin/users").json()
    assert {u["user_id"] for u in seen["items"]} == {"ssg1", "old1"}
    # 다시 떼면 사라진다
    assert ctx.as_(ctx.boss).put(f"/api/admin/sites/members/{ctx.old.id}", json={"site_code": None}).json()["site_code"] is None
    assert ctx.as_(ctx.ssg_admin).get("/api/admin/users").json()["total"] == 1
    assert ctx.as_(ctx.boss).put(f"/api/admin/sites/members/{ctx.old.id}", json={"site_code": "nope"}).status_code == 400


def test_only_super_can_issue_site_invite_codes(ctx):
    assert ctx.as_(ctx.ops).post("/api/admin/invite-codes", json={"code": "KDJ777", "site_code": "kdj"}).status_code == 403
    assert ctx.as_(ctx.ops).post("/api/admin/invite-codes", json={"code": "PLAIN77"}).json()["site_code"] is None
    res = ctx.as_(ctx.boss).post("/api/admin/invite-codes", json={"code": "kdj777", "site_code": "KDJ"})
    assert res.status_code == 201 and res.json()["site_code"] == "kdj"
    assert ctx.as_(ctx.boss).post("/api/admin/invite-codes", json={"code": "ZZZ777", "site_code": "nope"}).status_code == 400


# -- 가입: 초대코드로 기관에 붙는다 ---------------------------------------------

def _signup(ctx, user_id, code):
    app.dependency_overrides.pop(get_current_user, None)
    return ctx.client.post("/api/auth/signup", json={"user_id": user_id, "password": "password123", "invite_code": code})


def test_signup_with_site_code_joins_that_site(ctx):
    assert _signup(ctx, "newssg", "  ssg123 ").status_code == 201  # 대소문자·공백 무시
    new = ctx.s.execute(select(User).where(User.user_id == "newssg")).scalar_one()
    assert ctx.s.get(UserSite, new.id).site_code == "ssg"
    seen = ctx.as_(ctx.ssg_admin).get("/api/admin/users").json()
    assert "newssg" in {u["user_id"] for u in seen["items"]}
    assert "newssg" not in {u["user_id"] for u in ctx.as_(ctx.ops).get("/api/admin/users?page_size=100").json()["items"]}


def test_signup_with_plain_code_has_no_site_and_wrong_code_is_rejected(ctx):
    assert _signup(ctx, "newplain", "open2026").status_code == 201
    new = ctx.s.execute(select(User).where(User.user_id == "newplain")).scalar_one()
    assert ctx.s.get(UserSite, new.id) is None
    assert _signup(ctx, "nobody", "SSG999").status_code == 403
    assert ctx.s.execute(select(User).where(User.user_id == "nobody")).first() is None


# -- 화면 밖 경로 --------------------------------------------------------------

def test_ranking_is_separated_by_site(ctx):
    def ranking(user):
        return [e["user_id"] for e in ctx.as_(user).get("/api/points/ranking").json()["top"]]

    assert ranking(ctx.ssg) == ["ssg1"]
    assert ranking(ctx.kdj) == ["kdj1"]
    old = ranking(ctx.old)
    assert "old1" in old and not set(old) & {"ssg1", "kdj1"}
    # 내 순위도 같은 묶음 안에서만 센다 (ssg1 의 XP 가 더 높지만 old1 의 순위를 밀지 않는다)
    me = ctx.as_(ctx.old).get("/api/points/ranking").json()["me"]
    assert me["rank"] == 1


def test_sheet_sync_leaves_out_site_members(ctx, monkeypatch):
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "sheet_sync_token", "t" * 40)
    headers = {"X-Sync-Token": "t" * 40}
    body = ctx.client.get("/api/sheet-sync", headers=headers).json()
    ids = {row[0] for row in body["participation"][1:]}
    assert "old1" in ids and not ids & {"ssg1", "kdj1"}
    assert all(row[0] not in ("ssg1", "kdj1") for row in body["health"][1:])
    nights = ctx.client.get("/api/sheet-sync/sleep-raw", headers=headers).json()["nights"]
    assert all(not n["key"].startswith(("ssg1|", "kdj1|")) for n in nights)


# -- 명령줄 도구 ---------------------------------------------------------------

def test_cli_reflects_site_and_role_arguments(ctx, monkeypatch, capsys, tmp_path):
    from contextlib import contextmanager

    from app.scripts import sites as cli

    @contextmanager
    def _session():
        yield ctx.s

    monkeypatch.setattr(cli, "SessionLocal", _session)

    assert cli.main(["add-site", "Abc", "새 병원"]) == 0
    assert ctx.s.get(Site, "abc").name == "새 병원"
    assert cli.main(["add-site", "abc", "중복"]) == 1

    pw = tmp_path / "pw.txt"
    assert cli.main(["add-admin", "abc_admin", "--site", "abc", "--password-file", str(pw)]) == 0
    acc = ctx.s.execute(select(User).where(User.user_id == "abc_admin")).scalar_one()
    assert acc.is_admin and acc.admin_site_code == "abc" and acc.admin_kind == "site"
    password = pw.read_text().split("\t")[1].strip()
    assert password and password not in capsys.readouterr().out  # 파일로 받으면 화면에 찍지 않는다

    assert cli.main(["add-admin", "root2", "--role", "super"]) == 0
    assert ctx.s.execute(select(User).where(User.user_id == "root2")).scalar_one().admin_kind == "super"

    assert cli.main(["set-admin", "ops", "--site", "ssg"]) == 0
    assert ctx.ops.admin_kind == "site" and ctx.ops.admin_site_code == "ssg"
    assert cli.main(["set-admin", "ops", "--role", "super"]) == 0
    assert ctx.ops.admin_kind == "super" and ctx.ops.admin_site_code is None
    assert cli.main(["set-admin", "ops", "--site", "nope"]) == 1

    assert cli.main(["tag-user", "old1", "--site", "abc"]) == 0
    assert ctx.s.get(UserSite, ctx.old.id).site_code == "abc"
    assert cli.main(["tag-user", "old1", "--none"]) == 0
    assert ctx.s.get(UserSite, ctx.old.id) is None

    assert cli.main(["add-invite", "abc", "--code", "abc-join"]) == 0
    invite = ctx.s.execute(select(InviteCode).where(InviteCode.code == "ABC-JOIN")).scalar_one()
    assert invite.site_code == "abc"
