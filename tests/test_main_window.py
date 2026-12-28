import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QObject, QUrl, Signal
from PySide6.QtWidgets import QApplication

app = QApplication.instance() or QApplication([])

import accounts
import browser
import main_window
from main_window import MainWindow


@pytest.fixture
def config(tmp_path, monkeypatch):
    monkeypatch.setattr(accounts, "APP_DIR", tmp_path / "appdata")
    monkeypatch.setattr(browser, "_profiles", {})
    path = tmp_path / "accounts.json"
    path.write_text(json.dumps({"accounts": [
        {"email": "one@x.com", "password": "p1"},
        {"email": "two@x.com", "password": "p2"},
    ]}), encoding="utf-8")
    return path


def make(path) -> MainWindow:
    return MainWindow(path, start_url="about:blank")


def test_combo_lists_config_accounts(config):
    window = make(config)
    assert [window.combo.itemText(i) for i in range(window.combo.count())] == ["one@x.com", "two@x.com"]
    assert window.page.profile() is browser.profile_for(accounts.account_id_for("one@x.com"), window)


def test_switch_account_changes_profile(config):
    window = make(config)
    first_autofill = window.autofill
    window.combo.setCurrentIndex(1)
    two = accounts.account_id_for("two@x.com")
    assert window.page.profile() is browser.profile_for(two, window)
    assert window.autofill is not first_autofill
    assert window.autofill._credentials() == ("two@x.com", "p2")
    assert accounts.load_last() == two


def test_last_account_restored(config):
    accounts.save_last(accounts.account_id_for("two@x.com"))
    assert make(config).combo.currentText() == "two@x.com"


def test_config_problem_shown(tmp_path, monkeypatch):
    monkeypatch.setattr(accounts, "APP_DIR", tmp_path / "appdata")
    bad = tmp_path / "accounts.json"
    bad.write_text("{oops", encoding="utf-8")
    window = make(bad)
    assert window.combo.count() == 0
    assert "không đọc được" in window.config_label.text()


def test_reload_config_keeps_selection(config):
    window = make(config)
    window.combo.setCurrentIndex(1)
    config.write_text(json.dumps({"accounts": [
        {"email": "new@x.com", "password": "n"},
        {"email": "two@x.com", "password": "changed"},
    ]}), encoding="utf-8")
    window.reload_config()
    assert window.combo.currentText() == "two@x.com"
    assert window.autofill._credentials() == ("two@x.com", "changed")


def test_partial_config_problem_stays_visible(tmp_path, monkeypatch):
    monkeypatch.setattr(accounts, "APP_DIR", tmp_path / "appdata")
    monkeypatch.setattr(browser, "_profiles", {})
    path = tmp_path / "accounts.json"
    path.write_text(json.dumps({"accounts": [
        {"email": "one@x.com", "password": "p"}, {"email": "ONE@x.com", "password": "q"},
    ]}), encoding="utf-8")
    window = make(path)
    assert window.combo.count() == 1
    assert "ONE@x.com" in window.config_label.text()


def test_config_problem_survives_autofill_status(tmp_path, monkeypatch):
    monkeypatch.setattr(accounts, "APP_DIR", tmp_path / "appdata")
    monkeypatch.setattr(browser, "_profiles", {})
    path = tmp_path / "accounts.json"
    path.write_text(json.dumps({"accounts": [
        {"email": "one@x.com", "password": "p"}, {"email": "ONE@x.com", "password": "q"},
    ]}), encoding="utf-8")
    window = make(path)
    window.autofill.status_changed.emit("Đăng nhập ElevenLabs: đã gửi email và mật khẩu…")
    assert "ONE@x.com" in window.config_label.text()
    assert "đã gửi" in window.status_label.text()


def test_manual_profile_has_no_autofill(tmp_path, monkeypatch):
    monkeypatch.setattr(accounts, "APP_DIR", tmp_path / "appdata")
    monkeypatch.setattr(browser, "_profiles", {})
    bad = tmp_path / "accounts.json"
    bad.write_text("{oops", encoding="utf-8")
    window = make(bad)
    assert window.autofill is None
    assert "không đọc được" in window.config_label.text()


