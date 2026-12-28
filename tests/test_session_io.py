import json
import os
import sys
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEventLoop, QTimer, QUrl
from PySide6.QtNetwork import QNetworkCookie
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile
from PySide6.QtWidgets import QApplication

app = QApplication.instance() or QApplication([])

import browser
from session_io import (
    SESSION_FORMAT,
    SessionBundle,
    clear_storage_script,
    dict_to_qcookie,
    export_storage_script,
    import_storage_script,
    parse_session_json,
    parse_sessions_json,
    qcookie_to_dict,
    safe_filename_for,
    serialize_session,
)


def _sample_firebase(email: str = "user@example.com") -> list[dict]:
    return [{
        "fbase_key": "firebase:authUser:AIzaFakeKey:[DEFAULT]",
        "value": {
            "uid": "uid-123",
            "email": email,
            "apiKey": "AIzaFakeKey",
            "stsTokenManager": {
                "refreshToken": "fake-refresh-secret-token",
                "accessToken": "fake-access-secret-token",
                "expirationTime": 1893456000000,
            },
        },
    }]


def _sample_cookie(name: str = "GCLB", domain: str = "elevenlabs.io", value: str = "abc", **extra) -> dict:
    base = {
        "domain": domain,
        "hostOnly": not domain.startswith("."),
        "httpOnly": False,
        "name": name,
        "path": "/",
        "sameSite": "lax",
        "secure": True,
        "session": False,
        "expirationDate": 1893456000,
        "value": value,
    }
    base.update(extra)
    return base


def _run_js_until_done(page: QWebEnginePage, script_fn) -> dict:
    box: dict = {}
    loop = QEventLoop()

    def poll():
        def cb(res):
            data = json.loads(res) if isinstance(res, str) else {}
            if data.get("done"):
                box["data"] = data
                loop.quit()
            else:
                QTimer.singleShot(50, poll)

        page.runJavaScript(script_fn(), 0, cb)

    QTimer.singleShot(0, poll)
    QTimer.singleShot(5000, loop.quit)
    loop.exec()
    return box.get("data", {})


def test_parse_session_v1_valid_and_filters_domains():
    raw = json.dumps({
        "format": SESSION_FORMAT,
        "version": 1,
        "url": "https://elevenlabs.io",
        "cookies": [
            _sample_cookie("GCLB", "elevenlabs.io", "v1", httpOnly=True),
            _sample_cookie("_ga", ".elevenlabs.io", "v2"),
            _sample_cookie("SID", ".google.com", "should-be-filtered"),
        ],
        "firebase_local_storage": _sample_firebase("alice@example.com"),
        "local_storage": {"theme": "dark"},
    })
    res = parse_session_json(raw)
    assert res.error == "" and res.warning == "" and res.has_firebase_auth
    assert res.bundle is not None
    assert res.bundle.email == "alice@example.com"
    assert [c["name"] for c in res.bundle.cookies] == ["GCLB", "_ga"]
    assert res.bundle.local_storage == {"theme": "dark"}


def test_parse_j2team_cookie_only_warns_and_reads_xi_email():
    xi = urllib.parse.quote(json.dumps({"email": "bob@example.com", "user_id": "u1"}))
    raw = json.dumps({
        "url": "https://elevenlabs.io",
        "cookies": [
            _sample_cookie("xi_website_user", ".elevenlabs.io", xi),
            _sample_cookie("GCLB", "elevenlabs.io", "val", httpOnly=True),
        ],
    })
    res = parse_session_json(raw)
    assert res.error == ""
    assert not res.has_firebase_auth
    assert "firebaseLocalStorageDb" in res.warning
    assert res.bundle is not None and res.bundle.email == "bob@example.com"
    assert len(res.bundle.cookies) == 2


def test_parse_cookie_editor_array_warns_no_firebase():
    raw = json.dumps([_sample_cookie("GCLB", "elevenlabs.io", "val")])
    res = parse_session_json(raw)
    assert not res.has_firebase_auth and res.warning and res.bundle is not None


def test_parse_multi_sessions_bundle_and_array():
    multi = json.dumps({
        "format": "elevenlabs-sessions-v1",
        "sessions": [
            {"firebase_local_storage": _sample_firebase("a@x.com"), "cookies": []},
            {"firebase_local_storage": _sample_firebase("b@x.com"), "cookies": []},
        ],
    })
    results = parse_sessions_json(multi)
    assert len(results) == 2
    assert [r.bundle.email for r in results if r.bundle] == ["a@x.com", "b@x.com"]
    assert all(r.has_firebase_auth for r in results)

    arr = json.dumps([
        {"firebase_local_storage": _sample_firebase("c@x.com"), "cookies": []},
        {"firebase_local_storage": _sample_firebase("d@x.com"), "cookies": []},
    ])
    results2 = parse_sessions_json(arr)
    assert [r.bundle.email for r in results2 if r.bundle] == ["c@x.com", "d@x.com"]


def test_parse_invalid_json_reports_error():
    assert parse_session_json("{oops").error
    assert parse_session_json("").error
    assert parse_session_json("{}").error


