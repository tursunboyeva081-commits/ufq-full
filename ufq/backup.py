"""Consistent SQLite backup (safe while the server runs).  python -m ufq.backup [dir] [keep]"""
import os
import sqlite3
import sys
import time

from .config import Settings


def backup(db_path: str, out_dir: str = "backups", keep: int = 14) -> str:
    if keep < 1:
        raise ValueError("keep kamida 1 bo'lishi kerak")
    if db_path != ":memory:" and not os.path.isfile(db_path):
        raise FileNotFoundError(f"Baza topilmadi: {db_path}")
    os.makedirs(out_dir, exist_ok=True)
    dest = os.path.join(out_dir, f"ufq-{time.strftime('%Y%m%d-%H%M%S')}.db")
    src, dst = sqlite3.connect(db_path), sqlite3.connect(dest)
    with dst:
        src.backup(dst)
    src.close(); dst.close()
    old = sorted(f for f in os.listdir(out_dir) if f.startswith("ufq-") and f.endswith(".db"))[:-keep]
    for f in old:
        os.remove(os.path.join(out_dir, f))
    return dest


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else "backups"
    keep = int(sys.argv[2]) if len(sys.argv) > 2 else 14
    print("Zaxira:", backup(Settings().db_path, out, keep))
