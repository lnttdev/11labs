"""Import / Export phiên đăng nhập ElevenLabs (Firebase IndexedDB + Cookies + localStorage).

ElevenLabs web app lưu phiên đăng nhập thật trong IndexedDB
(``firebaseLocalStorageDb`` / ``firebaseLocalStorage``), không nằm trong HTTP Cookie.
Module này đóng gói cả 3 lớp vào định dạng ``elevenlabs-session-v1`` để chuyển 2 chiều
giữa trình duyệt ngoài (Chrome/Edge/Firefox/Antidetect) và QtWebEngine trong tool.
"""
from __future__ import annotations

import json
import re
import time
import urllib.parse
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable, Sequence

from PySide6.QtCore import QDateTime, QObject, QTimer, QUrl
from PySide6.QtNetwork import QNetworkCookie
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile

from browser import cookie_tracker

SESSION_FORMAT = "elevenlabs-session-v1"
MULTI_SESSION_FORMAT = "elevenlabs-sessions-v1"
ORIGIN_URL = "https://elevenlabs.io"
ANCHOR_URL = "https://elevenlabs.io/robots.txt"
HOST = "elevenlabs.io"

_SAME_SITE_IN = {
    "no_restriction": QNetworkCookie.SameSite.None_,
    "none": QNetworkCookie.SameSite.None_,
    "lax": QNetworkCookie.SameSite.Lax,
    "strict": QNetworkCookie.SameSite.Strict,
    "unspecified": QNetworkCookie.SameSite.Default,
    "default": QNetworkCookie.SameSite.Default,
}
_SAME_SITE_OUT = {
    QNetworkCookie.SameSite.None_: "no_restriction",
    QNetworkCookie.SameSite.Lax: "lax",
    QNetworkCookie.SameSite.Strict: "strict",
    QNetworkCookie.SameSite.Default: "unspecified",
}

COOKIE_ONLY_WARNING = (
    "File này chỉ chứa HTTP Cookie thuần, không có dữ liệu phiên Firebase IndexedDB "
    "(firebaseLocalStorageDb) của ElevenLabs nên không thể đăng nhập vào /app.\n\n"
    "Hãy xuất phiên đầy đủ trên trình duyệt gốc bằng:\n"
    "• Extension đi kèm trong thư mục extension/ (Chrome / Edge / Brave / Cốc Cốc), hoặc\n"
    "• Menu 'Phiên / Cookie → Hướng dẫn & Copy mã lấy phiên trên trình duyệt khác…' (dán vào F12 Console)."
)