def test_serialize_roundtrip_and_repr_hides_secrets():
    bundle = SessionBundle(
        email="alice@example.com",
        cookies=(_sample_cookie("secret_cookie", "elevenlabs.io", "top-secret-cookie-val"),),
        firebase_local_storage=tuple(_sample_firebase("alice@example.com")),
        local_storage={"k": "v"},
        exported_at="2026-12-26T15:30:00Z",
    )
    rep = repr(bundle)
    assert "top-secret-cookie-val" not in rep
    assert "fake-refresh-secret-token" not in rep
    assert "alice@example.com" in rep

    text = serialize_session(bundle)
    parsed = parse_session_json(text)
    assert parsed.has_firebase_auth and parsed.bundle is not None
    assert parsed.bundle.email == "alice@example.com"
    assert len(parsed.bundle.cookies) == 1
    assert parsed.bundle.firebase_local_storage == bundle.firebase_local_storage
    assert safe_filename_for("a+b@x.com") == "elevenlabs-session-a_b@x.com.json"


def test_qcookie_conversion_hostonly_domain_and_samesite():
    # Host-only cookie must leave QNetworkCookie.domain() empty so Chromium keeps hostOnly=True.
    host_cookie, host_origin = dict_to_qcookie(_sample_cookie("GCLB", "elevenlabs.io", "1", hostOnly=True, httpOnly=True))
    assert host_cookie.domain() == ""
    assert host_origin.toString() == "https://elevenlabs.io/"
    assert host_cookie.isHttpOnly()

    # Domain cookie preserves leading dot and SameSite=None forces Secure=True.
    dom_cookie, dom_origin = dict_to_qcookie(
        _sample_cookie("ps", ".elevenlabs.io", "2", hostOnly=False, sameSite="no_restriction", secure=False)
    )
    assert dom_cookie.domain() == ".elevenlabs.io"
    assert dom_origin.toString() == "https://elevenlabs.io/"
    assert dom_cookie.sameSitePolicy() == QNetworkCookie.SameSite.None_
    assert dom_cookie.isSecure()

    # Roundtrip qcookie_to_dict
    exported = qcookie_to_dict(dom_cookie)
    assert exported["domain"] == ".elevenlabs.io"
    assert exported["hostOnly"] is False
    assert exported["sameSite"] == "no_restriction"
    assert exported["secure"] is True


def test_storage_scripts_and_cookie_tracker_roundtrip_in_qtwebengine():
    profile = QWebEngineProfile()  # off-the-record, zero disk writes
    tracker = browser.cookie_tracker(profile)
    page = QWebEnginePage(profile)
    loop = QEventLoop()
    page.loadFinished.connect(loop.quit)
    page.setHtml("<html><body>ok</body></html>", QUrl("https://elevenlabs.io/robots.txt"))
    QTimer.singleShot(5000, loop.quit)
    loop.exec()

    # Verify CookieJarTracker captures hostOnly + HttpOnly + domain cookies.
    store = profile.cookieStore()
    c1, o1 = dict_to_qcookie(_sample_cookie("GCLB", "elevenlabs.io", "v1", hostOnly=True, httpOnly=True))
    c2, o2 = dict_to_qcookie(_sample_cookie("xi_test", ".elevenlabs.io", "v2", hostOnly=False))
    store.setCookie(c1, o1)
    store.setCookie(c2, o2)
    tracker.reload()
    QTimer.singleShot(400, loop.quit)
    loop.exec()
    tracked = {bytes(c.name()).decode(): c for c in tracker.cookies_for_host("elevenlabs.io")}
    assert set(tracked) == {"GCLB", "xi_test"}
    assert tracked["GCLB"].domain() == "elevenlabs.io" and tracked["GCLB"].isHttpOnly()
    assert tracked["xi_test"].domain() == ".elevenlabs.io"

    # Verify IndexedDB firebaseLocalStorageDb + localStorage write -> read -> clear roundtrip.
    records = _sample_firebase("roundtrip@example.com")
    imp = _run_js_until_done(page, lambda: import_storage_script(records, {"pref": "vi"}, "run-imp"))
    assert imp.get("ok") is True and imp.get("count") == 1

    exp = _run_js_until_done(page, lambda: export_storage_script("run-exp"))
    assert exp.get("ok") is True
    assert exp.get("firebase_local_storage") == records
    # Import writes Firebase auth to BOTH IndexedDB AND localStorage so Chrome and QtWebEngine both read it.
    assert exp.get("local_storage", {}).get("pref") == "vi"
    fb_ls_raw = exp.get("local_storage", {}).get("firebase:authUser:AIzaFakeKey:[DEFAULT]")
    assert fb_ls_raw and json.loads(fb_ls_raw)["email"] == "roundtrip@example.com"

    clr = _run_js_until_done(page, lambda: clear_storage_script("run-clr"))
    assert clr.get("ok") is True
    exp2 = _run_js_until_done(page, lambda: export_storage_script("run-exp-2"))
    assert exp2.get("ok") is True and exp2.get("firebase_local_storage") == [] and exp2.get("local_storage") == {}

    del page, profile


def test_parse_firebase_auth_in_local_storage_only():
    # Real Chrome behavior: firebaseLocalStorageDb is empty and auth lives in localStorage["firebase:authUser:..."].
    fb_user = _sample_firebase("chrome@example.com")[0]["value"]
    raw = json.dumps({
        "format": SESSION_FORMAT,
        "version": 1,
        "cookies": [],
        "firebase_local_storage": [],
        "local_storage": {
            "firebase:authUser:AIzaFakeKey:[DEFAULT]": json.dumps(fb_user),
        },
    })
    res = parse_session_json(raw)
    assert res.error == "" and res.has_firebase_auth and res.bundle is not None
    assert res.bundle.email == "chrome@example.com"
    assert len(res.bundle.firebase_local_storage) == 1
