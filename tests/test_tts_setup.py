import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--log-level=3")

from PySide6.QtCore import QEventLoop, QObject, QTimer, QUrl, Signal
from PySide6.QtWebEngineCore import QWebEnginePage
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QApplication

app = QApplication.instance() or QApplication([])

from tts_setup import (
    AUTH_HOOK, LANGUAGE_CODES, LANGUAGES, PRESETS, TTS_URL, StepRunner, is_tts_url, settings_script,
    voice_preload_script, voice_resolve_script, voice_select_script,
)

FIXTURE = Path(__file__).parent / "fixtures" / "tts.html"


def wait(ms):
    loop = QEventLoop(); QTimer.singleShot(ms, loop.quit); loop.exec()


def load():
    # A shown view: a hidden page would clamp the page's timers to ~1 s.
    view = QWebEngineView(); view.resize(1200, 900); view.show()
    page = QWebEnginePage(view); view.setPage(page)
    loop = QEventLoop(); page.loadFinished.connect(loop.quit)
    page.setHtml(FIXTURE.read_text(encoding="utf-8"), QUrl(TTS_URL))
    QTimer.singleShot(10000, loop.quit); loop.exec()
    page._view = view  # keep the view alive with the page
    return page


def js(page, script):
    box = {}; loop = QEventLoop()
    page.runJavaScript(script, 0, lambda r: (box.setdefault("r", r), loop.quit()))
    QTimer.singleShot(5000, loop.quit); loop.exec()
    return box.get("r")


def run(page, make_script, done, max_attempts=400, **kwargs):
    runner = StepRunner(page, make_script, done, retry_ms=50, max_attempts=max_attempts, **kwargs)
    result = {}
    loop = QEventLoop()
    runner.finished.connect(lambda status, data: (result.update(status=status, data=data), loop.quit()))
    runner.start()
    QTimer.singleShot(30000, loop.quit); loop.exec()
    return result


def slider(page, name):
    return js(page, f"document.querySelector('[role=slider][aria-label={name}]').getAttribute('aria-valuenow')")


def test_presets_match_user_table():
    assert PRESETS["Kể chuyện, storytelling"] == (35, 80)
    assert PRESETS["Video viral, gây tò mò"] == (30, 80)
    assert PRESETS["Tâm sự, truyền cảm hứng"] == (35, 85)
    assert PRESETS["Review sản phẩm"] == (45, 80)
    assert PRESETS["Kiến thức, giải thích"] == (50, 85)
    assert PRESETS["Tin tức, phân tích"] == (65, 85)
    assert PRESETS["Kể chuyện kinh dị, bí ẩn"] == (30, 80)
    assert PRESETS["Phim tài liệu"] == (55, 85)
    assert len(PRESETS) == 8


def test_languages_measured_list():
    assert len(LANGUAGES) == 129 and "Vietnamese" in LANGUAGES and "Baoulé" in LANGUAGES


def test_every_language_has_its_own_api_code():
    assert LANGUAGES == tuple(LANGUAGE_CODES)
    assert len(set(LANGUAGE_CODES.values())) == 129
    # Measured: the picker asks shared-voices?required_languages=ja for Japanese.
    assert LANGUAGE_CODES["Japanese"] == "ja" and LANGUAGE_CODES["Vietnamese"] == "vi"


def test_tts_url_helper():
    assert is_tts_url(QUrl(TTS_URL))
    assert not is_tts_url(QUrl("https://elevenlabs.io/app/home"))
    assert not is_tts_url(QUrl("https://evil.example/app/speech-synthesis/text-to-speech"))


def test_settings_applied():
    page = load()
    result = run(page, lambda: settings_script("Vietnamese", 35, 80), {"settings-done"})
    assert result["status"] == "settings-done"
    assert result["data"]["model"] == "Eleven v4" and result["data"]["effects"] == []
    assert slider(page, "Stability") == "0.35" and slider(page, "Similarity") == "0.8"
    assert js(page, "document.getElementById('lang').textContent") == "Vietnamese"


def test_settings_reports_effects_and_model():
    page = load()
    js(page, "document.getElementById('model').textContent = 'Eleven Multilingual v2';"
             "const b = document.createElement('button'); b.textContent = 'Reverb';"
             "document.getElementById('fxbody').prepend(b); 1")
    result = run(page, lambda: settings_script("English", 50, 75), {"settings-done"})
    assert result["data"]["model"] == "Eleven Multilingual v2"
    assert result["data"]["effects"] == ["Reverb"]


def test_settings_auto_language():
    page = load()
    js(page, "document.getElementById('lang').textContent = 'Japanese'; 1")
    result = run(page, lambda: settings_script("", 50, 75), {"settings-done"})
    assert result["status"] == "settings-done"
    assert js(page, "document.getElementById('lang').textContent") == "Auto (Recommended)"