# Dán vào F12 Console khi đang mở https://elevenlabs.io/app (đã đăng nhập) trên mọi trình duyệt.
BROWSER_EXPORT_SNIPPET = r"""(async () => {
  if (location.hostname !== 'elevenlabs.io') {
    alert('Hãy mở trang https://elevenlabs.io/app đã đăng nhập trước khi chạy đoạn mã này.');
    return;
  }
  const readIdb = () => new Promise((resolve, reject) => {
    const req = indexedDB.open('firebaseLocalStorageDb');
    req.onerror = () => reject(req.error);
    req.onsuccess = () => {
      const db = req.result;
      if (!db.objectStoreNames.contains('firebaseLocalStorage')) { db.close(); resolve([]); return; }
      const tx = db.transaction('firebaseLocalStorage', 'readonly');
      const getAll = tx.objectStore('firebaseLocalStorage').getAll();
      getAll.onsuccess = () => { const r = getAll.result || []; db.close(); resolve(r); };
      getAll.onerror = () => { db.close(); reject(getAll.error); };
    };
  });
  const idbRecords = await readIdb();
  const ls = {};
  const fbMap = new Map();
  for (const r of idbRecords) {
    if (r && typeof r.fbase_key === 'string') fbMap.set(r.fbase_key, r);
  }
  for (let i = 0; i < localStorage.length; i++) {
    const k = localStorage.key(i);
    if (k === null) continue;
    const v = localStorage.getItem(k);
    if (v === null) continue;
    if (k.startsWith('firebase:')) {
      ls[k] = v;
      if (k.startsWith('firebase:authUser:') && !fbMap.has(k)) {
        try { fbMap.set(k, {fbase_key: k, value: JSON.parse(v)}); } catch (e) {}
      }
    } else if (!k.startsWith('ph_') && v.length <= 32768) {
      ls[k] = v;
    }
  }
  const records = Array.from(fbMap.values());
  const auth = records.find((r) => r && r.value && r.value.stsTokenManager);
  const email = (auth && (auth.value.email || (auth.value.providerData && auth.value.providerData[0] && auth.value.providerData[0].email))) || '';
  if (!auth) {
    console.warn('Không tìm thấy phiên Firebase trong localStorage hoặc firebaseLocalStorageDb (bạn đã đăng nhập chưa?).');
  }
  const cookies = document.cookie.split(';').map((s) => s.trim()).filter(Boolean).map((pair) => {
    const i = pair.indexOf('=');
    return {
      domain: '.elevenlabs.io', hostOnly: false, httpOnly: false, path: '/',
      sameSite: 'lax', secure: true, session: false,
      name: i >= 0 ? pair.slice(0, i) : pair,
      value: i >= 0 ? pair.slice(i + 1) : '',
    };
  });
  const payload = {
    format: 'elevenlabs-session-v1',
    version: 1,
    url: 'https://elevenlabs.io',
    exported_at: new Date().toISOString(),
    email,
    cookies,
    firebase_local_storage: records,
    local_storage: ls,
  };
  const text = JSON.stringify(payload, null, 2);
  try { await navigator.clipboard.writeText(text); console.log('Đã copy phiên vào Clipboard!'); } catch (e) {}
  const safe = (email || 'account').replace(/[^a-zA-Z0-9._@-]+/g, '_');
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob([text], {type: 'application/json'}));
  a.download = `elevenlabs-session-${safe}.json`;
  document.body.appendChild(a); a.click(); a.remove();
  console.log(`Đã xuất phiên ElevenLabs (${email || 'chưa rõ email'}): ${records.length} bản ghi Firebase, ${cookies.length} cookie.`);
})();"""


@dataclass(frozen=True)
class SessionBundle:
    email: str
    cookies: tuple[dict, ...] = field(default_factory=tuple, repr=False)
    firebase_local_storage: tuple[dict, ...] = field(default_factory=tuple, repr=False)
    local_storage: dict[str, str] = field(default_factory=dict, repr=False)
    url: str = ORIGIN_URL
    exported_at: str = ""

    def __repr__(self) -> str:
        return (
            f"SessionBundle(email={self.email!r}, cookies={len(self.cookies)}, "
            f"firebase_records={len(self.firebase_local_storage)}, "
            f"local_storage_keys={len(self.local_storage)})"
        )


@dataclass(frozen=True)
class SessionParseResult:
    bundle: SessionBundle | None
    has_firebase_auth: bool = False
    error: str = ""
    warning: str = ""


def is_elevenlabs_domain(domain: str) -> bool:
    clean = domain.strip().lstrip(".").casefold()
    return clean == HOST or clean.endswith("." + HOST)


def _firebase_records_from_local_storage(local_storage: dict[str, str]) -> list[dict]:
    """Trích xuất bản ghi Firebase Auth từ ``localStorage["firebase:authUser:..."]`` (browserLocalPersistence)."""
    records: list[dict] = []
    for key, raw_val in local_storage.items():
        if not key.startswith("firebase:authUser:"):
            continue
        try:
            parsed = json.loads(raw_val)
        except (ValueError, TypeError):
            continue
        if isinstance(parsed, dict):
            records.append({"fbase_key": key, "value": parsed})
    return records


