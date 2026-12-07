import os
import sqlite3
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Callable

from .config import Settings

IMMUTABLE = ("bids", "evidence", "audit_log", "enforcement_log")

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY, telegram_id INTEGER UNIQUE NOT NULL, tg_username TEXT, phone TEXT,
  level INTEGER NOT NULL DEFAULT 0, trust_score INTEGER NOT NULL DEFAULT 10,
  status TEXT NOT NULL DEFAULT 'active', restricted_until INTEGER, region TEXT,
  created_at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS enforcement_log(
  id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id), action TEXT NOT NULL,
  reason TEXT NOT NULL, intentional INTEGER NOT NULL DEFAULT 0, actor TEXT, created_at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS listings(
  id INTEGER PRIMARY KEY, seller_id INTEGER NOT NULL REFERENCES users(id),
  model TEXT NOT NULL, storage_gb INTEGER, imei TEXT NOT NULL, condition_text TEXT NOT NULL,
  start_price INTEGER NOT NULL, reserve_price INTEGER, buy_now_price INTEGER,
  region TEXT NOT NULL, delivery_mode TEXT NOT NULL DEFAULT 'meet_only',
  duration_s INTEGER NOT NULL, ends_at INTEGER, status TEXT NOT NULL,
  current_price INTEGER NOT NULL, extensions INTEGER NOT NULL DEFAULT 0,
  created_at INTEGER NOT NULL, activated_at INTEGER);
CREATE UNIQUE INDEX IF NOT EXISTS one_live_imei ON listings(imei) WHERE status IN ('pending_review','active');
CREATE INDEX IF NOT EXISTS listings_status ON listings(status, ends_at);
CREATE TABLE IF NOT EXISTS evidence(
  id INTEGER PRIMARY KEY, listing_id INTEGER, deal_id INTEGER, dispute_id INTEGER,
  uploader_id INTEGER NOT NULL, kind TEXT NOT NULL, file_ref TEXT NOT NULL, created_at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS bids(
  id INTEGER PRIMARY KEY, listing_id INTEGER NOT NULL REFERENCES listings(id),
  bidder_id INTEGER NOT NULL REFERENCES users(id), amount INTEGER NOT NULL, created_at INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS bids_listing ON bids(listing_id, amount);
CREATE TABLE IF NOT EXISTS deals(
  id INTEGER PRIMARY KEY, listing_id INTEGER UNIQUE NOT NULL REFERENCES listings(id),
  seller_id INTEGER NOT NULL, buyer_id INTEGER NOT NULL, final_price INTEGER NOT NULL,
  fee_amount INTEGER NOT NULL, status TEXT NOT NULL, fee_due_by INTEGER, reply_due_by INTEGER,
  unlocked_at INTEGER, seller_done INTEGER NOT NULL DEFAULT 0, buyer_done INTEGER NOT NULL DEFAULT 0,
  created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS payments(
  id INTEGER PRIMARY KEY, deal_id INTEGER NOT NULL REFERENCES deals(id), kind TEXT NOT NULL,
  amount INTEGER NOT NULL, provider_ref TEXT UNIQUE NOT NULL, status TEXT NOT NULL,
  created_at INTEGER NOT NULL, paid_at INTEGER);
CREATE TABLE IF NOT EXISTS contact_unlocks(
  id INTEGER PRIMARY KEY, deal_id INTEGER UNIQUE NOT NULL REFERENCES deals(id), payer_id INTEGER NOT NULL,
  amount INTEGER NOT NULL, payment_id INTEGER, unlocked_at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS disputes(
  id INTEGER PRIMARY KEY, deal_id INTEGER NOT NULL REFERENCES deals(id), opened_by INTEGER NOT NULL,
  kind TEXT NOT NULL, text TEXT, status TEXT NOT NULL DEFAULT 'open', decision TEXT,
  created_at INTEGER NOT NULL, resolved_at INTEGER);
CREATE TABLE IF NOT EXISTS ratings(
  id INTEGER PRIMARY KEY, deal_id INTEGER NOT NULL, rater_id INTEGER NOT NULL, ratee_id INTEGER NOT NULL,
  score INTEGER NOT NULL, UNIQUE(deal_id, rater_id));
CREATE TABLE IF NOT EXISTS risk_flags(
  id INTEGER PRIMARY KEY, listing_id INTEGER, user_id INTEGER, rule TEXT NOT NULL,
  severity TEXT NOT NULL, detail TEXT, created_at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS audit_log(
  id INTEGER PRIMARY KEY, actor TEXT NOT NULL, action TEXT NOT NULL, object TEXT, detail TEXT, created_at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS outbox(
  id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, text TEXT NOT NULL, created_at INTEGER NOT NULL, sent_at INTEGER);
"""


@dataclass
class Context:
    db: sqlite3.Connection
    cfg: Settings
    now: Callable[[], int] = lambda: int(time.time())
    lock: threading.RLock = field(default_factory=threading.RLock)
    depth: int = 0


def connect(cfg: Settings, now=None) -> Context:
    if cfg.db_path != ":memory:":
        parent = os.path.dirname(os.path.abspath(cfg.db_path))
        os.makedirs(parent, exist_ok=True)
    db = sqlite3.connect(cfg.db_path, check_same_thread=False, isolation_level=None, timeout=15)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("PRAGMA busy_timeout=15000")
    if cfg.db_path != ":memory:":
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA synchronous=NORMAL")
    db.executescript(SCHEMA)
    for t in IMMUTABLE:  # evidence trail can only grow
        for op in ("UPDATE", "DELETE"):
            db.execute(f"CREATE TRIGGER IF NOT EXISTS {t}_no_{op.lower()} BEFORE {op} ON {t} "
                       f"BEGIN SELECT RAISE(ABORT, '{t} is append-only'); END")
    ctx = Context(db=db, cfg=cfg)
    if now:
        ctx.now = now
    return ctx


@contextmanager
def tx(ctx: Context):
    with ctx.lock:
        if ctx.depth > 0:
            ctx.depth += 1
            try:
                yield
            finally:
                ctx.depth -= 1
            return
        ctx.db.execute("BEGIN IMMEDIATE")
        ctx.depth = 1
        try:
            yield
            ctx.db.execute("COMMIT")
        except BaseException:
            ctx.db.execute("ROLLBACK")
            raise
        finally:
            ctx.depth = 0


def one(ctx, sql, args=()):
    with ctx.lock:  # one shared connection: never read while another thread is mid-transaction
        r = ctx.db.execute(sql, args).fetchone()
    return dict(r) if r else None


def many(ctx, sql, args=()):
    with ctx.lock:
        return [dict(r) for r in ctx.db.execute(sql, args).fetchall()]


def audit(ctx, actor, action, obj=None, detail=None):
    ctx.db.execute("INSERT INTO audit_log(actor,action,object,detail,created_at) VALUES(?,?,?,?,?)",
                   (str(actor), action, obj, detail, ctx.now()))


def notify(ctx, user_id, text):
    ctx.db.execute("INSERT INTO outbox(user_id,text,created_at) VALUES(?,?,?)", (user_id, text, ctx.now()))
