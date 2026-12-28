"""Tự đăng nhập ElevenLabs bằng tài khoản đang chọn (port ChatGptLoginAutofill).

Selector đo ngày 2026-12-23: docs/elevenlabs-dom.md. Mỗi lần chạy script làm
một bước rồi trả trạng thái JSON; vòng lặp chạy lại mỗi LOGIN_RETRY_MS, tối đa
LOGIN_MAX_ATTEMPTS lần. App không bao giờ giải captcha: gặp hCaptcha challenge
hiện lên thì dừng và để người dùng làm trên trang.
"""
from __future__ import annotations

import json
from typing import Callable

from PySide6.QtCore import QObject, QTimer, QUrl, Signal

SIGNIN_URL = "https://elevenlabs.io/app/sign-in"
APP_URL = "https://elevenlabs.io/app"
HOST = "elevenlabs.io"
AUTH_PATHS = ("/app/sign-in", "/app/sign-up", "/app/sso")
LOGIN_RETRY_MS = 1200
LOGIN_MAX_ATTEMPTS = 20

STATUS_SIGNED_IN = "authenticated"
STATUS_VERIFICATION = "verification-required"
_FINAL = {
    STATUS_SIGNED_IN: "đã đăng nhập.",
    STATUS_VERIFICATION: (
        "nhập mã xác thực (authenticator) hoặc giải captcha ngay trên trang "
        "(thêm secret 2FA trong Config để app tự điền mã)."
    ),
    "missing-username": "tài khoản này chưa có email trong config.",
    "missing-password": (
        "config để trống mật khẩu: dùng 'Phiên / Cookie → Import phiên' hoặc đăng nhập tay (Google/Apple/SSO) trên trang."
    ),
}
_PROGRESS = {
    "submitted-password": "đã gửi email và mật khẩu",
    "waiting-password": "đang chờ ElevenLabs trả lời",
    "filled-otp": "đã điền mã 2FA, chờ nút xác nhận",
    "submitted-otp": "đã gửi mã 2FA",
    "waiting-otp": "đang chờ ElevenLabs xác nhận mã 2FA",
}


def _path(url: QUrl) -> str:
    return url.path().rstrip("/") or "/"


def is_signin_url(url: QUrl) -> bool:
    """Trang có form đăng nhập (không tính quên mật khẩu / đăng ký)."""
    return url.host().casefold() == HOST and _path(url) == "/app/sign-in"


def is_signed_in_url(url: QUrl) -> bool:
    path = _path(url)
    return (
        url.host().casefold() == HOST
        and (path == "/app" or path.startswith("/app/"))
        and not path.startswith(AUTH_PATHS)
    )


