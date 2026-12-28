"""Profile trình duyệt theo tài khoản + trang có popup (port từ Cinemax Studio)."""
from __future__ import annotations

import re

from PySide6.QtCore import QObject, Qt
from PySide6.QtNetwork import QNetworkCookie
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile, QWebEngineScript
from PySide6.QtWebEngineWidgets import QWebEngineView

import accounts
from tts_setup import AUTH_HOOK

_profiles: dict[str, QWebEngineProfile] = {}


def _host_matches(domain: str, host: str) -> bool:
    clean = domain.lstrip(".").casefold()
    target = host.lstrip(".").casefold()
    return clean == target or clean.endswith("." + target)


def _cookie_key(cookie: QNetworkCookie) -> tuple[str, str, str]:
    name = bytes(cookie.name()).decode("utf-8", "replace")
    return (name, cookie.domain().casefold(), cookie.path())


class CookieJarTracker(QObject):
    """Giữ bản chụp trực tiếp mọi cookie (kể cả HttpOnly) của một QWebEngineProfile."""

    def __init__(self, profile: QWebEngineProfile) -> None:
        super().__init__(profile)
        self._store = profile.cookieStore()
        self._cookies: dict[tuple[str, str, str], QNetworkCookie] = {}
        self._loaded = False
        self._store.cookieAdded.connect(self._on_added)
        self._store.cookieRemoved.connect(self._on_removed)

    def _on_added(self, cookie: QNetworkCookie) -> None:
        self._cookies[_cookie_key(cookie)] = QNetworkCookie(cookie)

    def _on_removed(self, cookie: QNetworkCookie) -> None:
        self._cookies.pop(_cookie_key(cookie), None)

    def ensure_loaded(self) -> None:
        """Đồng bộ cookie trên đĩa vào bộ nhớ (gọi sau khi NetworkService khởi động)."""
        if not self._loaded:
            self._loaded = True
            self._store.loadAllCookies()

    def reload(self) -> None:
        self._loaded = True
        self._store.loadAllCookies()

    def cookies_for_host(self, host: str = "elevenlabs.io") -> list[QNetworkCookie]:
        return [QNetworkCookie(c) for c in self._cookies.values() if _host_matches(c.domain(), host)]

    def clear_host(self, host: str = "elevenlabs.io") -> int:
        targets = [k for k, c in self._cookies.items() if _host_matches(c.domain(), host)]
        for key in targets:
            cookie = self._cookies.pop(key, None)
            if cookie is not None:
                self._store.deleteCookie(cookie)
        return len(targets)

    def clear_all(self) -> None:
        self._cookies.clear()
        self._store.deleteAllCookies()


def cookie_tracker(profile: QWebEngineProfile) -> CookieJarTracker:
    tracker = getattr(profile, "_cookie_tracker", None)
    if tracker is None:
        tracker = CookieJarTracker(profile)
        profile._cookie_tracker = tracker  # type: ignore[attr-defined]
    return tracker


def profile_for(account_id: str, parent: QObject) -> QWebEngineProfile:
    """Cookie và storage riêng của một tài khoản, lưu trên đĩa giữa các lần mở app."""
    profile = _profiles.get(account_id)
    if profile is None:
        root = accounts.APP_DIR / "profiles" / account_id
        profile = QWebEngineProfile(f"ElevenLabs_{account_id}", parent)
        profile.setPersistentStoragePath(str(root / "storage"))
        profile.setCachePath(str(root / "cache"))
        profile.setPersistentCookiesPolicy(QWebEngineProfile.ForcePersistentCookies)
        # Google refuses OAuth in "embedded" browsers: look like plain Chrome.
        profile.setHttpUserAgent(re.sub(r"\s*QtWebEngine/\S+", "", profile.httpUserAgent()))
        hook = QWebEngineScript()  # lets voice_preload_script call the API like the page does
        hook.setName("xi-auth")
        hook.setSourceCode(AUTH_HOOK)
        hook.setInjectionPoint(QWebEngineScript.DocumentCreation)
        hook.setWorldId(QWebEngineScript.MainWorld)
        profile.scripts().insert(hook)
        cookie_tracker(profile)
        _profiles[account_id] = profile
    return profile


class BrowserPage(QWebEnginePage):
    """Popup đăng nhập (Google/Apple) mở thành cửa sổ thật, cùng profile."""

    def __init__(self, profile: QWebEngineProfile, parent=None) -> None:
        super().__init__(profile, parent)
        self.popups: list[QWebEngineView] = []
        self.loadFinished.connect(lambda _ok: cookie_tracker(self.profile()).ensure_loaded())

    def createWindow(self, _window_type):  # type: ignore[override]
        popup = QWebEngineView()
        popup.setAttribute(Qt.WA_DeleteOnClose)
        popup_page = BrowserPage(self.profile(), popup)
        popup.setPage(popup_page)
        popup.setWindowTitle("Đăng nhập ElevenLabs")
        popup.resize(920, 760)
        popup.show()
        self.popups.append(popup)
        popup.destroyed.connect(lambda: self.popups.remove(popup) if popup in self.popups else None)
        return popup_page