def test_signed_in_status_from_url(config):
    from PySide6.QtCore import QUrl

    window = make(config)
    window.status_label.setText("…")
    window._refresh_signed_in(QUrl("https://elevenlabs.io/app"))  # may still redirect to sign-in
    assert window.status_label.text() == "…"
    window._refresh_signed_in(QUrl("https://elevenlabs.io/app/home"))  # SPA navigation, no load
    assert "Đã đăng nhập" in window.status_label.text()


def test_apply_config_saves_and_reloads(config):
    import time

    from accounts import Account, account_id_for, load_accounts
    from totp import totp

    window = make(config)
    secret = "JBSWY3DPEHPK3PXP"
    rows = [Account(account_id_for("new@x.com"), "new@x.com", "np", secret)]
    window.apply_config(rows)
    assert load_accounts(config)[0] == rows
    assert [window.combo.itemText(i) for i in range(window.combo.count())] == ["new@x.com"]
    before = totp(secret)
    code = window.autofill._otp()
    assert code in {before, totp(secret, time.time())}


def test_otp_empty_without_secret(config):
    assert make(config).autofill._otp() == ""


def test_tts_controls_initial_state(config):
    from tts_setup import PRESETS

    window = make(config)
    assert window.lang_combo.count() == 130 and window.lang_combo.currentData() is None
    assert window.preset_combo.count() == len(PRESETS)
    assert not window.voice_combo.isEnabled()  # pick the target language first
    assert not window.apply_button.isEnabled()


def test_choose_language_enables_voice_and_saves(config):
    window = make(config)
    window.lang_combo.setCurrentIndex(window.lang_combo.findData("Vietnamese"))
    assert window.voice_combo.isEnabled() and window.apply_button.isEnabled()
    assert window.voice_combo.count() == 1 and window.voice_combo.currentData() == ""  # Auto-select
    assert accounts.load_tts()["language"] == "Vietnamese"


def _preloaded(window, voices, failed=()):
    window._on_preloaded("preloaded", {"voices": voices, "failed": list(failed)})


def test_voice_list_fills_combo(config):
    window = make(config)
    window.lang_combo.setCurrentIndex(window.lang_combo.findData("Vietnamese"))
    _preloaded(window, {"Vietnamese": {"library": ["Minh Khoi - Natural Storyteller"], "default": ["Roger - Laid-Back"]}})
    items = [(window.voice_combo.itemText(i), window.voice_combo.itemData(i)) for i in range(window.voice_combo.count())]
    assert items[0][1] == ""
    assert ("Minh Khoi - Natural Storyteller", "Minh Khoi - Natural Storyteller") in items
    assert ("Roger - Laid-Back (mặc định)", "Roger - Laid-Back") in items


def test_tts_config_restored(config):
    window = make(config)
    window.lang_combo.setCurrentIndex(window.lang_combo.findData("Vietnamese"))
    window.preset_combo.setCurrentIndex(window.preset_combo.findData("Phim tài liệu"))
    _preloaded(window, {"Vietnamese": {"library": ["Minh Khoi - Natural Storyteller"], "default": []}})
    window.voice_combo.setCurrentIndex(window.voice_combo.findData("Minh Khoi - Natural Storyteller"))
    assert accounts.load_tts() == {"language": "Vietnamese", "preset": "Phim tài liệu",
                                   "voice": "Minh Khoi - Natural Storyteller"}
    again = make(config)
    assert again.lang_combo.currentData() == "Vietnamese"
    assert again.preset_combo.currentData() == "Phim tài liệu"
    assert again.voice_combo.currentData() == "Minh Khoi - Natural Storyteller"


def test_changing_language_resets_voice(config):
    window = make(config)
    window.lang_combo.setCurrentIndex(window.lang_combo.findData("Vietnamese"))
    _preloaded(window, {"Vietnamese": {"library": ["Minh Khoi - Natural Storyteller"], "default": []}})
    window.voice_combo.setCurrentIndex(1)
    window.lang_combo.setCurrentIndex(window.lang_combo.findData("Japanese"))
    assert window.voice_combo.count() == 1 and accounts.load_tts()["voice"] == ""


def test_settings_result_reports_model_and_effects(config):
    window = make(config)
    window.lang_combo.setCurrentIndex(window.lang_combo.findData("Vietnamese"))
    window._on_settings("settings-done", {"model": "Eleven Multilingual v2", "effects": ["Reverb"]})
    text = window.status_label.text()
    assert "Eleven Multilingual v2" in text and "Reverb" in text