def login_script(
    email: str,
    password: str,
    *,
    otp: str = "",
    allow_submit: bool = True,
    allow_otp: bool = True,
) -> str:
    """Một bước đăng nhập; trang trả JSON {"status": ...}.

    ``allow_submit`` / ``allow_otp`` = False: đã gửi mật khẩu / mã 2FA một lần
    trong lượt này (trang có thể đã tải lại sau khi sai) → không điền, không bấm nữa.
    ``otp``: mã 6 số tính lúc chạy bước này; trống → để người dùng tự nhập.
    """
    return f"""
    JSON.stringify((() => {{
      // Never hand the password to another site (redirect / navigation race).
      if (location.hostname !== {json.dumps(HOST)}) return {{status: 'no-form'}};
      const email = {json.dumps(email)};
      const password = {json.dumps(password)};
      const allowSubmit = {json.dumps(allow_submit)};
      const otp = {json.dumps(otp)};
      const allowOtp = {json.dumps(allow_otp)};
      const path = location.pathname.replace(/\\/+$/, '');
      const authPaths = {json.dumps(list(AUTH_PATHS))};
      if (location.hostname === {json.dumps(HOST)} && (path === '/app' || path.startsWith('/app/'))
          && !authPaths.some((p) => path.startsWith(p))) {{
        return {{status: 'authenticated'}};
      }}
      const visible = (element) => {{
        if (!element) return false;
        const style = window.getComputedStyle(element);
        const rect = element.getBoundingClientRect();
        return style.visibility !== 'hidden' && style.display !== 'none' &&
          rect.width > 0 && rect.height > 0;
      }};
      const firstVisible = (selector) =>
        Array.from(document.querySelectorAll(selector)).find(visible) || null;
      // hCaptcha invisible is always loaded; only a shown challenge needs the user.
      if (firstVisible('iframe[src*="hcaptcha"][src*="frame=challenge"], '
          + 'iframe[src*="challenges.cloudflare.com"]')) {{
        return {{status: 'verification-required'}};
      }}
      const setValue = (field, value) => {{
        const setter = Object.getOwnPropertyDescriptor(
          window.HTMLInputElement.prototype, 'value').set;
        setter.call(field, value);
        field.dispatchEvent(new Event('input', {{bubbles: true}}));
        field.dispatchEvent(new Event('change', {{bubbles: true}}));
        field.dispatchEvent(new Event('blur', {{bubbles: true}}));
      }};
      const emailField = firstVisible('input[data-testid="sign-in-email-input"]');
      const passField = firstVisible('input[data-testid="sign-in-password-input"]');
      // 2FA step after the password: same URL, and the sign-in form stays mounted
      // underneath (real run 2026-12-23), so detect it by its own code field.
      // Code field: one input-otp style box (6 slots drawn over it) or one box per digit.
      const boxes = Array.from(document.querySelectorAll('input[maxlength="1"]')).filter(visible);
      const single = boxes.length >= 4 ? null : firstVisible(
        'input[autocomplete="one-time-code"], input[name*="otp" i], input[name*="code" i], '
        + 'input[maxlength="6"]:not([data-testid])');
      const bodyText = ((document.body && document.body.innerText) || '').toLowerCase();
      const otpWords = /authenticator|two-factor|2fa|verification code|mã xác (?:thực|minh)/;
      if (boxes.length >= 4 || single || (!passField && otpWords.test(bodyText))) {{
        if (!otp || (boxes.length < 4 && !single)) return {{status: 'verification-required'}};
        if (!allowOtp || window.__elevenOtpSubmitted) return {{status: 'waiting-otp'}};
        if (boxes.length >= 4) boxes.forEach((box, i) => setValue(box, otp[i] || ''));
        else setValue(single, otp);
        const field = boxes[0] || single;
        const labels = /^(?:(?:verify|confirm|submit|continue|next)(?: code)?|sign in|log in|xác minh|xác nhận|tiếp tục|đăng nhập)$/;
        const text = (b) => (b.innerText || b.textContent || '').replace(/\\s+/g, ' ').trim().toLowerCase();
        const buttons = Array.from(document.querySelectorAll('button')).filter((b) =>
          visible(b) && b.dataset.testid !== 'sign-in-submit-button' &&
          !/google|apple|back|quay lại/.test(text(b)));
        const button = buttons.find((b) => labels.test(text(b))) ||
          buttons.find((b) => field.form && b.form === field.form && b.type === 'submit');
        // Still disabled: React has not taken the code yet; fill again next step.
        if (button && button.disabled) return {{status: 'filled-otp'}};
        window.__elevenOtpSubmitted = true;
        if (button) setTimeout(() => button.click(), 150);  // none: the form may auto-submit
        return {{status: 'submitted-otp'}};
      }}
      if (!emailField && !passField) return {{status: 'no-form'}};
      if (!email) return {{status: 'missing-username'}};
      if (!password) return {{status: 'missing-password'}};
      // Marker on window, not the button: a re-render after a wrong password
      // must not submit again (each wrong try risks a captcha or lockout).
      if (!allowSubmit || window.__elevenAutoSubmitted) return {{status: 'waiting-password'}};
      // Never pick by type=submit: Google/Apple buttons are submit buttons too.
      const button = firstVisible('button[data-testid="sign-in-submit-button"]');
      if (!button) return {{status: 'no-form'}};
      if (emailField) setValue(emailField, email);
      if (passField) setValue(passField, password);
      if (button.disabled) return {{status: 'filled-password'}};
      window.__elevenAutoSubmitted = true;
      setTimeout(() => button.click(), 150);
      return {{status: 'submitted-password'}};
    }})());
    """


