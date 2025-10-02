import sys
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
from PyQt5.QtWidgets import QApplication, QWidget, QStackedLayout
from PyQt5.QtWebEngineWidgets import QWebEngineProfile

from gui_login import LoginWidget
from gui_main import MainWidget
from storage import save_cookies, clear_cookies

# ---------- logging ----------
LOG_DIR = Path("./.data/logs")
LOG_DIR.mkdir(parents=True, exist_ok=True)

logger = logging.getLogger("app")
logger.setLevel(logging.INFO)

if not logger.handlers:
    fh = RotatingFileHandler(LOG_DIR / "app.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    fh.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
    logger.addHandler(fh)
# -----------------------------

def clear_qtwebengine_cookies():
    """清除 QtWebEngine 內部快取與 cookieStore"""
    profile = QWebEngineProfile.defaultProfile()
    try:
        profile.cookieStore().deleteAllCookies()
        profile.clearHttpCache()
        logger.info("QtWebEngine cookies & cache cleared")
    except Exception as e:
        logger.exception(f"Failed to clear QtWebEngine cookies/cache: {e}")

def main():
    app = QApplication(sys.argv)
    root = QWidget()
    stack = QStackedLayout(root)

    # 1) 刪除 cookies.json
    clear_cookies()
    logger.info("cookies.json removed at startup")

    # 2) 清除 QtWebEngine cookies / cache
    clear_qtwebengine_cookies()

    # 3) 顯示登入頁（強制重新掃碼）
    lw = LoginWidget()
    stack.addWidget(lw)
    stack.setCurrentWidget(lw)

    def on_login(c):
        logger.info("Login success; saving cookies and entering MainWidget")
        save_cookies(c)
        mw = MainWidget(c)
        stack.addWidget(mw)
        stack.setCurrentWidget(mw)

    lw.logged_in.connect(on_login)

    root.resize(800, 600)
    root.setWindowTitle("微博超話簽到工具")
    root.show()
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