def test_settings_result_ok(config):
    window = make(config)
    window.lang_combo.setCurrentIndex(window.lang_combo.findData("Vietnamese"))
    window._on_settings("settings-done", {"model": "Eleven v4", "effects": []})
    assert "Vietnamese" in window.status_label.text() and "⚠" not in window.status_label.text()


def _pick_language(window, language):
    window.lang_combo.setCurrentIndex(window.lang_combo.findData(language))


def test_cached_voices_shown_at_start(config):
    accounts.save_tts({"language": "Vietnamese", "preset": "Phim tài liệu", "voice": ""})
    accounts.save_voice_caches({"Vietnamese": {"library": ["Minh Khoi - Natural Storyteller"], "default": []}})
    window = make(config)
    assert window.voice_combo.findData("Minh Khoi - Natural Storyteller") > 0


def test_language_change_uses_cache_without_page_jobs(config, monkeypatch):
    accounts.save_voice_caches({"Japanese": {"library": ["Aiko - Calm"], "default": []}})
    window = make(config)
    jobs = []
    monkeypatch.setattr(window, "_run", lambda *a: jobs.append(a))
    monkeypatch.setattr(window, "preload_voices", lambda: jobs.append("preload"))
    _pick_language(window, "Japanese")
    assert window.voice_combo.findData("Aiko - Calm") > 0 and jobs == []
    _pick_language(window, "Vietnamese")  # nothing cached yet: still no page action
    assert window.voice_combo.count() == 1 and jobs == []


def test_preloaded_voices_cached_for_every_language(config):
    accounts.save_voice_caches({"Welsh": {"library": ["Old - Voice"], "default": []}})
    window = make(config)
    _pick_language(window, "Japanese")
    _preloaded(window, {"Vietnamese": {"library": ["Minh Khoi - Natural Storyteller"], "default": []},
                        "Japanese": {"library": ["Riku - Deep & Calm Male"], "default": ["George - Storyteller"]}},
               failed=["Welsh"])
    assert accounts.load_voice_cache("Vietnamese") == {"library": ["Minh Khoi - Natural Storyteller"], "default": []}
    assert accounts.load_voice_cache("Welsh") == {"library": ["Old - Voice"], "default": []}  # failed: kept
    assert window.voice_combo.findData("Riku - Deep & Calm Male") > 0  # current language refreshed
    assert "2" in window.status_label.text() and "Welsh" in window.status_label.text()


class FakeRunner(QObject):
    finished = Signal(str, dict)
    progress = Signal(str)
    made = []

    def __init__(self, page, script, done, parent=None, **kwargs):
        super().__init__(parent)
        self.script, self.done, self.kwargs, self.started = script, done, kwargs, False
        FakeRunner.made.append(self)

    def start(self):
        self.started = True

    def stop(self):
        pass


def test_voices_preloaded_once_after_sign_in(config, monkeypatch):
    monkeypatch.setattr(main_window, "StepRunner", FakeRunner)
    FakeRunner.made = []
    window = make(config)
    window._refresh_signed_in(QUrl("https://elevenlabs.io/app/sign-in"))
    assert FakeRunner.made == []
    home = QUrl("https://elevenlabs.io/app/home")
    window._refresh_signed_in(home)
    window._refresh_signed_in(QUrl(main_window.TTS_URL))
    assert len(FakeRunner.made) == 1 and FakeRunner.made[0].started
    runner = FakeRunner.made[0]
    assert "shared-voices" in runner.script() and runner.kwargs["on_page"](home)
    runner.finished.emit("left-page", {})  # signed out mid-way: try again next time
    window._refresh_signed_in(home)
    assert len(FakeRunner.made) == 2


def test_reload_voices_button_always_available(config, monkeypatch):
    window = make(config)
    calls = []
    monkeypatch.setattr(window, "preload_voices", lambda: calls.append(1))
    assert window.load_voices_button.isEnabled()  # no target language needed: it loads them all
    window.load_voices_button.click()
    assert calls == [1]


def test_reload_voices_needs_sign_in(config):
    window = make(config)  # about:blank: not signed in
    window.preload_voices()
    assert window._preloader is None and "đăng nhập" in window.status_label.text()


