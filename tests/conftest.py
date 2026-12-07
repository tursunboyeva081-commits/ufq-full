import sys, os
os.environ['UFQ_NO_DOTENV'] = '1'
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import pytest
from ufq.config import Settings
from ufq.db import connect
from ufq import accounts as A

class Clock:
    def __init__(self): self.t = 1_800_000_000
    def __call__(self): return self.t
    def advance(self, s): self.t += s

@pytest.fixture
def clock(): return Clock()

@pytest.fixture
def ctx(clock):
    cfg = Settings(db_path=":memory:", unlock_fee_uzs=10000, free_first_deals=0, secret="s", admin_key="k")
    return connect(cfg, now=clock)

def make_user(ctx, tg, phone, region="qashqadaryo", level=2):
    u = A.upsert_user(ctx, tg, f"u{tg}")
    A.set_phone(ctx, u["id"], phone)
    A.set_region(ctx, u["id"], region)
    A.set_level(ctx, u["id"], level)
    return u["id"]

GOOD_IMEI = "490154203237518"   # valid Luhn
EVID = [{"kind": "imei_screenshot", "file_ref": "a"}, {"kind": "photo", "file_ref": "b"}, {"kind": "video", "file_ref": "c"}]

def make_listing(ctx, seller, imei=GOOD_IMEI, **kw):
    from ufq import auction
    args = dict(model="iPhone 13", storage_gb=128, imei=imei, condition_text="yaxshi", start_price=3_000_000,
                duration_s=3600, evidence=EVID)
    args.update(kw)
    return auction.create_listing(ctx, seller, **args)
