from PyQt5.QtCore import pyqtSignal, QUrl, QTimer
from PyQt5.QtWidgets import QWidget, QVBoxLayout, QLabel, QMessageBox
from PyQt5.QtWebEngineWidgets import QWebEngineView, QWebEngineProfile
import requests
import time

# 改用微博官方 SSO 登入頁
WEIBO_LOGIN_URL = (
    "https://passport.weibo.com/sso/signin"
    "?entry=miniblog&source=miniblog&disp=popup"
    "&url=https%3A%2F%2Fweibo.com%2F"
)
M_WEIBO_BASE = "https://m.weibo.cn"
LOGIN_VALIDATE_INTERVAL_MS = 1500
LOGIN_VALIDATE_TIMEOUT_SEC = 45


class LoginWidget(QWidget):
    logged_in = pyqtSignal(dict)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.view = QWebEngineView(self)
        layout = QVBoxLayout(self)
        layout.addWidget(self.view)
        self.label = QLabel("請用微博 App 掃碼登入", self)
        layout.addWidget(self.label)

        self.profile: QWebEngineProfile = self.view.page().profile()
        self.store = self.profile.cookieStore()
        self.store.cookieAdded.connect(self._on_cookie_added)

        self._cookies = {}
        self._login_completed = False
        self._validating_login = False
        self._validate_started_at = None
        self._validate_timer = QTimer(self)
        self._validate_timer.setInterval(LOGIN_VALIDATE_INTERVAL_MS)
        self._validate_timer.timeout.connect(self._try_finish_login)
        self.view.load(QUrl(WEIBO_LOGIN_URL))

    def _on_cookie_added(self, cookie):
        name = bytes(cookie.name()).decode("utf-8", errors="ignore")
        value = bytes(cookie.value()).decode("utf-8", errors="ignore")
        self._cookies[name] = value

        # SUB 可能比完整登入狀態早到，先輪詢驗證，不立刻判定失敗。
        if not self._login_completed and name.lower() == "sub" and value:
            self._start_login_validation()

    def _start_login_validation(self):
        if self._validating_login:
            return
        self._validating_login = True
        self._validate_started_at = time.monotonic()
        self.label.setText("已偵測到登入 cookie，等待手機確認與微博同步...")
        self.store.loadAllCookies()
        QTimer.singleShot(800, self._try_finish_login)
        self._validate_timer.start()

    def _try_finish_login(self):
        if self._login_completed:
            return

        self.store.loadAllCookies()
        if not self._validate_cookies(self._cookies):
            elapsed = time.monotonic() - (self._validate_started_at or time.monotonic())
            if elapsed < LOGIN_VALIDATE_TIMEOUT_SEC:
                remaining = max(1, int(LOGIN_VALIDATE_TIMEOUT_SEC - elapsed))
                self.label.setText(f"已掃碼，等待手機確認或登入同步...（剩餘 {remaining} 秒）")
                return

            self._validate_timer.stop()
            self._validating_login = False
            self.label.setText("登入尚未完成，請重新掃碼並在手機微博 App 點擊確認。")
            QMessageBox.warning(
                self, "登入失敗",
                "已抓到 SUB cookie，但微博尚未回報有效 UID。\n\n"
                "請重新掃碼，並確認手機微博 App 已點擊確認登入。"
            )
            return

        self._validate_timer.stop()
        self._validating_login = False
        self._login_completed = True
        self.label.setText("登入成功，正在進入主畫面...")
        self.logged_in.emit(self._cookies.copy())

    def _validate_cookies(self, cookies: dict) -> bool:
        """呼叫 /api/config 驗證 cookies 是否有效"""
        try:
            s = requests.Session()
            s.cookies.update(cookies)
            s.headers.update({
                "User-Agent": ("Mozilla/5.0 (iPhone; CPU iPhone OS 15_0 like Mac OS X) "
                               "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/15.0 "
                               "Mobile/15E148 Safari/604.1"),
                "Referer": M_WEIBO_BASE,
            })
            r = s.get(f"{M_WEIBO_BASE}/api/config", timeout=8)
            r.raise_for_status()
            return bool(r.json().get("data", {}).get("uid"))
        except Exception:
            return False