def _merge_firebase_records(idb_records: Sequence[object], local_storage: dict[str, str]) -> list[dict]:
    merged: list[dict] = []
    seen: set[str] = set()
    for rec in list(idb_records) + _firebase_records_from_local_storage(local_storage):
        if not isinstance(rec, dict):
            continue
        key = rec.get("fbase_key")
        if isinstance(key, str) and key:
            if key in seen:
                continue
            seen.add(key)
        merged.append(rec)
    return merged


def _has_firebase_auth(records: Sequence[object]) -> bool:
    for record in records:
        if not isinstance(record, dict):
            continue
        key = record.get("fbase_key")
        value = record.get("value")
        if not isinstance(key, str) or not key.strip() or not isinstance(value, dict):
            continue
        sts = value.get("stsTokenManager")
        if isinstance(sts, dict) and (sts.get("refreshToken") or sts.get("accessToken")):
            return True
        if value.get("uid") and value.get("apiKey"):
            return True
    return False


def _email_from_xi_cookie(cookies: Sequence[dict]) -> str:
    for item in cookies:
        if item.get("name") != "xi_website_user":
            continue
        raw_val = item.get("value")
        if not isinstance(raw_val, str) or not raw_val:
            continue
        try:
            decoded = json.loads(urllib.parse.unquote(raw_val))
        except (ValueError, TypeError):
            continue
        email = decoded.get("email") if isinstance(decoded, dict) else ""
        if isinstance(email, str) and email.strip():
            return email.strip()
    return ""


def _extract_email(
    firebase_records: Sequence[dict],
    declared_email: object,
    cookies: Sequence[dict],
) -> str:
    for record in firebase_records:
        value = record.get("value") if isinstance(record, dict) else None
        if not isinstance(value, dict):
            continue
        email = value.get("email")
        if isinstance(email, str) and email.strip():
            return email.strip()
        providers = value.get("providerData")
        if isinstance(providers, list):
            for provider in providers:
                p_email = provider.get("email") if isinstance(provider, dict) else None
                if isinstance(p_email, str) and p_email.strip():
                    return p_email.strip()
    if isinstance(declared_email, str) and declared_email.strip():
        return declared_email.strip()
    return _email_from_xi_cookie(cookies)


def _normalize_cookies(raw_cookies: object) -> list[dict]:
    if not isinstance(raw_cookies, list):
        return []
    result: list[dict] = []
    for item in raw_cookies:
        if not isinstance(item, dict):
            continue
        name = item.get("name")
        value = item.get("value")
        domain = item.get("domain")
        if not isinstance(name, str) or not name.strip() or value is None:
            continue
        domain_str = str(domain).strip() if isinstance(domain, str) and domain.strip() else HOST
        if not is_elevenlabs_domain(domain_str):
            continue
        path = str(item.get("path") or "/")
        if not path.startswith("/"):
            path = "/" + path
        raw_host_only = item.get("hostOnly")
        host_only = bool(raw_host_only) if isinstance(raw_host_only, bool) else not domain_str.startswith(".")
        exp = item.get("expirationDate")
        if exp is None:
            exp = item.get("expires")
        exp_val: float | None = None
        if isinstance(exp, (int, float)) and exp > 0:
            exp_val = float(exp)
        session_flag = bool(item.get("session")) if "session" in item else (exp_val is None)
        same_site = str(item.get("sameSite") or "unspecified").strip().lower()
        if same_site not in _SAME_SITE_IN:
            same_site = "unspecified"
        entry: dict[str, object] = {
            "domain": domain_str,
            "hostOnly": host_only,
            "httpOnly": bool(item.get("httpOnly", False)),
            "name": name.strip(),
            "path": path,
            "sameSite": same_site,
            "secure": bool(item.get("secure", False)),
            "session": session_flag,
            "value": str(value),
        }
        if exp_val is not None and not session_flag:
            entry["expirationDate"] = exp_val
        result.append(entry)
    return result


