import logging
import time
import random
import json
import re
from pathlib import Path
from typing import List, Dict, Tuple, Optional
from enum import Enum
from playwright.sync_api import sync_playwright
import requests

WEIBO_BASE = "https://weibo.com"
M_WEIBO_BASE = "https://m.weibo.cn"
SIGN_API_URL = f"{WEIBO_BASE}/p/aj/general/button"
CHECKIN_API = "http://i.huati.weibo.com/aj/super/checkin"
DESKTOP_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36"
)
MOBILE_UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 16_0 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.0 "
    "Mobile/15E148 Safari/604.1"
)
SIGNED_TEXTS = ("已签到", "已簽到", "今日已签到", "今日已簽到", "已签", "已簽")
SUCCESS_CODES = {"100000"}
ALREADY_SIGNED_CODES = {"382004"}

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
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.close_browser()
    # -------------------------------------

    def _ensure_browser(self):
        if self._p is None:
            self._p = sync_playwright().start()
            self._browser = self._p.chromium.launch(headless=True)
            self._context = self._browser.new_context(
                user_agent=DESKTOP_UA,
                locale="zh-CN",
            )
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

    def _make_session(self) -> requests.Session:
        s = requests.Session()
        s.cookies.update(self.cookies)
        return s

    def _cookie_header(self) -> str:
        return "; ".join(f"{k}={v}" for k, v in self.cookies.items() if v is not None)

    def _desktop_headers(self, referer: Optional[str] = None, ajax: bool = False) -> Dict[str, str]:
        headers = {
            "User-Agent": DESKTOP_UA,
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            "Referer": referer or WEIBO_BASE,
        }
        cookie = self._cookie_header()
        if cookie:
            headers["Cookie"] = cookie
        if ajax:
            headers["X-Requested-With"] = "XMLHttpRequest"
            headers["Origin"] = WEIBO_BASE
        return headers

    def _mobile_headers(self, referer: Optional[str] = None) -> Dict[str, str]:
        headers = {
            "User-Agent": MOBILE_UA,
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            "Referer": referer or M_WEIBO_BASE,
        }
        cookie = self._cookie_header()
        if cookie:
            headers["Cookie"] = cookie
        return headers

    @staticmethod
    def _normalize_topic_id(topic_id: str) -> str:
        text = str(topic_id or "").strip()
        match = re.search(r"(100808[0-9a-zA-Z]+)", text)
        if match:
            return match.group(1)
        return text.rstrip("/").split("/")[-1].split(":")[-1]

    def _extract_topic_id(self, item: Dict) -> Optional[str]:
        for key in ("oid", "pageid", "containerid", "link", "scheme", "url"):
            value = item.get(key)
            if not value:
                continue
            topic_id = self._normalize_topic_id(value)
            if topic_id:
                return topic_id
        return None

    @staticmethod
    def _api_message(data: Dict) -> str:
        pieces = []
        for key in ("msg", "errmsg", "message"):
            value = data.get(key)
            if value:
                pieces.append(str(value).strip())

        payload = data.get("data")
        if isinstance(payload, dict):
            for key in ("alert_title", "alert_subtitle", "alert_content", "tip"):
                value = payload.get(key)
                if value:
                    pieces.append(str(value).strip())
        elif isinstance(payload, str) and payload.strip():
            pieces.append(payload.strip())

        seen = []
        for piece in pieces:
            if piece and piece not in seen:
                seen.append(piece)
        return " / ".join(seen)

    @staticmethod
    def _message_has_any(message: str, words: Tuple[str, ...]) -> bool:
        return any(word in message for word in words)

    def _sign_topic_via_api(self, topic_id: str) -> Tuple[bool, str, bool]:
        """Return (ok, message, allow_page_fallback)."""
        topic_id = self._normalize_topic_id(topic_id)
        referer = f"{WEIBO_BASE}/p/{topic_id}/super_index"
        params = {
            "ajwvr": "6",
            "api": CHECKIN_API,
            "texta": "签到",
            "textb": "已签到",
            "status": "0",
            "id": topic_id,
            "__rnd": str(int(time.time() * 1000)),
        }

        try:
            r = self._make_session().get(
                SIGN_API_URL,
                params=params,
                headers=self._desktop_headers(referer=referer, ajax=True),
                timeout=15,
            )
        except Exception as e:
            logger.warning(f"API 簽到請求失敗，改用頁面備援: {e}")
            return False, f"API 請求失敗: {e}", True

        try:
            data = r.json()
        except ValueError:
            text = r.text[:300].replace("\n", " ")
            logger.warning(f"API 回傳非 JSON (HTTP {r.status_code}): {text}")
            if "passport.weibo.com" in text or "login" in r.url.lower() or "登录" in text:
                return False, "登入已失效，請重新掃碼登入", False
            return False, f"API 回傳非 JSON (HTTP {r.status_code})", True

        logger.debug(
            "API 簽到回應: %s",
            json.dumps(data, ensure_ascii=False)[:1000],
        )

        message = self._api_message(data)
        code = str(data.get("code") or data.get("errno") or data.get("result") or "")
        if r.status_code >= 400:
            return False, f"API HTTP {r.status_code}: {message or code or r.reason}", True

        if code in SUCCESS_CODES:
            return True, message or "API 签到成功", False

        if code in ALREADY_SIGNED_CODES or self._message_has_any(message, SIGNED_TEXTS):
            return True, message or "今日已签到", False

        if self._message_has_any(message, ("登录", "登入", "请先登录", "請先登入")):
            return False, "登入已失效，請重新掃碼登入", False

        if self._message_has_any(message, ("验证码", "驗證碼", "滑块", "滑塊", "风险", "風險")):
            return False, f"微博要求驗證: {message}", False

        return False, message or f"API 簽到失敗(code={code or 'unknown'})", True

    def _sign_topic_via_mobile_scheme(self, sign_scheme: Optional[str]) -> Tuple[bool, str, bool]:
        if not sign_scheme:
            return False, "沒有行動版簽到 scheme", True
        if sign_scheme.startswith("http"):
            url = sign_scheme
        elif sign_scheme.startswith("/"):
            url = f"{M_WEIBO_BASE}{sign_scheme}"
        else:
            return False, f"不支援的行動版簽到 scheme: {sign_scheme}", True

        try:
            r = self._make_session().get(
                url,
                headers=self._mobile_headers(referer=M_WEIBO_BASE),
                timeout=15,
            )
        except Exception as e:
            logger.warning(f"行動版 API 簽到請求失敗，改用下一個備援: {e}")
            return False, f"行動版 API 請求失敗: {e}", True

        try:
            data = r.json()
        except ValueError:
            text = r.text[:300].replace("\n", " ")
            logger.warning(f"行動版 API 回傳非 JSON (HTTP {r.status_code}): {text}")
            if "login" in r.url.lower() or "登录" in text:
                return False, "登入已失效，請重新掃碼登入", False
            return False, f"行動版 API 回傳非 JSON (HTTP {r.status_code})", True

        logger.debug(
            "行動版 API 簽到回應: %s",
            json.dumps(data, ensure_ascii=False)[:1000],
        )

        message = self._api_message(data)
        payload = data.get("data")
        if isinstance(payload, dict):
            message = message or str(payload.get("msg") or payload.get("message") or "")

        if r.status_code >= 400:
            return False, f"行動版 API HTTP {r.status_code}: {message or r.reason}", True

        if data.get("ok") == 1:
            return True, message or "行動版 API 签到成功", False

        if self._message_has_any(message, SIGNED_TEXTS):
            return True, message or "今日已签到", False

        if self._message_has_any(message, ("登录", "登入", "请先登录", "請先登入")):
            return False, "登入已失效，請重新掃碼登入", False

        if self._message_has_any(message, ("验证码", "驗證碼", "滑块", "滑塊", "风险", "風險")):
            return False, f"微博要求驗證: {message}", False

        return False, message or "行動版 API 簽到失敗", True

    @staticmethod
    def _topic_button_state(item: Dict) -> Tuple[Optional[str], Optional[str]]:
        for button in item.get("buttons") or []:
            name = str(button.get("name") or "").strip()
            if name in ("已签", "已签到", "已簽", "已簽到", "明日再来"):
                return "signed", button.get("scheme")
            if ("签到" in name or "簽到" in name) and "已" not in name:
                return "can_sign", button.get("scheme")
        return None, None

    def _fetch_followed_supertopics_mobile(self) -> List[Dict]:
        url = f"{M_WEIBO_BASE}/api/container/getIndex"
        headers = self._mobile_headers(referer=M_WEIBO_BASE)
        topics = []
        since_id = ""
        page = 1
        s = self._make_session()

        while True:
            params = {"containerid": "100803_-_followsuper"}
            if since_id:
                params["since_id"] = since_id

            try:
                r = s.get(url, params=params, headers=headers, timeout=15)
                r.raise_for_status()
                data = r.json()
            except Exception as e:
                logger.error(f"Failed to fetch mobile topics on page {page}: {e}")
                return []

            if data.get("ok") != 1:
                logger.error(f"Mobile topics API returned ok={data.get('ok')}: {data.get('msg')}")
                return []

            cards = data.get("data", {}).get("cards", [])
            if not cards:
                logger.debug(f"Mobile page {page} 沒有更多資料，結束")
                break

            for card in cards:
                for item in card.get("card_group") or []:
                    topic_id = self._extract_topic_id(item)
                    title = item.get("title_sub") or item.get("topic_name") or item.get("title")
                    if not topic_id or not title:
                        continue
                    status, sign_scheme = self._topic_button_state(item)
                    topics.append({
                        "title": title,
                        "id": topic_id,
                        "status": status,
                        "sign_scheme": sign_scheme,
                    })

            logger.debug(f"Fetched mobile page {page}, {len(cards)} cards")
            since_id = data.get("data", {}).get("cardlistInfo", {}).get("since_id") or ""
            if not since_id:
                break
            page += 1

        logger.info(f"Fetched {len(topics)} mobile supertopics: {[t['title'] for t in topics]}")
        return topics

    # ---------- 抓全部超話列表（支援翻頁） ----------
    def fetch_followed_supertopics(self) -> List[Dict]:
        mobile_topics = self._fetch_followed_supertopics_mobile()
        if mobile_topics:
            return mobile_topics
        logger.info("行動版超話列表讀取失敗或為空，改用桌面版 AJAX 備援")
        return self._fetch_followed_supertopics_desktop()

    def _fetch_followed_supertopics_desktop(self) -> List[Dict]:
        url = f"{WEIBO_BASE}/ajax/profile/topicContent"
        headers = self._desktop_headers(
            referer=f"{WEIBO_BASE}/u/page/follow/{self.cookies.get('SUB', '')}/{self._super_tabid}",
            ajax=True,
        )

        topics = []
        page = 1
        s = self._make_session()
        while True:
            params = {"tabid": self._super_tabid, "page": page}
            try:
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
                title = item.get("topic_name") or item.get("title") or item.get("title_sub")
                topic_id = self._extract_topic_id(item)
                if topic_id:
                    topics.append({"title": title, "id": topic_id})

            logger.debug(f"Fetched page {page}, {len(lst)} topics")
            max_page = data.get("data", {}).get("max_page")
            if max_page and page >= int(max_page):
                break
            page += 1

        logger.info(f"Fetched {len(topics)} supertopics: {[t['title'] for t in topics]}")
        return topics

    # ---------- 狀態判斷 ----------
    def _first_visible(self, loc):
        count = loc.count()
        for i in range(min(count, 8)):
            item = loc.nth(i)
            if item.is_visible():
                return item
        return None

    def _find_sign_button(self, page):
        exact_sign = re.compile(r"^\s*(签到|簽到)\s*$")

        for role in ("button", "link"):
            loc = page.get_by_role(role, name=exact_sign)
            item = self._first_visible(loc)
            if item:
                logger.debug(f"偵測到可簽到 {role}")
                return item

        selectors = [
            "[action-type='widget_take']",
            "[data-action-type='widget_take']",
            "[node-type='sign_btn']",
            "[action-data*='checkin']",
            "button:has-text('签到')",
            "button:has-text('簽到')",
            "a:has-text('签到')",
            "a:has-text('簽到')",
            "[role='button']:has-text('签到')",
            "[role='button']:has-text('簽到')",
        ]
        for sel in selectors:
            loc = page.locator(sel)
            item = self._first_visible(loc)
            if item:
                logger.debug(f"偵測到可簽到按鈕: {sel}")
                return item
        return None

    def _detect_sign_state(self, page) -> SignState:
        signed_locators = [
            "text=已签到", "text=已簽到",
            "text=今日已签到", "text=今日已簽到",
            "span:has-text('已签到')", "span:has-text('已簽到')",
            "a:has-text('已签到')", "a:has-text('已簽到')",
            "button:has-text('已签到')", "button:has-text('已簽到')",
        ]
        for sel in signed_locators:
            loc = page.locator(sel)
            if self._first_visible(loc):
                logger.debug(f"偵測到已簽到元素: {sel}")
                return SignState.SIGNED

        if self._find_sign_button(page):
            return SignState.CAN_SIGN

        try:
            body_text = page.locator("body").inner_text(timeout=1000)
        except Exception:
            body_text = ""
        if any(text in body_text for text in SIGNED_TEXTS):
            logger.debug("頁面可見文字中找到已簽到字樣")
            return SignState.SIGNED

        logger.debug("狀態判斷: UNKNOWN")
        return SignState.UNKNOWN

    def _click_sign_button_and_confirm(self, page) -> Tuple[bool, str]:
        btn = self._find_sign_button(page)
        if not btn:
            logger.warning("找不到簽到按鈕")
            return False, "找不到簽到按鈕"

        logger.debug("準備點擊簽到按鈕")
        btn.scroll_into_view_if_needed()
        btn.click()
        page.wait_for_timeout(5000)
        state = self._detect_sign_state(page)
        if state == SignState.SIGNED:
            logger.info("簽到成功（由狀態二次判定）")
            return True, "签到成功"
        logger.warning("點擊後未確認簽到狀態")
        return False, "點擊後未確認簽到狀態"

    def _page_needs_login(self, page) -> bool:
        url = page.url.lower()
        if "passport.weibo.com" in url or "/login" in url:
            return True
        return page.locator("text=登录").count() > 0 and page.locator("text=验证码").count() > 0

    # ---------- 簽到 ----------
    def sign_topic(
        self,
        topic_id: str,
        sign_scheme: Optional[str] = None,
        known_status: Optional[str] = None,
    ) -> Tuple[bool, str]:
        topic_id = self._normalize_topic_id(topic_id)
        if known_status == "signed":
            logger.info("列表狀態判定：已签到")
            return True, "已签到"

        for attempt in range(1, self.max_retries + 1):
            try:
                mobile_ok, mobile_msg, allow_next_fallback = self._sign_topic_via_mobile_scheme(sign_scheme)
                if mobile_ok:
                    logger.info(f"行動版 API 簽到完成: {mobile_msg}")
                    return True, mobile_msg
                if not allow_next_fallback:
                    logger.warning(mobile_msg)
                    return False, mobile_msg

                api_ok, api_msg, allow_page_fallback = self._sign_topic_via_api(topic_id)
                if api_ok:
                    logger.info(f"API 簽到完成: {api_msg}")
                    return True, api_msg
                if not allow_page_fallback:
                    logger.warning(api_msg)
                    return False, api_msg

                logger.info(f"API 未完成簽到，改用頁面備援: {mobile_msg}; {api_msg}")
                self._ensure_browser()
                page = self._context.new_page()
                url = f"https://weibo.com/p/{topic_id}/super_index"
                logger.info(f"打開超話頁面: {url} (第{attempt}次嘗試)")
                page.goto(url, timeout=30000)
                page.wait_for_load_state("networkidle")

                # cookies 過期檢測
                if self._page_needs_login(page):
                    page.close()
                    logger.warning("登入已失效，請重新掃碼登入")
                    return False, "登入已失效，請重新掃碼登入"

                state = self._detect_sign_state(page)
                if state == SignState.SIGNED:
                    page.close()
                    logger.info("狀態判定：已签到")
                    return True, "已签到"

                if state == SignState.CAN_SIGN:
                    ok, msg = self._click_sign_button_and_confirm(page)
                    page.close()
                    return ok, msg

                # lazy load 再試一次
                logger.debug("狀態 UNKNOWN，嘗試滾動頁面後再判斷")
                page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                page.wait_for_timeout(1200)
                state3 = self._detect_sign_state(page)
                if state3 == SignState.SIGNED:
                    page.close()
                    logger.info("滾動後判斷：已签到")
                    return True, "已签到"
                elif state3 == SignState.CAN_SIGN:
                    ok, msg = self._click_sign_button_and_confirm(page)
                    page.close()
                    return ok, msg
                page.close()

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
            ok, msg = self.sign_topic(tid, t.get("sign_scheme"), t.get("status"))
            results.append({"id": tid, "title": title, "ok": ok, "msg": msg})
            level = logging.INFO if ok else logging.WARNING
            logger.log(level, f"[{title}] {msg}")

            delay = random.uniform(*self.throttle_range)
            logger.info(f"休息 {delay:.1f} 秒以退流")
            time.sleep(delay)

        return results