def test_profile_remembers_page_api_token(config):
    from PySide6.QtWebEngineCore import QWebEngineScript
    from tts_setup import AUTH_HOOK

    scripts = browser.profile_for("someone", app).scripts().find("xi-auth")
    assert len(scripts) == 1 and scripts[0].sourceCode() == AUTH_HOOK
    assert scripts[0].injectionPoint() == QWebEngineScript.DocumentCreation
    assert scripts[0].worldId() == QWebEngineScript.MainWorld


def test_auto_apply_after_sign_in_survives_synchronous_url_change(config, monkeypatch):
    # Real run: Qt emits urlChanged inside setUrl, before apply_tts marked itself pending.
    window = make(config)
    _pick_language(window, "Vietnamese")
    window._start_url = None
    current = [QUrl("https://elevenlabs.io/app/home")]
    monkeypatch.setattr(window.page, "url", lambda: current[0])

    def set_url(url):
        current[0] = url
        window._refresh_signed_in(url)

    monkeypatch.setattr(window.page, "setUrl", set_url)
    monkeypatch.setattr(window, "preload_voices", lambda url=None: None)
    runs = []
    monkeypatch.setattr(window, "_run", lambda script, done, on_finished: runs.append(done))
    window._refresh_signed_in(current[0])
    assert runs == [{"settings-done"}]


SRT = "1\n00:00:01,000 --> 00:00:02,000\n[whispers] Xin chào.\n\n2\n00:00:02,500 --> 00:00:04,000\nHẹn gặp lại.\n"


class FakeJob(QObject):
    progress = Signal(str)
    finished = Signal(str, str)
    made = []

    def __init__(self, page, parts, parent=None, **kwargs):
        super().__init__(parent)
        self.page, self.parts, self.started, self.stopped = page, parts, False, False
        self.kwargs = kwargs
        FakeJob.made.append(self)

    def start(self):
        self.started = True

    def stop(self):
        self.stopped = True


@pytest.fixture
def srt_window(config, tmp_path, monkeypatch):
    monkeypatch.setattr(main_window, "VoiceJob", FakeJob)
    FakeJob.made = []
    window = make(config)
    srt = tmp_path / "video.srt"
    srt.write_text(SRT, encoding="utf-8")
    window.asked, window.warned, window.applied = [], [], []
    monkeypatch.setattr(window, "_confirm", lambda text: window.asked.append(text) or True)
    monkeypatch.setattr(window, "_warn", lambda text: window.warned.append(text))
    monkeypatch.setattr(window, "apply_tts", lambda: window.applied.append(1))
    return window, srt


def test_srt_button_needs_target_language(config):
    window = make(config)
    assert not window.srt_button.isEnabled()
    _pick_language(window, "Vietnamese")
    assert window.srt_button.isEnabled()


def test_invalid_subtitle_lists_errors_and_does_nothing(srt_window):
    window, srt = srt_window
    _pick_language(window, "Vietnamese")
    srt.write_text(SRT.replace("[whispers]", "[whispers"), encoding="utf-8")
    window.start_srt(srt)
    assert window.warned and "Câu 1" in window.warned[0]
    assert window.asked == [] and window.applied == [] and FakeJob.made == []


def test_subtitle_confirmed_applies_settings_then_starts_job(srt_window):
    window, srt = srt_window
    _pick_language(window, "Vietnamese")
    window.start_srt(srt)
    assert "2 câu" in window.asked[0] and str(srt.parent / "video") in window.asked[0]
    assert window.applied == [1] and FakeJob.made == []  # settings first
    window._on_settings("settings-done", {"model": "Eleven v4", "effects": []})  # Auto-select: no voice step
    job = FakeJob.made[0]
    assert job.started and [p.text for p in job.parts] == ["[whispers] Xin chào.", "Hẹn gặp lại."]
    assert [p.path for p in job.parts] == [srt.parent / "video" / "1.mp3", srt.parent / "video" / "2.mp3"]
    assert window.srt_button.text() == "Dừng tạo voice" and not window.apply_button.isEnabled()
    job.finished.emit("done", "Đã đủ 2 file mp3")
    assert "Đã đủ" in window.status_label.text() and window.srt_button.text() == "Tạo voice từ phụ đề…"
    assert window.apply_button.isEnabled()