def test_voice_select_library_voice():
    page = load()
    result = run(page, lambda: voice_select_script("Ninh Đôn – Deep & Warm"), {"voice-done"})
    assert result["status"] == "voice-done"
    assert js(page, "document.getElementById('voice').textContent") == "Ninh Đôn – Deep & Warm"


def test_voice_select_default_voice():
    page = load()
    result = run(page, lambda: voice_select_script("Sarah - Mature, Reassuring, Confident"), {"voice-done"})
    assert result["status"] == "voice-done"
    assert js(page, "document.getElementById('voice').textContent").startswith("Sarah")


def test_voice_select_unknown_gives_up():
    page = load()
    result = run(page, lambda: voice_select_script("Nobody - Ghost"), {"voice-done"}, max_attempts=25)
    assert result["status"] == "failed"


class FakePage(QObject):
    loadFinished = Signal(bool)

    def __init__(self, url=TTS_URL):
        super().__init__(); self._url = QUrl(url); self.calls = 0

    def url(self):
        return self._url

    def runJavaScript(self, script, world, callback):
        self.calls += 1
        QTimer.singleShot(0, lambda: callback(json.dumps({"status": "loading"})))


def test_runner_stops_when_page_leaves_tts():
    page = FakePage()
    runner = StepRunner(page, lambda: "x", {"done"}, retry_ms=0, max_attempts=50)
    seen = []
    runner.finished.connect(lambda s, d: seen.append(s))
    runner.start()
    page._url = QUrl("https://elevenlabs.io/app/sign-in")
    wait(100)
    assert page.calls == 1 and seen == ["left-page"]


def test_select_from_remembered_my_voices_tab_returns_to_explore():
    # Real run 2026-12-23: the picker remembers the "My voices" tab, so picking a
    # library voice must go back to "Explore".
    page = load()
    js(page, "document.getElementById('tab-mine').click(); 1")
    result = run(page, lambda: voice_select_script("Ninh Đôn – Deep & Warm"), {"voice-done"})
    assert result["status"] == "voice-done"
    assert js(page, "document.getElementById('voice').textContent") == "Ninh Đôn – Deep & Warm"


def test_narrow_window_opens_settings_panel():
    page = load()
    js(page, "window.makeNarrow(); 1")
    result = run(page, lambda: settings_script("Vietnamese", 35, 80), {"settings-done"})
    assert result["status"] == "settings-done"
    assert slider(page, "Stability") == "0.35"


def test_runner_can_run_on_other_pages():
    page = FakePage("https://elevenlabs.io/app/home")
    runner = StepRunner(page, lambda: "x", {"done"}, retry_ms=0, max_attempts=3, on_page=lambda url: True)
    seen = []
    runner.finished.connect(lambda s, d: seen.append(s))
    runner.start()
    wait(100)
    assert page.calls == 3 and seen == ["failed"]


# Fake API: the page's own fetch, answering like api.us.elevenlabs.io (measured 2026-12-23).
FAKE_API = r"""
window.requests = [];
window.fetch = (url, init) => {
  window.requests.push({url: String(url), auth: new Headers((init && init.headers) || {}).get('authorization')});
  const u = new URL(String(url)), lang = u.searchParams.get('required_languages');
  const ok = (body) => Promise.resolve(new Response(JSON.stringify(body), {status: 200}));
  if (u.pathname === '/v1/voices') return ok({voices: [
    {name: 'Roger - Laid-Back', verified_languages: [{language: 'en'}]},
    {name: 'George - Storyteller', verified_languages: [{language: 'en'}, {language: 'ja'}]}]});
  if (lang === 'vi') return ok({voices: [
    {name: 'Minh Khoi - Natural Storyteller', free_users_allowed: true},
    {name: 'Paid Voice - Custom Rate', free_users_allowed: false}]});
  if (lang === 'ja') return ok({voices: [{name: 'Riku - Deep & Calm Male ', free_users_allowed: true}]});  // real data: trailing spaces
  return Promise.resolve(new Response('{}', {status: 500}));
};
1"""


def test_auth_hook_keeps_only_elevenlabs_api_token():
    page = load()
    js(page, FAKE_API)
    js(page, AUTH_HOOK + ";1")
    js(page, "fetch('https://api.us.elevenlabs.io/v1/user', {headers: {Authorization: 'Bearer t1'}});"
             "fetch('https://evil.example/v1/x', {headers: {Authorization: 'Bearer stolen'}});"
             "fetch('https://api.elevenlabs.io.evil.example/v1/x', {headers: {Authorization: 'Bearer stolen'}}); 1")
    assert js(page, "JSON.stringify(window.__xiAuth)") == json.dumps(
        {"api": "https://api.us.elevenlabs.io", "auth": "Bearer t1"}, separators=(",", ":"))
    assert len(json.loads(js(page, "JSON.stringify(window.requests)"))) == 3  # the page's own calls still go out