class LoginAutofill(QObject):
    """Đăng nhập ``page`` bằng ``credentials()`` mỗi khi trang tới form sign-in."""

    status_changed = Signal(str)

    def __init__(
        self,
        page,
        credentials: Callable[[], tuple[str, str]],
        parent: QObject | None = None,
        *,
        otp: Callable[[], str] = lambda: "",
        retry_ms: int = LOGIN_RETRY_MS,
        max_attempts: int = LOGIN_MAX_ATTEMPTS,
    ) -> None:
        super().__init__(parent)
        self._page = page
        self._credentials = credentials
        self._retry_ms = retry_ms
        self._max_attempts = max_attempts
        self._generation = 0
        self._attempts = 0
        self._last_status = ""
        self._submitted = False
        self._otp_submitted = False
        self._otp = otp
        self.state = ""
        page.loadFinished.connect(lambda ok: ok and self.start())
        # /app redirects to sign-in client-side: no loadFinished for that.
        page.urlChanged.connect(lambda _url: self.start())

    def _url(self) -> QUrl:
        try:
            return self._page.url()
        except RuntimeError:  # the page was deleted
            return QUrl()

    def start(self) -> None:
        if not is_signin_url(self._url()):
            return
        self._generation += 1
        self._attempts = 0
        self._last_status = ""
        self.state = ""
        self._step(self._generation)

    def stop(self) -> None:
        self._generation += 1

    def allow_submit_again(self) -> None:
        """Người dùng bấm Đăng nhập: cho gửi mật khẩu / mã 2FA thêm đúng một lần."""
        self._submitted = False
        self._otp_submitted = False

    def _step(self, generation: int) -> None:
        if generation != self._generation:
            return
        url = self._url()
        if is_signed_in_url(url):
            self._on_result(generation, json.dumps({"status": STATUS_SIGNED_IN}))
            return
        if not is_signin_url(url):  # left the form: inject nothing; urlChanged restarts
            self._generation += 1
            return
        email, password = self._credentials()
        self._attempts += 1
        try:
            self._page.runJavaScript(
                login_script(
                    email,
                    password,
                    # shortcut: code taken at step time; near the end of its 30 s window it
                    # may expire in flight (then 'failed'; press Đăng nhập for a fresh one).
                    otp=self._otp(),
                    allow_submit=not self._submitted,
                    allow_otp=not self._otp_submitted,
                ),
                0,
                lambda result, current=generation: self._on_result(current, result),
            )
        except RuntimeError:  # the page was deleted
            self._generation += 1

    def _on_result(self, generation: int, result: object) -> None:
        if generation != self._generation:
            return
        try:
            status = str(json.loads(result).get("status") or "")
        except (TypeError, ValueError, AttributeError):
            status = ""
        if status == "submitted-password":
            self._submitted = True
        if status == "submitted-otp":
            self._otp_submitted = True
        if status in _FINAL:
            self.state = status
            if status != self._last_status:
                self.status_changed.emit("Đăng nhập ElevenLabs: " + _FINAL[status])
            self._last_status = status
            self._generation += 1
            return
        if status != self._last_status and status in _PROGRESS:
            self.status_changed.emit(f"Đăng nhập ElevenLabs: {_PROGRESS[status]}…")
        self._last_status = status
        if self._attempts >= self._max_attempts:
            self.state = "failed"
            self.status_changed.emit(
                "Đăng nhập ElevenLabs: không tự hoàn tất được (sai mật khẩu / mã 2FA?); "
                "hãy kiểm tra và đăng nhập trực tiếp trên trang."
            )
            self._generation += 1
            return
        QTimer.singleShot(self._retry_ms, lambda current=generation: self._step(current))