def test_subtitle_job_starts_after_voice_is_selected(srt_window):
    window, srt = srt_window
    _pick_language(window, "Vietnamese")
    window.start_srt(srt)
    window._on_voice_selected("voice-done", {}, "base", "Minh Khoi")
    assert FakeJob.made and FakeJob.made[0].started


def test_subtitle_declined_does_nothing(srt_window, monkeypatch):
    window, srt = srt_window
    _pick_language(window, "Vietnamese")
    monkeypatch.setattr(window, "_confirm", lambda text: False)
    window.start_srt(srt)
    assert window.applied == [] and window._srt_plan is None


def test_failed_settings_cancel_subtitle_job(srt_window):
    window, srt = srt_window
    _pick_language(window, "Vietnamese")
    window.start_srt(srt)
    window._on_settings("failed", {"last": "loading"})
    assert window._srt_plan is None and FakeJob.made == []
    assert "Chưa tạo voice" in window.status_label.text()


def test_srt_button_stops_running_job(srt_window):
    window, srt = srt_window
    _pick_language(window, "Vietnamese")
    window.start_srt(srt)
    window._on_settings("settings-done", {"model": "Eleven v4", "effects": []})
    window.srt_button.click()  # now "Dừng tạo voice"
    assert FakeJob.made[0].stopped


def _running_job(window, srt):
    _pick_language(window, "Vietnamese")
    window.start_srt(srt)
    window._on_settings("settings-done", {"model": "Eleven v4", "effects": []})
    return FakeJob.made[-1]


def test_out_of_credits_switches_to_next_account_and_resumes(srt_window):
    window, srt = srt_window
    job = _running_job(window, srt)
    assert window.combo.currentText() == "one@x.com"
    first_page = window.page
    job.finished.emit("quota", "câu 2: Hết credit: còn 0, câu này cần 12.")
    # Next configured account, same subtitle, same settings: nothing to choose again.
    assert window.combo.currentText() == "two@x.com" and window.page is not first_page
    assert "one@x.com" in window.status_label.text() and "two@x.com" in window.status_label.text()
    assert window.lang_combo.currentData() == "Vietnamese"
    assert window.srt_button.text() == "Dừng tạo voice"  # still busy while the next account signs in
    window._on_settings("settings-done", {"model": "Eleven v4", "effects": []})  # auto-apply after sign-in
    resumed = FakeJob.made[-1]
    assert resumed is not job and resumed.started and resumed.page is window.page
    assert resumed.parts == job.parts  # cues with an mp3 already are skipped by the job itself


def test_out_of_credits_on_every_account_stops(srt_window):
    window, srt = srt_window
    _running_job(window, srt).finished.emit("quota", "câu 2: hết credit")
    window._on_settings("settings-done", {"model": "Eleven v4", "effects": []})
    FakeJob.made[-1].finished.emit("quota", "câu 5: hết credit")
    assert window.combo.currentText() == "two@x.com"  # no account left to try
    assert "Hết credit ở tất cả 2 tài khoản" in window.status_label.text()
    assert window._srt_plan is None and window.srt_button.text() == "Tạo voice từ phụ đề…"


def test_manual_account_switch_cancels_subtitle_job(srt_window):
    window, srt = srt_window
    job = _running_job(window, srt)
    window.combo.setCurrentIndex(1)
    assert job.stopped and window._srt_plan is None


@pytest.fixture
def empty_config(tmp_path, monkeypatch):
    monkeypatch.setattr(accounts, "APP_DIR", tmp_path / "appdata")
    monkeypatch.setattr(browser, "_profiles", {})
    path = tmp_path / "accounts.json"
    path.write_text(json.dumps({"accounts": []}), encoding="utf-8")
    return path


HOME = "https://elevenlabs.io/app/home"


def test_manual_sign_in_saved_to_config_without_secret(empty_config):
    window = make(empty_config)
    assert window._current_id == main_window.MANUAL_PROFILE
    page = window.page
    window._on_typed(json.dumps(["me@x.com", "pw1"]))  # what the user typed on the sign-in page
    window._refresh_signed_in(QUrl(HOME))
    saved = json.loads(empty_config.read_text(encoding="utf-8"))["accounts"]
    assert saved == [{"email": "me@x.com", "password": "pw1", "totp_secret": ""}]
    assert window.combo.currentText() == "me@x.com" and window.page is page  # stays signed in, no reload
    assert accounts.load_last() == accounts.account_id_for("me@x.com")
    assert "me@x.com" in window.status_label.text() and not window.config_label.isVisible()


