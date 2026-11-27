"""Production plan for staff: granted by the GM (any level) or a supervisor with Staff access (up
to its own level, no cascade), default Off, the plan endpoints without `production.view`, the
production alerts, and the completed alert's button for someone who can't open batches."""

import uuid

import pytest
from sqlalchemy import select

from app.bot import notify
from app.bot.runtime import TelegramRuntime
from app.bot.setup import create_bot, create_dispatcher
from app.config import get_settings
from app.main import app
from app.models import Language, Notification, Role, UserPermission
from app.permissions import registry
from app.services import notification_service as ns
from tests.conftest import assert_error, auth
from tests.telegram_fakes import RecordingSession
from tests.test_notifications import MINI_APP
from tests.test_production import Api, ok, standardize_body
from tests.test_production_plan import Plans, _as_batch

PLAN_CODES = {"production_plan.view", "production_plan.manage"}


@pytest.fixture
async def gm(make_user):
    return await make_user(Role.GENERAL_MANAGER, telegram_user_id=1001)


@pytest.fixture
def api(client, gm) -> Api:
    return Api(client, gm)


@pytest.fixture
async def supplier(client, gm) -> dict:
    return ok(await client.post("/suppliers", json={"name": "Sokha Farm"}, headers=auth(gm)), 201)


@pytest.fixture
def webhook_bot(monkeypatch):
    """BOT_MODE=webhook with a recording bot on app.state (as in test_notifications)."""
    tg = RecordingSession()
    monkeypatch.setattr(get_settings(), "bot_mode", "webhook")
    monkeypatch.setattr(get_settings(), "mini_app_url", MINI_APP)
    app.state.telegram = TelegramRuntime(
        bot=create_bot(session=tg), dp=create_dispatcher(), secret="s"
    )
    yield tg
    app.state.telegram = None


def _set(client, actor, target, level: str):
    return client.put(
        f"/users/{target.id}/features/production_plan", json={"level": level}, headers=auth(actor)
    )


async def _level(client, actor, target) -> dict:
    r = await client.get(f"/users/{target.id}/features", headers=auth(actor))
    features = {f["code"]: f for m in r.json()["menus"] for f in m["features"]}
    return features["production_plan"]


async def _stored(session, user) -> set[str]:
    return set(
        await session.scalars(
            select(UserPermission.permission_code).where(
                UserPermission.user_id == user.id,
                UserPermission.permission_code.in_(PLAN_CODES),
            )
        )
    )


# --- Registry and defaults -----------------------------------------------------------------------


def test_registry() -> None:
    feature = registry.FEATURES_BY_CODE["production_plan"]
    assert Role.STAFF in feature.applies_to
    for code in PLAN_CODES:
        perm = next(p for p in registry.PERMISSIONS if p.code == code)
        assert Role.STAFF in perm.assignable_to
    assert not PLAN_CODES & registry.DEFAULT_PERMISSIONS[Role.STAFF]
    registry.validate_features()


async def test_new_staff_get_nothing(client, session, gm) -> None:
    body = {"role": "staff", "full_name": "Dara", "telegram_username": "dara_s", "position": "x"}
    staff = ok(await client.post("/users", json=body, headers=auth(gm)), 201)
    r = await client.get(f"/users/{staff['id']}/features", headers=auth(gm))
    plan = next(
        f for m in r.json()["menus"] for f in m["features"] if f["code"] == "production_plan"
    )
    assert plan["current_level"] == "off"
    rows = await session.scalars(
        select(UserPermission.permission_code).where(
            UserPermission.permission_code.in_(PLAN_CODES),
            UserPermission.user_id == staff["id"],
        )
    )
    assert list(rows) == []


async def test_role_change_to_staff(client, session, gm, make_user) -> None:
    sup = await make_user(Role.SUPERVISOR)
    assert (await _set(client, gm, sup, "full")).status_code == 200
    r = await client.post(
        f"/users/{sup.id}/role", json={"role": "staff", "position": "Cook"}, headers=auth(gm)
    )
    assert r.status_code == 200, r.text
    assert await _stored(session, sup) == set()


# --- Granting ------------------------------------------------------------------------------------


async def test_gm_view_then_full(client, gm, make_user, api, supplier) -> None:
    staff = await make_user(Role.STAFF)
    plans = Plans(client, staff)
    batch = await api.step2(supplier, plan=False)
    assert_error(await plans.list(), 403, "MISSING_PERMISSION")
    assert_error(await plans.get(batch), 403, "MISSING_PERMISSION")

    assert (await _set(client, gm, staff, "view")).status_code == 200
    assert ok(await plans.list())["total"] == 1
    assert ok(await plans.get(batch))["plan"]["status"] == "pending"
    assert_error(await plans.patch(batch, expected_big=1), 403, "MISSING_PERMISSION")
    assert_error(await plans.confirm(batch), 403, "MISSING_PERMISSION")

    assert (await _set(client, gm, staff, "full")).status_code == 200
    detail = ok(await plans.patch(batch, expected_big=7, expected_small=5, note="Big day"))
    assert ok(await plans.confirm(_as_batch(detail)))["plan"]["status"] == "confirmed"

    assert (await _set(client, gm, staff, "off")).status_code == 200
    assert_error(await plans.list(), 403, "MISSING_PERMISSION")