def _normalize_local_storage(raw_ls: object) -> dict[str, str]:
    if not isinstance(raw_ls, dict):
        return {}
    return {str(k): str(v) for k, v in raw_ls.items() if isinstance(k, str) and v is not None}


def _parse_single_object(obj: dict) -> SessionParseResult:
    raw_fb = obj.get("firebase_local_storage")
    if raw_fb is None:
        raw_fb = obj.get("firebaseLocalStorage")
    local_storage = _normalize_local_storage(obj.get("local_storage") or obj.get("localStorage"))
    fb_records = _merge_firebase_records(raw_fb if isinstance(raw_fb, list) else [], local_storage)
    cookies = _normalize_cookies(obj.get("cookies"))
    email = _extract_email(fb_records, obj.get("email"), cookies)
    exported_at = str(obj.get("exported_at") or obj.get("exportedAt") or "")
    url = str(obj.get("url") or ORIGIN_URL)
    has_auth = _has_firebase_auth(fb_records)
    if not has_auth and not cookies and not fb_records:
        return SessionParseResult(None, False, error="JSON không chứa dữ liệu phiên hay cookie ElevenLabs nào.")
    bundle = SessionBundle(
        email=email,
        cookies=tuple(cookies),
        firebase_local_storage=tuple(fb_records),
        local_storage=local_storage,
        url=url,
        exported_at=exported_at,
    )
    warning = "" if has_auth else COOKIE_ONLY_WARNING
    return SessionParseResult(bundle, has_firebase_auth=has_auth, warning=warning)


def parse_session_json(raw: str) -> SessionParseResult:
    """Parse một file/chuỗi JSON phiên đơn hoặc cookie thuần (J2TEAM / Cookie-Editor)."""
    results = parse_sessions_json(raw)
    if not results:
        return SessionParseResult(None, False, error="Dữ liệu trống.")
    return results[0]


def parse_sessions_json(raw: str) -> list[SessionParseResult]:
    """Parse 1 hoặc nhiều phiên từ JSON (hỗ trợ cả gói nhiều tài khoản ``elevenlabs-sessions-v1``)."""
    text = raw.lstrip("\ufeff").strip()
    if not text:
        return [SessionParseResult(None, False, error="Nội dung JSON trống.")]
    try:
        data = json.loads(text)
    except ValueError as error:
        return [SessionParseResult(None, False, error=f"JSON không hợp lệ: {error}")]
    if isinstance(data, dict):
        sessions = data.get("sessions")
        if isinstance(sessions, list):
            if not sessions:
                return [SessionParseResult(None, False, error="Danh sách phiên (sessions) đang trống.")]
            return [
                _parse_single_object(item)
                if isinstance(item, dict)
                else SessionParseResult(None, False, error="Mục phiên không phải đối tượng JSON.")
                for item in sessions
            ]
        return [_parse_single_object(data)]
    if isinstance(data, list):
        if not data:
            return [SessionParseResult(None, False, error="Danh sách JSON đang trống.")]
        # Danh sách nhiều session objects (vd. người dùng gom nhiều export lại)
        if all(isinstance(item, dict) and ("firebase_local_storage" in item or "firebaseLocalStorage" in item) for item in data):
            return [_parse_single_object(item) for item in data]
        # Danh sách cookie thuần (Cookie-Editor / EditThisCookie)
        return [_parse_single_object({"url": ORIGIN_URL, "cookies": data})]
    return [SessionParseResult(None, False, error="JSON phải là đối tượng phiên hoặc danh sách cookie.")]


def serialize_session(bundle: SessionBundle) -> str:
    exported_at = bundle.exported_at or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    payload = {
        "format": SESSION_FORMAT,
        "version": 1,
        "url": bundle.url or ORIGIN_URL,
        "exported_at": exported_at,
        "email": bundle.email,
        "cookies": list(bundle.cookies),
        "firebase_local_storage": list(bundle.firebase_local_storage),
        "local_storage": dict(bundle.local_storage),
    }
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


