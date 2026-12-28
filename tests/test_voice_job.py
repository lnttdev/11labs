import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--log-level=3")

from PySide6.QtCore import QEventLoop, QTimer, QUrl
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QApplication

app = QApplication.instance() or QApplication([])

from srt_voice import Part
from tts_setup import TTS_URL
from voice_job import VoiceJob

FIXTURE = Path(__file__).parent / "fixtures" / "generate.html"


def load():
    view = QWebEngineView(); view.resize(1200, 900); view.show()
    profile = QWebEngineProfile(view)  # own profile: download signals do not leak between tests
    page = QWebEnginePage(profile, view); view.setPage(page)
    loop = QEventLoop(); page.loadFinished.connect(loop.quit)
    page.setHtml(FIXTURE.read_text(encoding="utf-8"), QUrl(TTS_URL))
    QTimer.singleShot(10000, loop.quit); loop.exec()
    page._view = view
    return page


def js(page, script):
    box = {}; loop = QEventLoop()
    page.runJavaScript(script, 0, lambda r: (box.setdefault("r", r), loop.quit()))
    QTimer.singleShot(5000, loop.quit); loop.exec()
    return box.get("r")


def run(page, todo, **kwargs):
    job = VoiceJob(page, todo, retry_ms=50, **kwargs)
    result, steps = {}, []
    loop = QEventLoop()
    job.progress.connect(steps.append)
    job.finished.connect(lambda status, message: (result.update(status=status, message=message), loop.quit()))
    job.start()
    QTimer.singleShot(30000, loop.quit); loop.exec()
    result["steps"] = steps
    return result


def parts(tmp_path, *texts):
    return [Part(i, text, tmp_path / f"v_{i:03d}.mp3") for i, text in enumerate(texts, 1)]


def generated(page):
    return json.loads(js(page, "JSON.stringify(window.generated)"))


def test_each_cue_generated_and_downloaded_in_order(tmp_path):
    page = load()
    js(page, "window.content = 'old text from last time'; 1")
    todo = parts(tmp_path, "[whispers] Một.", "[warmly] Hai.", "Ba.")
    result = run(page, todo)
    assert result["status"] == "done", result
    assert generated(page) == ["[whispers] Một.", "[warmly] Hai.", "Ba."]  # old text cleared, one cue each
    assert [p.path.read_bytes() for p in todo] == [b"MP3:h1", b"MP3:h2", b"MP3:h3"]
    assert "3" in result["message"] and str(tmp_path) in result["message"]
    # Each mp3 is in place before the next cue is generated.
    downloads = [s for s in result["steps"] if "đã tải" in s]
    assert [s.split("đã tải ")[1] for s in downloads] == ["v_001.mp3.", "v_002.mp3.", "v_003.mp3."]


def test_cues_with_an_mp3_already_are_skipped(tmp_path):
    page = load()
    todo = parts(tmp_path, "Một.", "Hai.")
    todo[0].path.write_bytes(b"MP3:done")  # from an earlier run or another account
    result = run(page, todo)
    assert result["status"] == "done" and generated(page) == ["Hai."]
    assert todo[0].path.read_bytes() == b"MP3:done" and todo[1].path.read_bytes() == b"MP3:h1"


def test_out_of_credits_before_generating_reports_quota(tmp_path):
    page = load()
    js(page, "window.credits.used = 9996; 1")  # 4 left: "Hai." fits, "Ba nữa." does not
    todo = parts(tmp_path, "Hai.", "Ba nữa.")
    result = run(page, todo)
    assert result["status"] == "quota", result
    assert generated(page) == ["Hai."] and todo[0].path.exists() and not todo[1].path.exists()
    assert "câu 2" in result["message"]


def test_quota_error_on_the_page_reports_quota(tmp_path):
    # Not measured (no account has run out yet): the API's quota_exceeded wording.
    page = load()
    js(page, "window.quotaError = true; 1")
    result = run(page, parts(tmp_path, "Một."))
    assert result["status"] == "quota" and "exceeds your quota" in result["message"]


def test_free_tier_block_stops_the_job(tmp_path):
    # Real run 2026-12-23: "Unusual activity detected ... Free tier usage has been temporarily disabled".
    page = load()
    js(page, "window.blockFree = true; 1")
    todo = parts(tmp_path, "Một.")
    result = run(page, todo)
    assert result["status"] == "error" and "Unusual activity" in result["message"]
    assert "tạm khóa gói free" in result["message"] and "Free tier usage" not in result["message"]  # short, in Vietnamese
    assert not todo[0].path.exists()