def test_manual_sign_in_of_known_account_updates_password_keeps_secret(config, monkeypatch):
    window = make(config)
    window._current_id = main_window.MANUAL_PROFILE  # e.g. signed in by hand on the spare profile
    raw = json.loads(config.read_text(encoding="utf-8"))
    raw["accounts"][1]["totp_secret"] = "JBSWY3DPEHPK3PXP"
    config.write_text(json.dumps(raw), encoding="utf-8")
    window._on_typed(json.dumps(["TWO@x.com", "new-pass"]))
    window._refresh_signed_in(QUrl(HOME))
    saved = json.loads(config.read_text(encoding="utf-8"))["accounts"]
    assert len(saved) == 2 and saved[1] == {"email": "two@x.com", "password": "new-pass", "totp_secret": "JBSWY3DPEHPK3PXP"}


def test_manual_sign_in_without_typed_password_saves_nothing(empty_config):
    window = make(empty_config)
    window._on_typed(json.dumps(["me@x.com", ""]))  # e.g. "Sign in with Google"
    window._refresh_signed_in(QUrl(HOME))
    assert json.loads(empty_config.read_text(encoding="utf-8"))["accounts"] == []


def test_configured_account_never_captures_typing(config):
    window = make(config)
    window._on_typed(json.dumps(["one@x.com", "typed"]))
    window._refresh_signed_in(QUrl(HOME))
    assert json.loads(config.read_text(encoding="utf-8"))["accounts"][0]["password"] == "p1"


def test_subtitle_job_keeps_the_configured_voice(srt_window):
    window, srt = srt_window
    accounts.save_voice_caches({"Vietnamese": {"library": ["Tung Dang - Deep, Warm and Resonant"], "default": []}})
    _pick_language(window, "Vietnamese")
    window.voice_combo.setCurrentIndex(window.voice_combo.findData("Tung Dang - Deep, Warm and Resonant"))
    window.start_srt(srt)
    window._on_voice_selected("voice-done", {}, "base", "Tung Dang - Deep, Warm and Resonant")
    assert FakeJob.made[-1].kwargs["voice"] == "Tung Dang - Deep, Warm and Resonant"


def _fake_session_json(email: str) -> str:
    return json.dumps({
        "format": "elevenlabs-session-v1",
        "version": 1,
        "url": "https://elevenlabs.io",
        "email": email,
        "cookies": [
            {"name": "GCLB", "value": "x", "domain": "elevenlabs.io", "path": "/", "secure": True, "httpOnly": True}
        ],
        "firebase_local_storage": [{
            "fbase_key": "firebase:authUser:KEY:[DEFAULT]",
            "value": {"uid": "u1", "email": email, "stsTokenManager": {"refreshToken": "rt", "accessToken": "at"}},
        }],
        "local_storage": {"k": "v"},
    })


def test_import_cookie_only_warns_and_does_not_call_transfer(config, monkeypatch):
    window = make(config)
    warns, calls = [], []
    monkeypatch.setattr(window, "_warn_session", warns.append)
    monkeypatch.setattr(window._session_transfer, "import_into", lambda *a: calls.append(a))
    cookie_only = json.dumps({
        "url": "https://elevenlabs.io",
        "cookies": [{"name": "GCLB", "value": "1", "domain": "elevenlabs.io", "path": "/"}],
    })
    window.import_session_payloads([("j2team.json", cookie_only)])
    assert calls == []
    assert len(warns) == 1 and "firebaseLocalStorageDb" in warns[0]