def safe_filename_for(email: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9._@-]+", "_", (email or "account").strip()).strip("_") or "account"
    return f"elevenlabs-session-{cleaned}.json"


def qcookie_to_dict(cookie: QNetworkCookie) -> dict:
    domain = cookie.domain()
    host_only = not domain.startswith(".")
    expiration = cookie.expirationDate()
    is_session = not expiration.isValid()
    item: dict[str, object] = {
        "domain": domain,
        "hostOnly": host_only,
        "httpOnly": cookie.isHttpOnly(),
        "name": bytes(cookie.name()).decode("utf-8", "replace"),
        "path": cookie.path() or "/",
        "sameSite": _SAME_SITE_OUT.get(cookie.sameSitePolicy(), "unspecified"),
        "secure": cookie.isSecure(),
        "session": is_session,
        "value": bytes(cookie.value()).decode("utf-8", "replace"),
    }
    if not is_session:
        item["expirationDate"] = expiration.toSecsSinceEpoch()
    return item


def dict_to_qcookie(item: dict) -> tuple[QNetworkCookie, QUrl]:
    """Chuyển dict cookie (Chrome/J2TEAM/session-v1) → ``(QNetworkCookie, origin_url)``.

    Trên QtWebEngine 6.12: muốn tạo đúng ``hostOnly=True`` phải để ``cookie.setDomain("")``
    và truyền host vào ``origin_url``; đặt ``setDomain("elevenlabs.io")`` sẽ bị đổi thành
    domain cookie ``.elevenlabs.io``.
    """
    name = str(item.get("name", ""))
    value = str(item.get("value", ""))
    cookie = QNetworkCookie(name.encode("utf-8"), value.encode("utf-8"))
    raw_domain = str(item.get("domain") or HOST).strip()
    path = str(item.get("path") or "/")
    if not path.startswith("/"):
        path = "/" + path
    raw_host_only = item.get("hostOnly")
    host_only = bool(raw_host_only) if isinstance(raw_host_only, bool) else not raw_domain.startswith(".")
    secure = bool(item.get("secure", False))
    same_site = _SAME_SITE_IN.get(str(item.get("sameSite") or "unspecified").strip().lower(), QNetworkCookie.SameSite.Default)
    if same_site == QNetworkCookie.SameSite.None_:
        secure = True
    if name.startswith("__Host-"):
        host_only = True
        secure = True
        path = "/"
    elif name.startswith("__Secure-"):
        secure = True
    if host_only:
        cookie.setDomain("")
    else:
        cookie.setDomain(raw_domain if raw_domain.startswith(".") else "." + raw_domain)
    cookie.setPath(path)
    cookie.setSecure(secure)
    cookie.setHttpOnly(bool(item.get("httpOnly", False)))
    cookie.setSameSitePolicy(same_site)
    exp = item.get("expirationDate")
    if exp is None:
        exp = item.get("expires")
    if isinstance(exp, (int, float)) and exp > 0 and not item.get("session", False):
        cookie.setExpirationDate(QDateTime.fromSecsSinceEpoch(int(exp)))
    origin_host = raw_domain.lstrip(".") or HOST
    origin = QUrl(f"https://{origin_host}{path}")
    return cookie, origin