def test_mp3_folder_is_created(tmp_path):
    page = load()
    folder = tmp_path / "video"
    todo = [Part(1, "Một.", folder / "1.mp3")]
    result = run(page, todo)
    assert result["status"] == "done" and (folder / "1.mp3").read_bytes() == b"MP3:h1"


VOICE = "Tung Dang - Deep"


def pick_by_setting_text(name):
    # Stand-in for the real voice picker script (tested in test_tts_setup): just sets the selector.
    return ("JSON.stringify((() => { document.getElementById('voice').textContent = " + json.dumps(name)
            + "; return {status: 'voice-done'}; })())")


def history_voices(page):
    return json.loads(js(page, "JSON.stringify(window.history_.filter(h => h.model_id === 'eleven_v4')"
                               ".map(h => h.dialogue[0].voice_name).reverse())"))


def test_downloads_the_charged_version_not_the_exp_one(tmp_path):
    page = load()
    todo = parts(tmp_path, "Một.")
    assert run(page, todo, voice=VOICE)["status"] == "done"
    assert todo[0].path.read_bytes() == b"MP3:h1"  # x1 = eleven_v4_exp, newer in History


def test_voice_that_drifted_is_selected_again_before_generating(tmp_path):
    # Real run 2026-12-26: cues 1-6 Tung Dang, then the page switched to Roger for cue 7 onwards.
    page = load()
    js(page, "window.voiceDriftAfter = 1; 1")
    result = run(page, parts(tmp_path, "Một.", "Hai.", "Ba."), voice=VOICE, select_script=pick_by_setting_text)
    assert result["status"] == "done", result
    assert history_voices(page) == [VOICE, VOICE, VOICE]
    assert any("chọn lại giọng" in s for s in result["steps"])


def test_voice_that_cannot_be_selected_stops_the_job(tmp_path):
    page = load()
    js(page, "document.getElementById('voice').textContent = 'Roger - Laid-Back'; 1")
    todo = parts(tmp_path, "Một.")
    result = run(page, todo, voice=VOICE, select_script=lambda name: "JSON.stringify({status: 'voice-done'})")
    assert result["status"] == "error" and VOICE in result["message"] and "Roger" in result["message"]
    assert generated(page) == [] and not todo[0].path.exists()


def test_generated_with_another_voice_is_not_saved(tmp_path):
    page = load()
    js(page, "window.generateWith = 'Roger - Laid-Back'; 1")
    todo = parts(tmp_path, "Một.")
    result = run(page, todo, voice=VOICE)
    assert result["status"] == "error" and "Roger" in result["message"]
    assert not todo[0].path.exists()


def test_old_text_cleared_without_the_x_button_keeps_the_voice(tmp_path):
    # Real run 2026-12-26: the X (Clear text) dropped the speaker block, and its voice with it.
    page = load()
    js(page, "window.content = 'ádsadsđs'; 1")
    result = run(page, parts(tmp_path, "Một.", "Hai."), voice=VOICE, select_script=lambda name: "JSON.stringify({status: 'x'})")
    assert result["status"] == "done", result
    assert generated(page) == ["Một.", "Hai."] and history_voices(page) == [VOICE, VOICE]
    assert not js(page, "!!window.clearPressed")


def test_builtin_elevenlabs_auto_tag_runs_before_generate(tmp_path):
    page = load()
    js(
        page,
        r"""
        window.autoTagClicks = 0;
        const btn = document.createElement('button');
        btn.setAttribute('data-testid', 'tts-v3-enhance-button');
        btn.textContent = 'Auto-tag';
        btn.onclick = () => {
          window.autoTagClicks++;
          btn.disabled = true;
          btn.textContent = 'Loading...\nAuto-tag';
          const gen = document.querySelector('[data-testid="tts-generate"]');
          if (gen) gen.disabled = true;
          setTimeout(() => {
            window.content = '[thoughtful] ' + window.content;
            btn.disabled = false;
            btn.textContent = 'Auto-tag';
            if (gen) gen.disabled = false;
          }, 120);
        };
        document.body.appendChild(btn);
        1
        """,
    )
    todo = parts(tmp_path, "Có bao giờ bạn tự hỏi?")
    result = run(page, todo, auto_tag=True)
    assert result["status"] == "done", result
    assert js(page, "window.autoTagClicks") == 1
    assert generated(page) == ["[thoughtful] Có bao giờ bạn tự hỏi?"]
    assert any("Auto-tag" in s for s in result["steps"])