def test_import_multiple_sessions_registers_accounts_and_switches_profile(config, monkeypatch):
    window = make(config)
    warns, imported = [], []
    monkeypatch.setattr(window, "_warn_session", warns.append)

    def fake_import(profile, bundle, on_done):
        imported.append((profile, bundle.email))
        on_done(True, "ok")

    monkeypatch.setattr(window._session_transfer, "import_into", fake_import)
    window.import_session_payloads([
        ("acc1.json", _fake_session_json("three@x.com")),
        ("acc2.json", _fake_session_json("four@x.com")),
    ])
    assert warns == []
    assert [email for _, email in imported] == ["three@x.com", "four@x.com"]
    assert imported[0][0] is not imported[1][0]  # isolated profiles per account
    saved = json.loads(config.read_text(encoding="utf-8"))["accounts"]
    assert [row["email"] for row in saved] == ["one@x.com", "two@x.com", "three@x.com", "four@x.com"]
    assert saved[2] == {"email": "three@x.com", "password": "", "totp_secret": ""}
    assert window.combo.currentText() == "three@x.com"
    assert "2 tài khoản" in window.status_label.text()


def test_import_existing_account_keeps_password_and_totp_secret(config, monkeypatch):
    raw = json.loads(config.read_text(encoding="utf-8"))
    raw["accounts"][1]["totp_secret"] = "JBSWY3DPEHPK3PXP"
    config.write_text(json.dumps(raw), encoding="utf-8")
    window = make(config)
    monkeypatch.setattr(window, "_warn_session", lambda _t: None)
    monkeypatch.setattr(window._session_transfer, "import_into", lambda _p, _b, cb: cb(True, "ok"))
    window.import_session_payloads([("two.json", _fake_session_json("TWO@x.com"))])
    saved = json.loads(config.read_text(encoding="utf-8"))["accounts"]
    assert len(saved) == 2
    assert saved[1] == {"email": "two@x.com", "password": "p2", "totp_secret": "JBSWY3DPEHPK3PXP"}
    assert window.combo.currentText() == "two@x.com"


def test_export_session_reports_not_signed_in_when_empty(config, monkeypatch):
    window = make(config)
    warns = []
    monkeypatch.setattr(window, "_warn_session", warns.append)
    monkeypatch.setattr(
        window._session_transfer,
        "export_from",
        lambda _p, _page, _email, cb: cb(None, "Tài khoản hiện tại chưa đăng nhập ElevenLabs"),
    )
    window.export_session_clipboard()
    assert warns and "chưa đăng nhập" in warns[0]
    assert not window._session_busy and window.session_button.isEnabled()


def test_custom_stability_similarity_and_voice_id_persist_and_apply(config, monkeypatch):
    window = make(config)
    _pick_language(window, "Vietnamese")
    window.stability_spin.setValue(50)
    window.similarity_spin.setValue(80)
    window.voice_id_input.setText("aN7cv9yXNrfIR87bDmyD")
    saved = accounts.load_tts()
    assert saved["stability"] == 50 and saved["similarity"] == 80
    assert saved["voice_id"] == "aN7cv9yXNrfIR87bDmyD"

    reopened = make(config)
    assert reopened.stability_spin.value() == 50
    assert reopened.similarity_spin.value() == 80
    assert reopened.voice_id_input.text() == "aN7cv9yXNrfIR87bDmyD"

    # When _on_settings finishes with Voice ID set, it resolves the Voice ID and passes 50/80 in status.
    runs = []
    monkeypatch.setattr(reopened, "_run", lambda script, done, cb: runs.append((done, cb)))
    reopened._on_settings("settings-done", {"model": "Eleven v4", "effects": []})
    assert "Stability 50%, Similarity 80%" in reopened.status_label.text()
    assert runs and runs[0][0] == {"voice-resolved", "voice-not-found"}
    # Simulate API resolved -> selects voice -> locks resolved voice name on VoiceJob.
    runs[0][1]("voice-resolved", {"name": "Ninh Đôn - Deep & Warm"})
    assert len(runs) == 2 and runs[1][0] == {"voice-done"}
    assert reopened._voice_id_names["aN7cv9yXNrfIR87bDmyD"] == "Ninh Đôn - Deep & Warm"