def export_storage_script(run_id: str) -> str:
    """Đọc phiên Firebase từ cả IndexedDB ``firebaseLocalStorageDb`` lẫn ``localStorage`` trên origin hiện tại."""
    return f"""
    JSON.stringify((() => {{
      const runId = {json.dumps(run_id)};
      let job = window.__xiSessionExport;
      if (!job || job.runId !== runId) {{
        job = window.__xiSessionExport = {{runId, done: false}};
        (async () => {{
          try {{
            const ls = {{}};
            for (let i = 0; i < localStorage.length; i++) {{
              const k = localStorage.key(i);
              if (k === null) continue;
              const v = localStorage.getItem(k);
              if (v === null) continue;
              if (k.startsWith('firebase:') || (!k.startsWith('ph_') && v.length <= 32768)) {{
                ls[k] = v;
              }}
            }}
            const records = await new Promise((resolve, reject) => {{
              const req = indexedDB.open('firebaseLocalStorageDb');
              req.onerror = () => reject(req.error || new Error('indexedDB open error'));
              req.onsuccess = () => {{
                const db = req.result;
                if (!db.objectStoreNames.contains('firebaseLocalStorage')) {{
                  db.close();
                  resolve([]);
                  return;
                }}
                const tx = db.transaction('firebaseLocalStorage', 'readonly');
                const getAll = tx.objectStore('firebaseLocalStorage').getAll();
                getAll.onsuccess = () => {{ const out = getAll.result || []; db.close(); resolve(out); }};
                getAll.onerror = () => {{ db.close(); reject(getAll.error || new Error('getAll error')); }};
              }};
            }});
            job.firebase_local_storage = records;
            job.local_storage = ls;
            job.ok = true;
          }} catch (e) {{
            job.error = String(e);
            job.ok = false;
          }}
          job.done = true;
        }})();
      }}
      return job;
    }})());
    """


def import_storage_script(
    firebase_records: Sequence[dict],
    local_storage: dict[str, str],
    run_id: str,
) -> str:
    """Ghi đồng thời cả ``localStorage`` (``firebase:authUser:...``) và ``IndexedDB firebaseLocalStorageDb``."""
    merged_records = _merge_firebase_records(firebase_records, local_storage)
    merged_ls = dict(local_storage)
    for rec in merged_records:
        key = rec.get("fbase_key")
        val = rec.get("value")
        if isinstance(key, str) and key.startswith("firebase:") and isinstance(val, dict) and key not in merged_ls:
            merged_ls[key] = json.dumps(val, ensure_ascii=False)
    return f"""
    JSON.stringify((() => {{
      const runId = {json.dumps(run_id)};
      const records = {json.dumps(merged_records, ensure_ascii=False)};
      const ls = {json.dumps(merged_ls, ensure_ascii=False)};
      let job = window.__xiSessionImport;
      if (!job || job.runId !== runId) {{
        job = window.__xiSessionImport = {{runId, done: false}};
        (async () => {{
          try {{
            try {{
              localStorage.clear();
              for (const [k, v] of Object.entries(ls)) localStorage.setItem(k, String(v));
            }} catch (e) {{}}
            const openWritable = () => new Promise((resolve, reject) => {{
              const req = indexedDB.open('firebaseLocalStorageDb');
              req.onerror = () => reject(req.error || new Error('indexedDB open error'));
              req.onsuccess = () => {{
                const db = req.result;
                if (db.objectStoreNames.contains('firebaseLocalStorage')) {{
                  resolve(db);
                  return;
                }}
                const nextVersion = db.version + 1;
                db.close();
                const req2 = indexedDB.open('firebaseLocalStorageDb', nextVersion);
                req2.onupgradeneeded = () => {{
                  const db2 = req2.result;
                  if (!db2.objectStoreNames.contains('firebaseLocalStorage')) {{
                    db2.createObjectStore('firebaseLocalStorage', {{keyPath: 'fbase_key'}});
                  }}
                }};
                req2.onerror = () => reject(req2.error || new Error('indexedDB upgrade error'));
                req2.onsuccess = () => resolve(req2.result);
              }};
            }});
            const db = await openWritable();
            await new Promise((resolve, reject) => {{
              const tx = db.transaction('firebaseLocalStorage', 'readwrite');
              const store = tx.objectStore('firebaseLocalStorage');
              store.clear();
              for (const rec of records) store.put(rec);
              tx.oncomplete = () => {{ db.close(); resolve(); }};
              tx.onerror = () => {{ db.close(); reject(tx.error || new Error('tx error')); }};
              tx.onabort = () => {{ db.close(); reject(tx.error || new Error('tx aborted')); }};
            }});
            job.count = records.length;
            job.ok = true;
          }} catch (e) {{
            job.error = String(e);
            job.ok = false;
          }}
          job.done = true;
        }})();
      }}
      return job;
    }})());
    """


