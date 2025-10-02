import json
from pathlib import Path

DATA = Path("./.data")
DATA.mkdir(exist_ok=True)
COOKIE_FILE = DATA / "cookies.json"

def save_cookies(cookies: dict):
    COOKIE_FILE.write_text(
        json.dumps(cookies, ensure_ascii=False, indent=2),
        encoding="utf-8"
    )

def load_cookies() -> dict:
    if COOKIE_FILE.exists():
        try:
            return json.loads(COOKIE_FILE.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}

def clear_cookies():
    """刪除本地 cookies 檔"""
    try:
        if COOKIE_FILE.exists():
            COOKIE_FILE.unlink()
    except Exception:
        pass
