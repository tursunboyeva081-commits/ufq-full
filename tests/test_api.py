import hashlib, hmac, json, time
from urllib.parse import urlencode
import pytest
from fastapi.testclient import TestClient
from conftest import Clock, EVID, GOOD_IMEI
from ufq import auth, bot, accounts as A
from ufq.api import create_app
from ufq.config import Settings
from ufq.db import connect, one


@pytest.fixture
def env():
    clock = Clock()
    cfg = Settings(db_path=":memory:", secret="sec", admin_key="adm", dev_mode=True, bot_token="123:ABC", unlock_fee_uzs=10000)
    ctx = connect(cfg, now=clock)
    return TestClient(create_app(ctx)), ctx, clock


def H(tg): return {"X-Dev-Telegram-Id": str(tg)}
ADM = {"X-Admin-Key": "adm"}


def onboard(c, tg, phone, region="qashqadaryo", level=2):
    c.get("/me", headers=H(tg))
    assert c.post("/me/phone", json={"phone": phone}, headers=H(tg)).status_code == 200
    assert c.post("/me/region", json={"region": region}, headers=H(tg)).status_code == 200
    uid = c.get("/me", headers=H(tg)).json()["id"]
    c.post(f"/admin/users/{uid}/level", json={"level": level}, headers=ADM)
    return uid


def test_full_flow_over_http(env):
    c, ctx, clock = env
    s = onboard(c, 1, "+998901111111"); b = onboard(c, 2, "+998902222222")
    body = dict(model="iPhone 13", imei=GOOD_IMEI, condition_text="yaxshi", start_price=3_000_000, duration_s=3600,
                evidence=EVID)
    lid = c.post("/listings", json=body, headers=H(1)).json()["id"]
    assert c.get("/listings", headers=H(2)).json()[0]["imei_masked"].endswith("7518")
    assert c.post(f"/listings/{lid}/bids", json={"amount": 3_000_000}, headers=H(2)).status_code == 200
    r = c.post(f"/listings/{lid}/bids", json={"amount": 1}, headers=H(1))
    assert r.status_code == 403 and r.json()["code"] == "own_listing"
    clock.advance(3601)
    assert c.post("/admin/tick", headers=ADM).json()["closed_with_winner"] == 1
    d = c.get("/deals", headers=H(1)).json()[0]
    assert c.get(f"/deals/{d['id']}/contact", headers=H(1)).status_code == 403
    inv = c.post(f"/deals/{d['id']}/invoice", headers=H(1)).json()
    assert c.post("/admin/payments/confirm", json={"provider_ref": inv["provider_ref"], "amount": 10000}, headers=ADM).status_code == 200
    assert c.get(f"/deals/{d['id']}/contact", headers=H(2)).json()["phone"] == "+998901111111"
    assert c.post(f"/deals/{d['id']}/invoice", headers=H(2)).status_code == 403
    assert c.get("/admin/pending").status_code == 403
    assert c.post("/listings", json=body, headers={}).status_code == 401


def test_phone_cannot_be_set_freely_in_production():
    ctx = connect(Settings(db_path=":memory:", secret="s", dev_mode=False, bot_token="123:ABC"), now=Clock())
    c = TestClient(create_app(ctx))
    uid = A.upsert_user(ctx, 9)["id"]
    tok = auth.make_token("s", uid, ctx.now() + 100)
    r = c.post("/me/phone", json={"phone": "+998901111111"}, headers={"Authorization": f"Bearer {tok}"})
    assert r.status_code == 403 and r.json()["code"] == "use_bot"
    assert c.get("/me", headers={"Authorization": "Bearer junk"}).status_code == 401


def test_telegram_init_data_validation():
    token, now = "123:ABC", 1_800_000_000
    data = {"auth_date": str(now), "query_id": "q", "user": json.dumps({"id": 77, "username": "x"})}
    check = "\n".join(f"{k}={v}" for k, v in sorted(data.items()))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    good = urlencode({**data, "hash": hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()})
    assert auth.verify_init_data(good, token, now)["id"] == 77
    from ufq.errors import UfqError
    with pytest.raises(UfqError):
        auth.verify_init_data(good.replace("77", "78"), token, now)
    with pytest.raises(UfqError):
        auth.verify_init_data(good, token, now + 999_999)


def test_bot_contact_flow():
    clock = Clock()
    ctx = connect(Settings(db_path=":memory:", webapp_url="https://x.example"), now=clock)
    start = {"message": {"chat": {"id": 5}, "from": {"id": 5, "username": "a"}, "text": "/start"}}
    assert "request_contact" in str(bot.handle_update(ctx, start))
    other = {"message": {"chat": {"id": 5}, "from": {"id": 5}, "contact": {"user_id": 6, "phone_number": "+998901234567"}}}
    assert "o'zingizning" in str(bot.handle_update(ctx, other))
    mine = {"message": {"chat": {"id": 5}, "from": {"id": 5}, "contact": {"user_id": 5, "phone_number": "998901234567"}}}
    assert "web_app" in str(bot.handle_update(ctx, mine))
    u = one(ctx, "SELECT * FROM users WHERE telegram_id=5")
    assert u["phone"] == "+998901234567" and u["level"] == 1
    from ufq.db import notify
    notify(ctx, u["id"], "salom")
    n = bot.pending_notifications(ctx)
    assert n[0]["telegram_id"] == 5
    bot.mark_sent(ctx, n[0]["id"]); assert bot.pending_notifications(ctx) == []


def test_health_home_and_docs_hidden_in_prod(tmp_path):
    ctx = connect(Settings(db_path=":memory:", secret="s", dev_mode=False), now=Clock())
    c = TestClient(create_app(ctx))
    assert c.get("/health").json()["ok"] is True
    assert "UFQ" in c.get("/").text
    assert c.get("/docs").status_code == 404


def test_backup_and_dotenv(tmp_path, monkeypatch):
    from ufq import backup as B, config
    db = tmp_path / "t.db"
    ctx = connect(Settings(db_path=str(db)), now=Clock())
    A.upsert_user(ctx, 1)
    import sqlite3, os
    dest = B.backup(str(db), str(tmp_path / "bk"), keep=2)
    assert sqlite3.connect(dest).execute("SELECT COUNT(*) FROM users").fetchone()[0] == 1
    for i in range(3):
        B.backup(str(db), str(tmp_path / "bk"), keep=2)
        os.utime(dest, None)
    assert len(os.listdir(tmp_path / "bk")) <= 3
    env = tmp_path / ".env"
    env.write_text('# c\nUFQ_TEST_X="abc"\nUFQ_TEST_Y=5\n')
    monkeypatch.delenv("UFQ_NO_DOTENV"); monkeypatch.delenv("UFQ_TEST_X", raising=False)
    config.load_dotenv(str(env))
    assert os.environ["UFQ_TEST_X"] == "abc" and os.environ["UFQ_TEST_Y"] == "5"
    monkeypatch.delenv("UFQ_TEST_X"); monkeypatch.delenv("UFQ_TEST_Y")


def test_telegram_init_data_rejects_future_and_duplicate_fields():
    token, now = "123:ABC", 1_800_000_000
    data = {"auth_date": str(now + 60), "user": json.dumps({"id": 77})}
    check = "\n".join(f"{k}={v}" for k, v in sorted(data.items()))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    signed = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    future = urlencode({**data, "hash": signed})
    from ufq.errors import UfqError
    with pytest.raises(UfqError):
        auth.verify_init_data(future, token, now)
    with pytest.raises(UfqError):
        auth.verify_init_data(future + "&auth_date=" + str(now), token, now)