def clear_storage_script(run_id: str) -> str:
    """Xóa sạch phiên Firebase IndexedDB + localStorage của origin hiện tại."""
    return import_storage_script([], {}, run_id)


class _StorageOp(QObject):
    """Chạy 1 script IndexedDB bất đồng bộ (poll tới khi ``done: true``) trên trang cùng origin."""

    def __init__(
        self,
        profile: QWebEngineProfile,
        script_factory: Callable[[str], str],
        on_done: Callable[[bool, dict], None],
        parent: QObject | None = None,
        *,
        existing_page: QWebEnginePage | None = None,
        before_script: Callable[[], None] | None = None,
        anchor_url: str = ANCHOR_URL,
        timeout_ms: int = 15000,
    ) -> None:
        super().__init__(parent)
        self._profile = profile
        self._script_factory = script_factory
        self._on_done = on_done
        self._before_script = before_script
        self._anchor_url = anchor_url
        self._run_id = f"{time.time()}-{id(self)}"
        self._owns_page = existing_page is None
        self._page = existing_page or QWebEnginePage(profile, self)
        self._finished = False
        self._timeout = QTimer(self, singleShot=True, interval=timeout_ms)
        self._timeout.timeout.connect(lambda: self._finish(False, {"error": "Hết thời gian chờ thao tác phiên."}))

    def start(self) -> None:
        self._timeout.start()
        if not self._owns_page:
            self._run_before_and_poll()
            return
        self._page.loadFinished.connect(self._on_anchor_loaded)
        self._page.setUrl(QUrl(self._anchor_url))

    def cancel(self) -> None:
        self._finish(False, {"error": "Đã hủy."})

    def _on_anchor_loaded(self, ok: bool) -> None:
        try:
            self._page.loadFinished.disconnect(self._on_anchor_loaded)
        except (RuntimeError, TypeError):
            pass
        if self._finished:
            return
        if not ok or self._page.url().host().casefold() != HOST:
            self._finish(
                False,
                {"error": f"Không mở được {self._anchor_url} để truy cập bộ nhớ elevenlabs.io (kiểm tra kết nối mạng)."},
            )
            return
        self._run_before_and_poll()

    def _run_before_and_poll(self) -> None:
        if self._before_script is not None:
            self._before_script()
        self._poll()

    def _poll(self) -> None:
        if self._finished:
            return
        try:
            self._page.runJavaScript(self._script_factory(self._run_id), 0, self._on_js)
        except RuntimeError:
            self._finish(False, {"error": "Trang đã bị đóng giữa chừng."})

    def _on_js(self, result: object) -> None:
        if self._finished:
            return
        try:
            data = json.loads(result) if isinstance(result, str) else {}
        except ValueError:
            data = {}
        if data.get("done"):
            ok = bool(data.get("ok"))
            # Cho Chromium 150ms flush CookieStore/IndexedDB trước khi đóng trang ẩn.
            QTimer.singleShot(150 if self._owns_page else 0, lambda: self._finish(ok, data))
            return
        QTimer.singleShot(150, self._poll)

    def _finish(self, ok: bool, data: dict) -> None:
        if self._finished:
            return
        self._finished = True
        self._timeout.stop()
        if self._owns_page and self._page is not None:
            self._page.deleteLater()
        self._on_done(ok, data)
        self.deleteLater()


