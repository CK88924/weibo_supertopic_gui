# gui_main.py
from PyQt5.QtCore import QThread, pyqtSignal
from PyQt5.QtWidgets import (
    QWidget, QVBoxLayout, QPushButton, QListWidget,
    QMessageBox, QListWidgetItem
)
from weibo_client import WeiboClient

class SignWorker(QThread):
    progress = pyqtSignal(int, dict)  # 傳 (index, result)
    finished = pyqtSignal(list)

    def __init__(self, cookies, topics):
        super().__init__()
        self.cookies = cookies
        self.topics = topics

    def run(self):
        results = []
        with WeiboClient(self.cookies) as client:
            for i, t in enumerate(self.topics):
                ok, msg = client.sign_topic(t["id"], t.get("sign_scheme"), t.get("status"))
                result = {"id": t["id"], "title": t["title"], "ok": ok, "msg": msg}
                results.append(result)
                self.progress.emit(i, result)
        self.finished.emit(results)

class MainWidget(QWidget):
    def __init__(self, cookies: dict, parent=None):
        super().__init__(parent)
        self.cookies = cookies
        self.client = WeiboClient(cookies)
        self.topics = []
        self.worker = None

        self.list = QListWidget(self)
        self.btn_refresh = QPushButton("刷新超話列表", self)
        self.btn_sign_all = QPushButton("全部簽到", self)

        layout = QVBoxLayout(self)
        layout.addWidget(self.list)
        layout.addWidget(self.btn_refresh)
        layout.addWidget(self.btn_sign_all)

        self.btn_refresh.clicked.connect(self.refresh_topics)
        self.btn_sign_all.clicked.connect(self.sign_all)

        self.refresh_topics()

    def refresh_topics(self):
        self.list.clear()
        self.topics = []
        try:
            topics = self.client.fetch_followed_supertopics()
            self.topics = topics
            for t in topics:
                item = QListWidgetItem(f"{t.get('title')} | {t.get('id')}")
                self.list.addItem(item)
        except Exception as e:
            QMessageBox.critical(self, "錯誤", f"獲取超話失敗：\n{e}")

    def sign_all(self):
        if not self.topics:
            QMessageBox.warning(self, "提示", "請先刷新超話列表")
            return

        self.worker = SignWorker(self.cookies, self.topics)
        self.worker.progress.connect(self.update_item)
        self.worker.finished.connect(self.on_finished)
        self.worker.start()

    def update_item(self, i, result):
        base = f"{result['title']} | {result['id']}"
        status = " ✅" if result["ok"] else f" ❌ ({result['msg']})"
        self.list.item(i).setText(base + status)

    def on_finished(self, results):
        ok_cnt = sum(1 for r in results if r["ok"])
        fail_cnt = len(results) - ok_cnt
        QMessageBox.information(self, "完成", f"簽到完成！成功 {ok_cnt}，失敗 {fail_cnt}")