async def test_no_production_view_needed(client, gm, make_user, api, supplier) -> None:
    """The plan endpoints carry everything step 2 gives the plan; no batch access needed."""
    staff = await make_user(Role.STAFF)
    assert (await _set(client, gm, staff, "full")).status_code == 200
    batch = await api.step2(supplier, plan=False)
    assert_error(
        await client.get(f"/production/{batch['id']}", headers=auth(staff)),
        403,
        "MISSING_PERMISSION",
    )
    plans = Plans(client, staff)
    detail = ok(await plans.get(batch))
    produced = detail["produced"]
    assert produced["status"] == "finished"
    assert produced["wings_count"] == 20 and produced["thighs_count"] == 20
    item = ok(await plans.list())["items"][0]
    assert (item["wings_count"], item["thighs_count"]) == (20, 20)
    # The piece rule is checked against step 2's counts.
    r = await plans.patch(batch, expected_big=11, expected_small=0)
    assert_error(r, 422, "PRODUCTION_PLAN_EXCEEDS_OUTPUT")
    detail = ok(await plans.patch(batch, expected_big=7, expected_small=5))
    assert ok(await plans.confirm(_as_batch(detail)))["plan"]["status"] == "confirmed"


@pytest.mark.parametrize(
    ("own", "allowed"),
    [("off", {"off"}), ("view", {"off", "view"}), ("full", {"off", "view", "full"})],
)
async def test_supervisor_cap(client, gm, make_user, own, allowed) -> None:
    sup = await make_user(Role.SUPERVISOR)  # Staff access Full by default
    staff = await make_user(Role.STAFF)
    if own != "off":
        assert (await _set(client, gm, sup, own)).status_code == 200
    feature = await _level(client, sup, staff)
    assert {lv["level"] for lv in feature["levels"] if lv["allowed"]} == allowed
    for level in ("view", "full"):
        r = await _set(client, sup, staff, level)
        if level in allowed:
            assert r.status_code == 200, r.text
        else:
            assert_error(r, 403, "PERMISSION_NOT_HELD")
            assert r.json()["error"]["details"] == {"feature": "production_plan", "level": level}


async def test_supervisor_scope(client, gm, make_user) -> None:
    sup = await make_user(Role.SUPERVISOR)
    other = await make_user(Role.SUPERVISOR)
    assert (await _set(client, gm, sup, "full")).status_code == 200
    assert_error(await _set(client, sup, other, "view"), 403, "FORBIDDEN_SCOPE")
    assert_error(await _set(client, sup, gm, "view"), 403, "FORBIDDEN_SCOPE")


async def test_no_cascade(client, session, gm, make_user) -> None:
    sup = await make_user(Role.SUPERVISOR)
    staff = await make_user(Role.STAFF)
    assert (await _set(client, gm, sup, "full")).status_code == 200
    assert (await _set(client, sup, staff, "full")).status_code == 200
    assert (await _set(client, gm, sup, "view")).status_code == 200
    assert (await _level(client, gm, staff))["current_level"] == "full"
    # It can lower it, but not raise it back.
    assert (await _set(client, sup, staff, "view")).status_code == 200
    assert_error(await _set(client, sup, staff, "full"), 403, "PERMISSION_NOT_HELD")
    assert await _stored(session, staff) == {"production_plan.view"}


# --- Alerts --------------------------------------------------------------------------------------


async def test_alert_recipients(client, session, gm, make_user, api, supplier) -> None:
    viewer = await make_user(Role.STAFF)
    off = await make_user(Role.STAFF)
    assert (await _set(client, gm, viewer, "view")).status_code == 200
    ids = {u.id for u in await ns.recipients(session)}
    assert viewer.id in ids and off.id not in ids

    batch = await api.step2(supplier, plan=False)
    rows = await session.scalars(
        select(Notification.user_id).where(Notification.entity_id == batch["id"])
    )
    got = set(rows)
    assert viewer.id in got and off.id not in got
    bell = ok(await client.get("/notifications", headers=auth(viewer)))
    assert bell["items"][0]["type"] == "production.processing_finished"
    assert ok(await client.get("/notifications", headers=auth(off)))["items"] == []
    me = ok(await client.get("/auth/me", headers=auth(viewer)))
    assert me["telegram_alerts"] is True


async def test_completed_button(client, session, gm, make_user, api, supplier, webhook_bot) -> None:
    staff = await make_user(Role.STAFF, telegram_user_id=3003)
    assert (await _set(client, gm, staff, "view")).status_code == 200
    batch = await api.step2(supplier)
    batch = ok(await api.patch(batch, "standardize", **standardize_body()))
    ok(await api.finish(batch, "standardize"))
    sent = {m.chat_id: m for m in webhook_bot.calls("SendMessage")}
    url = sent[3003].reply_markup.inline_keyboard[0][0].web_app.url
    assert url == f"{MINI_APP}/workstation/production-plans/{batch['id']}"
    # Whoever can open batches still lands on step 3.
    url = sent[1001].reply_markup.inline_keyboard[0][0].web_app.url
    assert url == f"{MINI_APP}/workstation/production/{batch['id']}?step=3"


def test_completed_button_unit(monkeypatch) -> None:
    monkeypatch.setattr(get_settings(), "mini_app_url", MINI_APP)
    row = Notification(
        type=ns.COMPLETED,
        entity_type="production_batch",
        entity_id=uuid.uuid4(),
        payload={"code": "B-1", "matches": True, "actual_big": 1, "actual_small": 2},
    )
    _, kb = notify.message_for(row, Language.EN, can_view_batch=False)
    assert kb is not None
    button = kb.inline_keyboard[0][0]
    assert button.text == "📋 Open plan"
    assert button.web_app.url.endswith(f"/workstation/production-plans/{row.entity_id}")