class SessionTransfer(QObject):
    """Điều phối Import / Export / Clear phiên trên ``QWebEngineProfile``."""

    def __init__(self, parent: QObject | None = None, *, anchor_url: str = ANCHOR_URL) -> None:
        super().__init__(parent)
        self._anchor_url = anchor_url
        self._ops: list[_StorageOp] = []

    def _track(self, op: _StorageOp) -> None:
        self._ops.append(op)
        op.destroyed.connect(lambda _obj=None, current=op: self._ops.remove(current) if current in self._ops else None)
        op.start()

    def import_into(
        self,
        profile: QWebEngineProfile,
        bundle: SessionBundle,
        on_done: Callable[[bool, str], None],
    ) -> None:
        """Xóa phiên cũ của ``profile``, nạp cookie + Firebase IndexedDB + localStorage."""
        tracker = cookie_tracker(profile)

        def apply_cookies() -> None:
            tracker.clear_all()
            store = profile.cookieStore()
            for item in bundle.cookies:
                qcookie, origin = dict_to_qcookie(item)
                store.setCookie(qcookie, origin)

        def done(ok: bool, data: dict) -> None:
            if not ok:
                on_done(False, str(data.get("error") or "Không ghi được phiên vào trình duyệt."))
                return
            on_done(
                True,
                f"Đã nạp phiên {bundle.email or '(chưa rõ email)'} "
                f"({len(bundle.firebase_local_storage)} bản ghi Firebase, {len(bundle.cookies)} cookie).",
            )

        op = _StorageOp(
            profile,
            lambda run_id: import_storage_script(bundle.firebase_local_storage, bundle.local_storage, run_id),
            done,
            self,
            before_script=apply_cookies,
            anchor_url=self._anchor_url,
        )
        self._track(op)

    def export_from(
        self,
        profile: QWebEngineProfile,
        page: QWebEnginePage | None,
        fallback_email: str,
        on_done: Callable[[SessionBundle | None, str], None],
    ) -> None:
        """Đọc Firebase IndexedDB + localStorage + toàn bộ cookie của ``profile`` thành ``SessionBundle``."""
        tracker = cookie_tracker(profile)
        same_origin_page = page if page is not None and page.url().host().casefold() == HOST else None

        def done(ok: bool, data: dict) -> None:
            if not ok:
                on_done(None, str(data.get("error") or "Không đọc được phiên từ trình duyệt."))
                return
            tracker.reload()
            # Đợi ngắn để loadAllCookies đồng bộ cookie từ đĩa nếu chưa tải trước đó.
            QTimer.singleShot(250, lambda: finish_with_cookies(data))

        def finish_with_cookies(data: dict) -> None:
            ls = _normalize_local_storage(data.get("local_storage"))
            fb_records = _merge_firebase_records(data.get("firebase_local_storage") or [], ls)
            cookies = [qcookie_to_dict(c) for c in tracker.cookies_for_host(HOST)]
            if not _has_firebase_auth(fb_records):
                on_done(
                    None,
                    "Tài khoản hiện tại chưa đăng nhập ElevenLabs (không thấy phiên Firebase để xuất).",
                )
                return
            email = _extract_email(fb_records, fallback_email, cookies)
            bundle = SessionBundle(
                email=email,
                cookies=tuple(cookies),
                firebase_local_storage=tuple(fb_records),
                local_storage=ls,
                url=ORIGIN_URL,
                exported_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            )
            on_done(bundle, "")

        op = _StorageOp(
            profile,
            export_storage_script,
            done,
            self,
            existing_page=same_origin_page,
            anchor_url=self._anchor_url,
        )
        self._track(op)

    def clear_profile(
        self,
        profile: QWebEngineProfile,
        on_done: Callable[[bool, str], None],
    ) -> None:
        """Xóa toàn bộ cookie + Firebase IndexedDB + localStorage của một profile."""
        tracker = cookie_tracker(profile)

        def done(ok: bool, data: dict) -> None:
            if not ok:
                on_done(False, str(data.get("error") or "Không xóa được phiên."))
                return
            on_done(True, "Đã xóa phiên đăng nhập của tài khoản hiện tại.")

        op = _StorageOp(
            profile,
            clear_storage_script,
            done,
            self,
            before_script=tracker.clear_all,
            anchor_url=self._anchor_url,
        )
        self._track(op)
