import logging
import time
import random
from pathlib import Path
from typing import List, Dict, Tuple
from enum import Enum
from playwright.sync_api import sync_playwright
import requests

# ---------- logging ----------
logger = logging.getLogger("weibo_client")
logger.setLevel(logging.DEBUG)  # 改成 DEBUG，方便觀察細節
logger.propagate = False
LOG_DIR = Path("./.data/logs")
LOG_DIR.mkdir(parents=True, exist_ok=True)

if not logger.handlers:
    ch = logging.StreamHandler()
    ch.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
    logger.addHandler(ch)

    fh = logging.FileHandler(LOG_DIR / "weibo_client.log", encoding="utf-8", delay=False)
    fh.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
    logger.addHandler(fh)

    # 確保 log 立即 flush
    def _flush(record):
        for h in logger.handlers:
            try:
                h.flush()
            except Exception:
                pass
        return True
    logger.addFilter(_flush)
# --------------------------------


class SignState(Enum):
    SIGNED = "signed"      # 已簽到
    CAN_SIGN = "can_sign"  # 可簽
    UNKNOWN = "unknown"    # 無法判定


class WeiboClient:
    def __init__(self, cookies: dict, max_retries: int = 2, throttle_range: Tuple[int, int] = (2, 5)):
        self.cookies = cookies
        self._super_tabid = "231093_-_chaohua"
        self._p = None
        self._browser = None
        self._context = None
        self.max_retries = max_retries
        self.throttle_range = throttle_range

    # ---------- Context Manager ----------
    def __enter__(self):
        self._ensure_browser()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close_browser()
    # -------------------------------------

    def _ensure_browser(self):
        if self._p is None:
            self._p = sync_playwright().start()
            self._browser = self._p.chromium.launch(headless=True)
            self._context = self._browser.new_context()
            self._context.add_cookies([
                {"name": k, "value": v, "domain": ".weibo.com", "path": "/"}
                for k, v in self.cookies.items()
            ])

    def close_browser(self):
        if self._browser:
            self._browser.close()
        if self._p:
            self._p.stop()
        self._browser = None
        self._context = None
        self._p = None

    # ---------- 抓全部超話列表（支援翻頁） ----------
    def fetch_followed_supertopics(self) -> List[Dict]:
        WEIBO_BASE = "https://weibo.com"
        url = f"{WEIBO_BASE}/ajax/profile/topicContent"
        headers = {
            "Referer": f"{WEIBO_BASE}/u/page/follow/{self.cookies.get('SUB', '')}/{self._super_tabid}",
            "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                           "AppleWebKit/537.36 (KHTML, like Gecko) "
                           "Chrome/114.0.0.0 Safari/537.36"),
            "Accept": "application/json, text/plain, */*",
        }

        topics = []
        page = 1
        while True:
            params = {"tabid": self._super_tabid, "page": page}
            try:
                s = requests.Session()
                s.cookies.update(self.cookies)
                r = s.get(url, params=params, headers=headers, timeout=15)
                r.raise_for_status()
                data = r.json()
            except Exception as e:
                logger.error(f"Failed to fetch topics on page {page}: {e}")
                break

            lst = data.get("data", {}).get("list", [])
            if not lst:
                logger.debug(f"Page {page} 沒有更多資料，結束")
                break

            for item in lst:
                title = item.get("title")
                oid = item.get("oid")
                topic_id = None
                if oid:
                    topic_id = oid.split(":")[-1]
                elif item.get("link") and "/p/" in item["link"]:
                    topic_id = item["link"].split("/p/")[1]
                if topic_id:
                    topics.append({"title": title, "id": topic_id})

            logger.debug(f"Fetched page {page}, {len(lst)} topics")
            page += 1

        logger.info(f"Fetched {len(topics)} supertopics: {[t['title'] for t in topics]}")
        return topics

    # ---------- 狀態判斷 ----------
    def _detect_sign_state(self, page) -> SignState:
        signed_locators = [
            "text=已签到", "text=已簽到",
            "span:has-text('已签到')", "span:has-text('已簽到')",
            "a:has-text('已签到')", "a:has-text('已簽到')",
        ]
        for sel in signed_locators:
            loc = page.locator(sel)
            if loc.count() > 0 and loc.first.is_visible():
                logger.debug(f"偵測到已簽到元素: {sel}")
                return SignState.SIGNED

        can_sign_selectors = [
            "a[action-type='widget_take']",
            "a[data-action-type='widget_take']",
            "a:has-text('签到')", "button:has-text('签到')",
        ]
        for sel in can_sign_selectors:
            loc = page.locator(sel)
            if loc.count() > 0 and loc.first.is_visible():
                logger.debug(f"偵測到可簽到按鈕: {sel}")
                return SignState.CAN_SIGN

        html = page.content()
        if ("已签到" in html) or ("已簽到" in html):
            logger.debug("HTML 中找到已簽到字樣")
            return SignState.SIGNED

        logger.debug("狀態判斷: UNKNOWN")
        return SignState.UNKNOWN

    # ---------- 簽到 ----------
    def sign_topic(self, topic_id: str) -> Tuple[bool, str]:
        for attempt in range(1, self.max_retries + 1):
            try:
                self._ensure_browser()
                page = self._context.new_page()
                url = f"https://weibo.com/p/{topic_id}/super_index"
                logger.info(f"打開超話頁面: {url} (第{attempt}次嘗試)")
                page.goto(url, timeout=30000)
                page.wait_for_load_state("networkidle")

                # cookies 過期檢測
                if page.locator("text=登录").count() > 0 and "login" in page.url.lower():
                    page.close()
                    logger.warning("登入已失效，請更新 cookies")
                    return False, "登入已失效，請更新 cookies"

                state = self._detect_sign_state(page)
                if state == SignState.SIGNED:
                    page.close()
                    logger.info("狀態判定：已签到")
                    return True, "已签到"

                if state == SignState.CAN_SIGN:
                    btn = None
                    for sel in [
                        "a[action-type='widget_take']",
                        "a[data-action-type='widget_take']",
                        "a:has-text('签到')", "button:has-text('签到')"
                    ]:
                        loc = page.locator(sel)
                        if loc.count() > 0 and loc.first.is_visible():
                            btn = loc.first
                            break

                    if btn:
                        logger.debug("準備點擊簽到按鈕")
                        btn.click()
                        page.wait_for_timeout(5000)
                        state2 = self._detect_sign_state(page)
                        page.close()
                        if state2 == SignState.SIGNED:
                            logger.info("簽到成功（由狀態二次判定）")
                            return True, "签到成功"
                        logger.warning("點擊後未確認簽到狀態")
                        return False, "點擊後未確認簽到狀態"
                    else:
                        page.close()
                        logger.warning("找不到簽到按鈕")
                        return False, "找不到簽到按鈕"

                # lazy load 再試一次
                logger.debug("狀態 UNKNOWN，嘗試滾動頁面後再判斷")
                page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                page.wait_for_timeout(1200)
                state3 = self._detect_sign_state(page)
                page.close()
                if state3 == SignState.SIGNED:
                    logger.info("滾動後判斷：已签到")
                    return True, "已签到"
                elif state3 == SignState.CAN_SIGN and attempt < self.max_retries:
                    wait_time = 3 * attempt
                    logger.info(f"延遲載入，等待 {wait_time} 秒後重試…")
                    time.sleep(wait_time)
                    continue

                if attempt < self.max_retries:
                    wait_time = 3 * attempt
                    logger.info(f"狀態未知，等待 {wait_time} 秒後重試…")
                    time.sleep(wait_time)
                    continue

                logger.warning("無法判定簽到狀態")
                return False, "無法判定簽到狀態"

            except Exception as e:
                logger.error(f"Playwright Exception (第{attempt}次): {e}")
                if attempt < self.max_retries:
                    wait_time = 3 * attempt
                    logger.info(f"等待 {wait_time} 秒後重試…")
                    time.sleep(wait_time)
                else:
                    return False, f"Playwright Exception after {attempt} tries: {e}"

    # ---------- 批量簽到 ----------
    def sign_all_topics(self) -> List[Dict]:
        topics = self.fetch_followed_supertopics()
        results = []
        for t in topics:
            tid = t.get("id")
            title = t.get("title") or tid
            ok, msg = self.sign_topic(tid)
            results.append({"id": tid, "title": title, "ok": ok, "msg": msg})
            level = logging.INFO if ok else logging.WARNING
            logger.log(level, f"[{title}] {msg}")

            delay = random.uniform(*self.throttle_range)
            logger.info(f"休息 {delay:.1f} 秒以退流")
            time.sleep(delay)

        return results