def test_voice_id_locks_resolved_name_in_voice_job(srt_window, monkeypatch):
    window, srt = srt_window
    _pick_language(window, "Vietnamese")
    window.stability_spin.setValue(50)
    window.similarity_spin.setValue(80)
    window.voice_id_input.setText("aN7cv9yXNrfIR87bDmyD")
    window.auto_tag_check.setChecked(True)
    assert accounts.load_tts().get("auto_tag") is True
    window.start_srt(srt)
    assert "50%" in window.asked[0] and "80%" in window.asked[0] and "aN7cv9yXNrfIR87bDmyD" in window.asked[0]
    assert "Auto-tag ElevenLabs" in window.asked[0]
    window._on_voice_selected(
        "voice-done",
        {"selected": "Ninh Đôn - Deep & Warm"},
        "base",
        "Ninh Đôn - Deep & Warm",
        voice_id="aN7cv9yXNrfIR87bDmyD",
    )
    assert FakeJob.made and FakeJob.made[-1].kwargs["voice"] == "Ninh Đôn - Deep & Warm"
    assert FakeJob.made[-1].kwargs["auto_tag"] is True


def test_render_todo_panel_tracks_progress_pause_and_resume(srt_window):
    window, srt = srt_window
    _pick_language(window, "Vietnamese")
    # Cue 1 already exists on disk: should immediately show as done (1/2).
    out_dir = srt.parent / "video"
    out_dir.mkdir()
    (out_dir / "1.mp3").write_bytes(b"MP3:1")
    window.start_srt(srt)
    assert not window.queue_panel.isHidden()
    assert window.queue_panel.done_count() == 1 and window.queue_panel.total_count() == 2
    assert window.queue_panel.state_of(1) == "done" and window.queue_panel.state_of(2) == "pending"
    assert window.queue_toggle_button.text() == "Todo (1/2)"

    window._on_settings("settings-done", {"model": "Eleven v4", "effects": []})
    job = FakeJob.made[-1]
    window._on_cue_changed(2, "running", "đang chạy Auto-tag của ElevenLabs…")
    assert window.queue_panel.state_of(2) == "running"
    assert window.queue_panel.pause_resume_button.text() == "Tạm dừng"

    # Pause -> emits paused -> button switches to "Tiếp tục"
    window.queue_panel.pause_resume_button.click()
    assert job.stopped
    job.finished.emit("paused", "Đã tạm dừng tạo voice.")
    assert window.queue_panel.pause_resume_button.text() == "Tiếp tục"
    assert window.queue_panel.pause_resume_button.isEnabled()

    # Click "Tiếp tục" -> resumes the same todo list without re-picking the file
    applied_before = len(window.applied)
    window.queue_panel.pause_resume_button.click()
    assert len(window.applied) == applied_before + 1
    assert window.queue_panel.pause_resume_button.text() == "Tạm dừng"


def test_sliders_drive_tts_values_and_preset_is_reference(config):
    window = make(config)
    _pick_language(window, "Vietnamese")
    window.preset_combo.setCurrentIndex(window.preset_combo.findData("Kể chuyện kinh dị, bí ẩn"))
    assert window.stability_slider.value() == 30 and window.similarity_slider.value() == 80
    # Moving the sliders overrides the reference preset and syncs the spinboxes.
    window.stability_slider.setValue(50)
    window.similarity_slider.setValue(85)
    assert window.stability_spin.value() == 50 and window.similarity_spin.value() == 85
    reopened = make(config)
    assert reopened.stability_slider.value() == 50 and reopened.similarity_slider.value() == 85


def test_todo_list_is_populated_before_confirm_and_kept_if_declined(srt_window, monkeypatch):
    window, srt = srt_window
    _pick_language(window, "Vietnamese")
    seen_before_confirm = {}

    def fake_confirm(text):
        seen_before_confirm["visible"] = not window.queue_panel.isHidden()
        seen_before_confirm["total"] = window.queue_panel.total_count()
        seen_before_confirm["button"] = window.queue_panel.pause_resume_button.text()
        seen_before_confirm["text"] = text
        return False

    monkeypatch.setattr(window, "_confirm", fake_confirm)
    window.start_srt(srt)
    assert seen_before_confirm["visible"] is True
    assert seen_before_confirm["total"] == 2
    assert seen_before_confirm["button"] == "Bắt đầu tạo"
    assert "1.mp3" in seen_before_confirm["text"] and "2.mp3" in seen_before_confirm["text"]
    assert window.applied == [] and window._srt_plan is None
    # Clicking "Bắt đầu tạo" on the Todo panel launches the queued render directly.
    window.queue_panel.pause_resume_button.click()
    assert window.applied == [1]
