from PyQt5.QtCore import pyqtSignal, QUrl, QTimer
from PyQt5.QtWidgets import QWidget, QVBoxLayout, QLabel, QMessageBox
from PyQt5.QtWebEngineWidgets import QWebEngineView, QWebEngineProfile
import requests

# 改用微博官方 SSO 登入頁
WEIBO_LOGIN_URL = (
    "https://passport.weibo.com/sso/signin"
    "?entry=miniblog&source=miniblog&disp=popup"
    "&url=https%3A%2F%2Fweibo.com%2F"
)
M_WEIBO_BASE = "https://m.weibo.cn"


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
        self._login_done = False
        self.view.load(QUrl(WEIBO_LOGIN_URL))

    def _on_cookie_added(self, cookie):
        name = bytes(cookie.name()).decode("utf-8", errors="ignore")
        value = bytes(cookie.value()).decode("utf-8", errors="ignore")
        self._cookies[name] = value

        # 偵測 SUB 出現 → 視為登入，但延遲收集完整 cookies
        if not self._login_done and name.lower() == "sub" and value:
            self._login_done = True
            self.store.loadAllCookies()  # 重新觸發 cookieAdded
            QTimer.singleShot(1500, self._emit_all_cookies)

    def _emit_all_cookies(self):
        # 驗證 cookies 是否真的有效（能拿到 UID）
        if not self._validate_cookies(self._cookies):
            QMessageBox.warning(
                self, "登入失敗",
                "已抓到 SUB cookie，但尚未完成登入。\n\n"
                "請確認手機微博 App 已掃碼並點擊確認。"
            )
            self._login_done = False
            return

        # 成功才 emit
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