def test_preload_waits_for_the_page_token():
    page = load()
    status = json.loads(js(page, voice_preload_script({"Vietnamese": "vi"}, "r1")))
    assert status["status"] == "waiting-auth"


def test_preload_lists_free_voices_for_every_language():
    page = load()
    js(page, FAKE_API + "; window.__xiAuth = {api: 'https://api.us.elevenlabs.io', auth: 'Bearer t1'}; 1")
    codes = {"Vietnamese": "vi", "Japanese": "ja", "Welsh": "cy"}
    result = run(page, lambda: voice_preload_script(codes, "r1"), {"preloaded"})
    assert result["status"] == "preloaded"
    assert result["data"]["voices"] == {
        "Vietnamese": {"library": ["Minh Khoi - Natural Storyteller"], "default": []},
        "Japanese": {"library": ["Riku - Deep & Calm Male"], "default": ["George - Storyteller"]},
    }
    assert result["data"]["failed"] == ["Welsh"]  # API error: not cached, kept for a retry
    requests = json.loads(js(page, "JSON.stringify(window.requests)"))
    assert all(r["auth"] == "Bearer t1" for r in requests)
    lists = [r["url"] for r in requests if "/v1/shared-voices" in r["url"]]
    assert len(lists) == 3 and all("include_custom_rates=false" in u for u in lists)


def test_preload_run_id_starts_a_new_round():
    page = load()
    js(page, FAKE_API + "; window.__xiAuth = {api: 'https://api.us.elevenlabs.io', auth: 'Bearer t1'}; 1")
    assert run(page, lambda: voice_preload_script({"Vietnamese": "vi"}, "r1"), {"preloaded"})["status"] == "preloaded"
    assert run(page, lambda: voice_preload_script({"Vietnamese": "vi"}, "r2"), {"preloaded"})["status"] == "preloaded"
    assert len([r for r in json.loads(js(page, "JSON.stringify(window.requests)")) if "shared-voices" in r["url"]]) == 2


def test_voice_select_clears_remembered_language_filter():
    # Real app run 2026-12-23: the picker still filtered "Japanese", so a Korean voice
    # chosen from the preloaded list was never found.
    page = load()
    js(page, "window.presetFilter('Japanese'); 1")
    result = run(page, lambda: voice_select_script("Ninh Đôn – Deep & Warm"), {"voice-done"})
    assert result["status"] == "voice-done"
    assert js(page, "document.getElementById('voice').textContent") == "Ninh Đôn – Deep & Warm"


def test_settings_expand_collapsed_language_row():
    # Real bug (2026-12-23, second account): the Language row was collapsed, the combobox missing,
    # and apply stopped at "panel-opening".
    page = load()
    js(page, "window.makeCollapsed(); 1")
    result = run(page, lambda: settings_script("Vietnamese", 35, 80), {"settings-done"})
    assert result["status"] == "settings-done", result
    assert js(page, "document.getElementById('lang').textContent") == "Vietnamese"
    assert slider(page, "Stability") == "0.35"


def test_voice_resolve_script_finds_mine_and_shared_voices():
    page = load()
    js(
        page,
        r"""
        window.__xiAuth = {api: 'https://api.us.elevenlabs.io', auth: 'Bearer t1'};
        window.fetch = (url) => {
          const u = new URL(String(url));
          const ok = (b) => Promise.resolve(new Response(JSON.stringify(b), {status: 200}));
          if (u.pathname === '/v1/voices/aN7cv9yXNrfIR87bDmyD') return ok({voice_id: 'aN7cv9yXNrfIR87bDmyD', name: 'Ninh Đôn - Deep & Warm '});
          if (u.pathname === '/v1/shared-voices' && u.searchParams.get('search') === 'shared123')
            return ok({voices: [{voice_id: 'shared123', name: 'Shared Voice - Calm'}]});
          return Promise.resolve(new Response('{}', {status: 404}));
        }; 1
        """,
    )
    r1 = run(page, lambda: voice_resolve_script("aN7cv9yXNrfIR87bDmyD", "r1"), {"voice-resolved", "voice-not-found"})
    assert r1["status"] == "voice-resolved" and r1["data"]["name"] == "Ninh Đôn - Deep & Warm"
    r2 = run(page, lambda: voice_resolve_script("shared123", "r2"), {"voice-resolved", "voice-not-found"})
    assert r2["status"] == "voice-resolved" and r2["data"]["name"] == "Shared Voice - Calm"
    r3 = run(page, lambda: voice_resolve_script("missing999", "r3"), {"voice-resolved", "voice-not-found"})
    assert r3["status"] == "voice-not-found"
