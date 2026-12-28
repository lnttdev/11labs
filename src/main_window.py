"""Cửa sổ chính: trang ElevenLabs nhúng + chọn tài khoản từ config/accounts.json
+ cấu hình Text to Speech (ngôn ngữ đích, kiểu nội dung, giọng)."""
from __future__ import annotations

import json
import time
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSlider,
    QSpinBox,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from accounts import (
    CONFIG_PATH, Account, account_id_for, load_accounts, load_last, load_tts, load_voice_cache, save_accounts, save_last,
    save_tts, save_voice_caches,
)
from accounts_dialog import AccountsDialog
from browser import BrowserPage, profile_for
from elevenlabs_login import APP_URL, SIGNIN_URL, STATUS_SIGNED_IN, LoginAutofill, is_signed_in_url, is_signin_url
from render_queue_panel import RenderQueuePanel
from session_io import (
    BROWSER_EXPORT_SNIPPET,
    COOKIE_ONLY_WARNING,
    SessionBundle,
    SessionTransfer,
    parse_sessions_json,
    safe_filename_for,
    serialize_session,
)
from srt_voice import (
    AUTO_TAG_STYLES,
    LIMIT,
    auto_tag_lines,
    chunk_text,
    parse_srt,
    plan_parts,
    strip_tags,
)
from totp import totp
from tts_setup import (
    LANGUAGE_CODES, LANGUAGES, PRESETS, TTS_URL, StepRunner, is_tts_url, settings_script,
    voice_preload_script, voice_resolve_script, voice_select_script,
)
from voice_job import DONE, PAUSED, QUOTA, VoiceJob

MANUAL_PROFILE = "manual"  # no account in config: sign in by hand on this profile
# Spare profile only: what the user types on the sign-in form, to save the account once signed in.
_READ_TYPED = """JSON.stringify(['sign-in-email-input', 'sign-in-password-input'].map((id) =>
  (document.querySelector(`input[data-testid="${id}"]`) || {}).value || ''))"""
AUTO_VOICE = "Auto-select (ElevenLabs tự chọn giọng)"
SRT_IDLE = "Tạo voice từ phụ đề…"
SRT_BUSY = "Dừng tạo voice"
_TTS_PROGRESS = {
    "loading": "đang chờ trang Text to Speech tải",
    "panel-opening": "đang mở bảng Settings",
    "language-opening": "đang chọn ngôn ngữ", "language-picked": "đang chọn ngôn ngữ",
    "language-expanding": "đang mở mục Language",
    "adjusting-stability": "đang chỉnh Stability", "adjusting-similarity": "đang chỉnh Similarity",
    "effects-opening": "đang kiểm tra Audio effects",
    "picker-opening": "đang mở danh sách giọng", "picker-loading": "đang mở danh sách giọng",
    "filter-clearing": "đang bỏ lọc ngôn ngữ cũ",
    "voice-resolving": "đang tra tên giọng từ Voice ID",
    "waiting-auth": "đang chờ phiên API của trang",
    "voice-searching": "đang tìm giọng", "voice-waiting": "đang tìm giọng",
    "voice-tab": "đang tìm giọng", "voice-picked": "đang chọn giọng",
}


class MainWindow(QMainWindow):
    def __init__(self, config_path: Path = CONFIG_PATH, *, start_url: str | None = None) -> None:
        super().__init__()
        self.setWindowTitle("ElevenLabs")
        self.resize(1280, 860)
        self._config_path = config_path
        self._start_url = start_url
        self.accounts: list[Account] = []
        self._current_id = ""
        self.page: BrowserPage | None = None
        self.autofill: LoginAutofill | None = None
        self._runner: StepRunner | None = None
        self._apply_pending = False  # apply TTS settings once the TTS page shows
        self._preloader: StepRunner | None = None  # set = this page's voice lists done or loading
        self._auto_tts_done = False  # after sign-in, go to TTS once per opened account
        self._srt_plan: list | None = None  # cues to voice: the job starts once the settings are applied
        self._srt_parts: list = []  # loaded render todo list (survives pause/stop for 1-click resume)
        self._srt_tried: set[str] = set()  # accounts used for this subtitle (out of credits: next one)
        self._voice_job: VoiceJob | None = None
        self._voice_id_names: dict[str, str] = {}  # cache voice_id -> resolved display name
        self._resolved_voice_name = ""  # active voice name locked for the running/pending VoiceJob
        self._session_transfer = SessionTransfer(self)
        self._session_busy = False
        self._typed = ("", "")  # (email, password) typed by hand on the spare profile, kept in memory only
        self._capture = QTimer(self, interval=1000)
        self._capture.timeout.connect(self._read_typed)

        self.combo = QComboBox()
        self.combo.setMinimumWidth(260)
        self.login_button = QPushButton("Đăng nhập")
        self.session_button = QPushButton("Phiên / Cookie")
        self.session_button.setToolTip(
            "Import / Export phiên đăng nhập (Firebase IndexedDB + Cookie) giữa trình duyệt khác và tool."
        )
        self._build_session_menu()
        self.reload_page_button = QPushButton("Tải lại trang")
        self.reload_config_button = QPushButton("Nạp lại config")
        self.config_button = QPushButton("Config…")
        self.status_label = QLabel()
        self.status_label.setWordWrap(True)
        # Config problems stay put: the autofill status must not overwrite them.
        self.config_label = QLabel()
        self.config_label.setWordWrap(True)
        self.config_label.setStyleSheet("color: #b45309;")
        bar = QHBoxLayout()
        bar.addWidget(QLabel("Tài khoản:"))
        bar.addWidget(self.combo)
        bar.addWidget(self.login_button)
        bar.addWidget(self.session_button)
        bar.addWidget(self.reload_page_button)
        bar.addWidget(self.reload_config_button)
        bar.addWidget(self.config_button)
        bar.addWidget(self.status_label, 1)
        self.view = QWebEngineView()
        self.queue_panel = RenderQueuePanel(self)
        self.queue_panel.setVisible(False)
        self.queue_panel.pause_requested.connect(self.pause_srt)
        self.queue_panel.resume_requested.connect(self.resume_srt)
        self.queue_panel.open_folder_requested.connect(self._open_queue_folder)
        self.queue_panel.close_requested.connect(lambda: self.queue_panel.setVisible(False))
        splitter = QSplitter(Qt.Horizontal)
        splitter.addWidget(self.view)
        splitter.addWidget(self.queue_panel)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 1)
        central = QWidget()
        layout = QVBoxLayout(central)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.addLayout(bar)
        layout.addLayout(self._build_tts_bar())
        layout.addWidget(self.config_label)
        layout.addWidget(splitter, 1)
        self.setCentralWidget(central)

        self.combo.currentIndexChanged.connect(self._on_combo)
        self.login_button.clicked.connect(self._login)
        self.reload_page_button.clicked.connect(self.view.reload)
        self.reload_config_button.clicked.connect(self.reload_config)
        self.config_button.clicked.connect(self.open_config)
        self._restore_tts()
        self.reload_config(initial=True)

    # -- text to speech: controls ---------------------------------------------
    def _build_tts_bar(self) -> QVBoxLayout:
        self.lang_combo = QComboBox()
        self.lang_combo.addItem("Chọn ngôn ngữ đích…", None)
        for language in LANGUAGES:
            self.lang_combo.addItem(language, language)
        self.preset_combo = QComboBox()
        self.preset_combo.setToolTip(
            "Preset chỉ để tham khảo điền nhanh; thông số thực tế luôn lấy theo 2 thanh trượt Stability / Similarity."
        )
        for name, (stability, similarity) in PRESETS.items():
            self.preset_combo.addItem(f"{name} — {stability}% / {similarity}%", name)
        self.stability_slider = QSlider(Qt.Horizontal)
        self.stability_slider.setRange(0, 100)
        self.stability_slider.setFixedWidth(95)
        self.stability_slider.setToolTip("Thanh trượt Stability (0–100%). Thông số áp dụng luôn lấy từ thanh trượt này.")
        self.stability_spin = QSpinBox()
        self.stability_spin.setRange(0, 100)
        self.stability_spin.setSuffix("%")
        self.stability_spin.setToolTip("Stability (0–100%), đồng bộ 2 chiều với thanh trượt bên cạnh.")
        self.similarity_slider = QSlider(Qt.Horizontal)
        self.similarity_slider.setRange(0, 100)
        self.similarity_slider.setFixedWidth(95)
        self.similarity_slider.setToolTip("Thanh trượt Similarity (0–100%). Thông số áp dụng luôn lấy từ thanh trượt này.")
        self.similarity_spin = QSpinBox()
        self.similarity_spin.setRange(0, 100)
        self.similarity_spin.setSuffix("%")
        self.similarity_spin.setToolTip("Similarity (0–100%), đồng bộ 2 chiều với thanh trượt bên cạnh.")
        self.auto_tag_check = QCheckBox("Auto-tag ElevenLabs")
        self.auto_tag_check.setToolTip(
            "Tự bấm nút 'Auto-tag' của chính trang ElevenLabs sau khi dán mỗi câu, "
            "chờ AI gắn nhãn cảm xúc [thoughtful]/[whispers]… xong rồi mới Generate."
        )
        self.voice_combo = QComboBox()
        self.voice_combo.setMinimumWidth(260)
        self.load_voices_button = QPushButton("Tải lại giọng")
        self.load_voices_button.setToolTip(
            "Tải lại giọng miễn phí của mọi ngôn ngữ từ ElevenLabs (tự chạy sau khi đăng nhập).")
        self.voice_id_input = QLineEdit()
        self.voice_id_input.setClearButtonEnabled(True)
        self.voice_id_input.setMinimumWidth(220)
        self.voice_id_input.setPlaceholderText("Hoặc dán Voice ID (vd. aN7cv9yXNrfIR87bDmyD)")
        self.voice_id_input.setToolTip(
            "Nhập Voice ID bất kỳ từ ElevenLabs (ưu tiên dùng Voice ID nếu ô này có nội dung; "
            "bấm × để quay lại chọn giọng ở danh sách bên trái)."
        )
        self.apply_button = QPushButton("Áp dụng")
        self.apply_button.setToolTip("Mở Text to Speech và đặt ngôn ngữ, Stability, Similarity, giọng.")
        self.paste_text_button = QPushButton("Dán văn bản (cắt + tag)…")
        self.paste_text_button.setToolTip(
            "Dán văn bản trực tiếp, tự cắt thành nhiều lần tạo (từng câu nhỏ hoặc theo số ký tự), "
            "tự gắn tag cảm xúc [whispers]/[curious]… rồi render 1.mp3, 2.mp3…"
        )
        self.srt_button = QPushButton(SRT_IDLE)
        self.srt_button.setStyleSheet("font-weight: 600;")
        self.srt_button.setToolTip("Chọn file .srt hoặc .txt: kiểm tra, tạo voice từng câu nhỏ thành "
                                   "1.mp3, 2.mp3… trong thư mục cạnh file phụ đề.")
        self.queue_toggle_button = QPushButton("Todo")
        self.queue_toggle_button.setToolTip("Hiện / ẩn bảng danh sách Todo render từng câu (Tạm dừng / Tiếp tục).")
        self.queue_toggle_button.clicked.connect(
            lambda: self.queue_panel.setVisible(not self.queue_panel.isVisible())
        )
        row1 = QHBoxLayout()
        row1.addWidget(QLabel("Ngôn ngữ:"))
        row1.addWidget(self.lang_combo)
        row1.addWidget(QLabel("Preset (tham khảo):"))
        row1.addWidget(self.preset_combo, 1)
        row1.addWidget(QLabel("Stability:"))
        row1.addWidget(self.stability_slider)
        row1.addWidget(self.stability_spin)
        row1.addWidget(QLabel("Similarity:"))
        row1.addWidget(self.similarity_slider)
        row1.addWidget(self.similarity_spin)
        row1.addWidget(self.auto_tag_check)

        row2 = QHBoxLayout()
        row2.addWidget(QLabel("Giọng:"))
        row2.addWidget(self.voice_combo, 1)
        row2.addWidget(self.load_voices_button)
        row2.addWidget(QLabel("Voice ID:"))
        row2.addWidget(self.voice_id_input)
        row2.addWidget(self.apply_button)
        row2.addWidget(self.paste_text_button)
        row2.addWidget(self.srt_button)
        row2.addWidget(self.queue_toggle_button)

        box = QVBoxLayout()
        box.setSpacing(4)
        box.addLayout(row1)
        box.addLayout(row2)
        return box

    def _restore_tts(self) -> None:
        config = load_tts()
        language = config.get("language") if config.get("language") in LANGUAGES else None
        preset_index = self.preset_combo.findData(config.get("preset"))
        self.lang_combo.setCurrentIndex(max(0, self.lang_combo.findData(language)) if language else 0)
        self.preset_combo.setCurrentIndex(max(0, preset_index))
        default_st, default_si = PRESETS[self.preset_combo.currentData()]
        st = config.get("stability")
        si = config.get("similarity")
        st_val = st if isinstance(st, int) and 0 <= st <= 100 else default_st
        si_val = si if isinstance(si, int) and 0 <= si <= 100 else default_si
        self._set_sliders(st_val, si_val)
        voice_id = config.get("voice_id")
        if isinstance(voice_id, str):
            self.voice_id_input.setText(voice_id.strip())
        self.auto_tag_check.setChecked(bool(config.get("auto_tag", False)))
        self._reset_voices(config.get("voice") or "")
        self.lang_combo.currentIndexChanged.connect(self._on_language_changed)
        self.preset_combo.currentIndexChanged.connect(self._on_preset_changed)
        self.stability_slider.valueChanged.connect(lambda v: self._sync_slider_spin(self.stability_spin, v))
        self.stability_spin.valueChanged.connect(lambda v: self._sync_slider_spin(self.stability_slider, v))
        self.similarity_slider.valueChanged.connect(lambda v: self._sync_slider_spin(self.similarity_spin, v))
        self.similarity_spin.valueChanged.connect(lambda v: self._sync_slider_spin(self.similarity_slider, v))
        self.auto_tag_check.toggled.connect(lambda _c: self._save_tts())
        self.voice_combo.currentIndexChanged.connect(lambda _i: self._save_tts())
        self.voice_id_input.textChanged.connect(lambda _t: self._save_tts())
        self.load_voices_button.clicked.connect(lambda: self.preload_voices())
        self.apply_button.clicked.connect(self.apply_tts)
        self.paste_text_button.clicked.connect(self.open_paste_text_dialog)
        self.srt_button.clicked.connect(self.choose_srt)

    def _set_sliders(self, stability: int, similarity: int) -> None:
        for widget, value in (
            (self.stability_slider, stability),
            (self.stability_spin, stability),
            (self.similarity_slider, similarity),
            (self.similarity_spin, similarity),
        ):
            widget.blockSignals(True)
            widget.setValue(value)
            widget.blockSignals(False)

    def _sync_slider_spin(self, peer: QSlider | QSpinBox, value: int) -> None:
        if peer.value() != value:
            peer.blockSignals(True)
            peer.setValue(value)
            peer.blockSignals(False)
        self._save_tts()

    def _on_preset_changed(self, _index: int) -> None:
        stability, similarity = PRESETS[self.preset_combo.currentData()]
        self._set_sliders(stability, similarity)
        self._save_tts()

    def _reset_voices(self, keep: str = "") -> None:
        """Auto-select + giọng miễn phí đã lưu của ngôn ngữ đích (+ giọng đã chọn); bật khi có ngôn ngữ."""
        language = self.lang_combo.currentData()
        cached = load_voice_cache(language) if language else None
        self._fill_voices(cached or {}, keep)
        has_language = language is not None
        for widget in (self.voice_combo, self.apply_button, self.paste_text_button, self.srt_button):
            widget.setEnabled(has_language)

    def _save_tts(self) -> None:
        preset = self.preset_combo.currentData()
        default_st, default_si = PRESETS[preset]
        data: dict[str, object] = {
            "language": self.lang_combo.currentData() or "",
            "preset": preset,
            "voice": self.voice_combo.currentData() or "",
        }
        st, si = self.stability_slider.value(), self.similarity_slider.value()
        if (st, si) != (default_st, default_si):
            data["stability"] = st
            data["similarity"] = si
        voice_id = self.voice_id_input.text().strip()
        if voice_id:
            data["voice_id"] = voice_id
        if self.auto_tag_check.isChecked():
            data["auto_tag"] = True
        save_tts(data)

    def _on_language_changed(self, _index: int) -> None:
        self._reset_voices()
        self._save_tts()
        language = self.lang_combo.currentData()
        if language and load_voice_cache(language) is None:
            self._set_status(f"Chưa có danh sách giọng cho {language}: app tải sẵn sau khi đăng nhập "
                             "(hoặc bấm \"Tải lại giọng\").")

    def preload_voices(self, url: QUrl | None = None) -> None:
        """Tải sẵn giọng miễn phí của mọi ngôn ngữ qua API của trang đã đăng nhập (chạy nền)."""
        if not is_signed_in_url(url or self.page.url()):
            self._set_status("Chưa tải được danh sách giọng: cần đăng nhập ElevenLabs trước.")
            return
        if self._preloader is not None:
            self._preloader.stop()
            self._preloader.deleteLater()
        run_id = str(time.time())
        self._preloader = StepRunner(
            self.page, lambda: voice_preload_script(LANGUAGE_CODES, run_id), {"preloaded"}, self,
            max_attempts=150, on_page=is_signed_in_url,
        )
        self._preloader.finished.connect(self._on_preloaded)
        self._preloader.start()

    def _on_preloaded(self, status: str, data: dict) -> None:
        voices, failed = data.get("voices", {}), data.get("failed", [])
        if status != "preloaded" or not voices:
            self._preloader = None  # retry on the next signed-in page
            if status != "left-page":  # left the app pages: just wait for the next one
                self._set_status("Không tải được danh sách giọng từ ElevenLabs; bấm \"Tải lại giọng\" để thử.")
            return
        save_voice_caches(voices)
        if self.lang_combo.currentData() in voices:
            self._fill_voices(voices[self.lang_combo.currentData()], self.voice_combo.currentData() or "")
        message = f"Đã tải sẵn giọng miễn phí cho {len(voices)} ngôn ngữ."
        if failed:
            message += f" Lỗi {len(failed)} ngôn ngữ (giữ danh sách cũ): {', '.join(failed[:5])}"
            message += "…" if len(failed) > 5 else "."
        self._set_status(message)

    def _fill_voices(self, voices: dict, keep: str) -> None:
        library, default = voices.get("library", []), voices.get("default", [])
        self.voice_combo.blockSignals(True)
        self.voice_combo.clear()
        self.voice_combo.addItem(AUTO_VOICE, "")
        for name in library:
            self.voice_combo.addItem(name, name)
        for name in default:
            if name not in library:
                self.voice_combo.addItem(f"{name} (mặc định)", name)
        if keep and self.voice_combo.findData(keep) < 0:
            self.voice_combo.addItem(keep, keep)
        self.voice_combo.setCurrentIndex(max(0, self.voice_combo.findData(keep)))
        self.voice_combo.blockSignals(False)

    # -- text to speech: page jobs ---------------------------------------------
    def _run(self, script, done: set[str], on_finished) -> None:
        if self._runner is not None:
            self._runner.stop()
            self._runner.deleteLater()
        self._runner = StepRunner(self.page, script, done, self)
        self._runner.progress.connect(
            lambda status: self._set_status(f"Text to Speech: {_TTS_PROGRESS.get(status, status)}…")
        )
        self._runner.finished.connect(on_finished)
        self._runner.start()

    def _go_to_tts(self) -> bool:
        """True nếu đang ở trang Text to Speech; không thì mở trang đó."""
        if is_tts_url(self.page.url()):
            return True
        if self._start_url:  # tests: never leave the test page
            return False
        self._set_status("Text to Speech: đang mở trang…")
        self.page.setUrl(QUrl(TTS_URL))
        return False

    def apply_tts(self) -> None:
        language = self.lang_combo.currentData()
        if not language:
            return
        self._apply_pending = True  # before navigating: Qt emits urlChanged inside setUrl
        if not self._go_to_tts():
            return
        self._apply_pending = False
        stability, similarity = self.stability_slider.value(), self.similarity_slider.value()
        self._run(lambda: settings_script(language, stability, similarity), {"settings-done"}, self._on_settings)

    def _on_settings(self, status: str, data: dict) -> None:
        if status != "settings-done":
            self._tts_failed(status, data)
            return
        stability, similarity = self.stability_slider.value(), self.similarity_slider.value()
        message = (f"Text to Speech: đã đặt {self.lang_combo.currentData()}, "
                   f"Stability {stability}%, Similarity {similarity}%.")
        model = data.get("model", "")
        if "v4" not in model.casefold():
            message += f" ⚠ Model đang là \"{model}\", không phải Eleven v4: chọn lại trên trang."
        if data.get("effects"):
            message += f" ⚠ Audio effects đang bật ({', '.join(data['effects'])}): tắt trên trang."
        self._set_status(message)
        voice_id = self.voice_id_input.text().strip()
        if voice_id:
            cached_name = self._voice_id_names.get(voice_id, "")
            if cached_name:
                self._select_voice_by_name_or_id(cached_name, voice_id, message)
            else:
                run_id = f"{time.time()}-{voice_id}"
                self._run(
                    lambda vid=voice_id, rid=run_id: voice_resolve_script(vid, rid),
                    {"voice-resolved", "voice-not-found"},
                    lambda s, d, base=message, vid=voice_id: self._on_voice_id_resolved(s, d, base, vid),
                )
            return
        self._resolved_voice_name = ""
        voice = self.voice_combo.currentData()
        if voice:
            self._run(lambda: voice_select_script(voice), {"voice-done"},
                      lambda s, d, base=message: self._on_voice_selected(s, d, base, voice))
        else:
            self._start_voice_job()

    def _on_voice_id_resolved(self, status: str, data: dict, base: str, voice_id: str) -> None:
        if status == "voice-resolved" and data.get("name"):
            resolved_name = str(data["name"]).strip()
            self._voice_id_names[voice_id] = resolved_name
            self._select_voice_by_name_or_id(resolved_name, voice_id, base)
            return
        if status == "left-page":
            self._tts_failed(status, data)
            return
        # Fallback: tìm trực tiếp bằng Voice ID trong ô tìm kiếm của Voice Picker.
        self._select_voice_by_name_or_id("", voice_id, base)

    def _select_voice_by_name_or_id(self, name: str, voice_id: str, base: str) -> None:
        label = name or f"ID {voice_id}"
        self._run(
            lambda n=name, vid=voice_id: voice_select_script(n, voice_id=vid),
            {"voice-done"},
            lambda s, d, b=base, lbl=label, vid=voice_id: self._on_voice_selected(s, d, b, lbl, voice_id=vid),
        )

    def _on_voice_selected(
        self, status: str, data: dict, base: str, voice: str, *, voice_id: str = ""
    ) -> None:
        if status != "voice-done":
            self._tts_failed(status, data, f"không chọn được giọng \"{voice}\"")
            return
        selected_name = str(data.get("selected") or "").strip() or ("" if voice.startswith("ID ") else voice)
        if voice_id and selected_name:
            self._voice_id_names[voice_id] = selected_name
        self._resolved_voice_name = selected_name
        shown = f"{selected_name} ({voice_id})" if voice_id and selected_name else (selected_name or voice)
        self._set_status(f"{base} Giọng: {shown}.")
        self._start_voice_job()

    def _tts_failed(self, status: str, data: dict, what: str = "không tự hoàn tất được") -> None:
        note = " Chưa tạo voice từ phụ đề." if self._srt_plan is not None else ""
        if self._srt_plan is not None:
            self._srt_plan = None
            self._srt_idle()
            self.queue_panel.set_job_state("paused", "Đã chuyển tài khoản")
            self.queue_panel.set_job_state("error", "Lỗi cấu hình TTS")
        if status == "left-page":
            self._set_status("Text to Speech: đã rời trang, dừng cấu hình." + note)
            return
        self._set_status(f"Text to Speech: {what} (bước cuối: {data.get('last', status)}); bấm lại để thử.{note}")

    # -- text to speech: voice from subtitles --------------------------------
    def open_paste_text_dialog(self) -> None:
        if self._voice_job is not None or self._srt_plan is not None:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Dán văn bản — Tự cắt nhiều lần tạo & Auto-tag cảm xúc")
        dialog.resize(840, 580)
        layout = QVBoxLayout(dialog)
        hint = QLabel(
            "Dán toàn bộ kịch bản vào ô dưới. <b>Mỗi dòng = 1 lần tạo = 1 file mp3 riêng</b> "
            "(<code>1.mp3</code>, <code>2.mp3</code>…). Bấm <b>Tự cắt chia đoạn</b> để tách câu / chia theo "
            "số ký tự, và bấm <b>Auto-tag cảm xúc</b> để tự gắn nhãn Eleven v4 như "
            "<code>[whispers]</code>, <code>[curious]</code>, <code>[thoughtful]</code>…"
        )
        hint.setWordWrap(True)
        layout.addWidget(hint)

        tools_bar = QHBoxLayout()
        tools_bar.addWidget(QLabel("Chế độ cắt:"))
        chunk_combo = QComboBox()
        for label, cap in (
            ("Từng câu nhỏ (1 câu = 1 mp3)", 0),
            ("Gộp ≤ 300 ký tự / lần tạo", 300),
            ("Gộp ≤ 500 ký tự / lần tạo", 500),
            ("Gộp ≤ 1.000 ký tự / lần tạo", 1000),
            ("Gộp ≤ 2.500 ký tự / lần tạo", 2500),
            ("Gộp ≤ 5.000 ký tự / lần tạo", 5000),
        ):
            chunk_combo.addItem(label, cap)
        split_btn = QPushButton("Tự cắt chia đoạn")
        tools_bar.addWidget(chunk_combo)
        tools_bar.addWidget(split_btn)
        tools_bar.addSpacing(10)
        tools_bar.addWidget(QLabel("Kiểu tag:"))
        style_combo = QComboBox()
        for style in AUTO_TAG_STYLES:
            style_combo.addItem(style, style)
        tag_btn = QPushButton("Auto-tag cảm xúc")
        clear_tag_btn = QPushButton("Xóa tag")
        tools_bar.addWidget(style_combo)
        tools_bar.addWidget(tag_btn)
        tools_bar.addWidget(clear_tag_btn)
        layout.addLayout(tools_bar)

        editor = QPlainTextEdit()
        editor.setPlaceholderText("Dán toàn bộ văn bản / kịch bản vào đây…")
        layout.addWidget(editor, 1)

        stats_label = QLabel("Số lần tạo: 0 file mp3 • Tổng: 0 ký tự")
        stats_label.setWordWrap(True)
        layout.addWidget(stats_label)

        def refresh_stats() -> None:
            raw = editor.toPlainText()
            non_empty = [ln.strip() for ln in raw.splitlines() if ln.strip()]
            if not non_empty:
                stats_label.setStyleSheet("")
                stats_label.setText("Số lần tạo: 0 file mp3 • Tổng: 0 ký tự")
                return
            cues, errs = parse_srt(raw)
            total_chars = sum(len(c.text) for c in cues)
            longest = max((len(c.text) for c in cues), default=0)
            over = [c.index for c in cues if len(c.text) > LIMIT]
            if errs or over:
                stats_label.setStyleSheet("color: #b91c1c;")
                extra = f" • Lỗi: {errs[0]}" if errs else f" • Câu vượt {LIMIT:,} ký tự: {over[:3]}"
            else:
                stats_label.setStyleSheet("color: #065f46;")
                extra = ""
            stats_label.setText(
                f"Số lần tạo: {len(cues)} file mp3 • Tổng: {total_chars:,} ký tự • "
                f"Dài nhất: {longest:,} ký tự{extra}"
            )

        editor.textChanged.connect(refresh_stats)

        def do_chunk() -> None:
            raw = editor.toPlainText()
            if not raw.strip():
                return
            cap = int(chunk_combo.currentData() or 0)
            editor.setPlainText("\n".join(chunk_text(raw, cap)))

        def do_auto_tag() -> None:
            raw = editor.toPlainText()
            if not raw.strip():
                return
            lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
            # Nếu người dùng mới dán 1 đoạn văn dài nguyên khối chưa cắt, tự cắt trước khi gắn tag.
            if len(lines) == 1 and len(lines[0]) > 160:
                lines = chunk_text(raw, int(chunk_combo.currentData() or 0))
            editor.setPlainText("\n".join(auto_tag_lines(lines, style_combo.currentData())))

        def do_clear_tags() -> None:
            raw = editor.toPlainText()
            if not raw.strip():
                return
            editor.setPlainText(strip_tags(raw))

        split_btn.clicked.connect(do_chunk)
        tag_btn.clicked.connect(do_auto_tag)
        clear_tag_btn.clicked.connect(do_clear_tags)

        actions = QHBoxLayout()
        dialog_auto_tag = QCheckBox("Dùng Auto-tag AI của trang ElevenLabs khi tạo mỗi lần")
        dialog_auto_tag.setChecked(self.auto_tag_check.isChecked())
        dialog_auto_tag.toggled.connect(self.auto_tag_check.setChecked)
        cancel_btn = QPushButton("Hủy")
        start_btn = QPushButton("Lưu .txt & Tạo voice từng lần…")
        start_btn.setStyleSheet("font-weight: 600;")
        actions.addWidget(dialog_auto_tag)
        actions.addStretch(1)
        actions.addWidget(cancel_btn)
        actions.addWidget(start_btn)
        layout.addLayout(actions)
        chosen: list[Path] = []

        def save_and_go() -> None:
            raw = editor.toPlainText().strip()
            if not raw:
                self._warn("Bạn chưa dán nội dung văn bản nào.")
                return
            cues, errs = parse_srt(raw)
            if errs:
                self._warn("Văn bản đang có lỗi định dạng tag:\n\n" + "\n".join(errs[:10]))
                return
            over = [f"Câu {c.index} ({len(c.text):,} ký tự)" for c in cues if len(c.text) > LIMIT]
            if over:
                self._warn(f"Có đoạn vượt giới hạn {LIMIT:,} ký tự ({', '.join(over[:5])}). Hãy bấm 'Tự cắt chia đoạn' trước.")
                return
            path_str, _ = QFileDialog.getSaveFileName(
                dialog,
                "Lưu file kịch bản (.txt) — thư mục mp3 sẽ tạo cùng tên bên cạnh",
                "voice_script.txt",
                "Văn bản (*.txt);;Phụ đề (*.srt);;Mọi file (*)",
            )
            if not path_str:
                return
            target = Path(path_str)
            try:
                target.write_text(raw + "\n", encoding="utf-8")
            except OSError as error:
                self._warn(f"Không lưu được file kịch bản: {error}")
                return
            chosen.append(target)
            dialog.accept()

        start_btn.clicked.connect(save_and_go)
        cancel_btn.clicked.connect(dialog.reject)
        if dialog.exec() == QDialog.Accepted and chosen:
            self.start_srt(chosen[0])

    def choose_srt(self) -> None:
        if self._voice_job is not None or self._srt_plan is not None:  # "Dừng tạo voice"
            self._srt_plan = None
            if self._voice_job is not None:
                self._voice_job.stop()
            else:
                self._srt_idle()
                self.queue_panel.set_job_state("paused")
                self._set_status("Tạo voice: đã dừng.")
            return
        path, _ = QFileDialog.getOpenFileName(self, "Chọn file phụ đề", "",
                                              "Phụ đề / lời voice (*.srt *.txt);;Mọi file (*)")
        if path:
            self.start_srt(Path(path))

    def start_srt(self, srt: Path) -> None:
        parts, errors = plan_parts(srt)
        if errors:
            shown = "\n".join(errors[:15]) + (f"\n… và {len(errors) - 15} lỗi khác." if len(errors) > 15 else "")
            self._warn(f"File phụ đề chưa hợp lệ, chưa tạo voice:\n\n{shown}")
            return
        # Liệt kê đầy đủ danh sách Todo render ra màn hình TRƯỚC khi hỏi xác nhận.
        self._srt_parts = list(parts)
        self.queue_panel.set_parts(parts)
        self.queue_panel.set_job_state("idle", "Chờ xác nhận")
        self.queue_panel.setVisible(True)
        self._refresh_queue_button()
        QApplication.processEvents()

        todo = [part for part in parts if not part.path.exists()]
        characters = sum(len(part.text) for part in todo)
        skipped = f" ({len(parts) - len(todo)} câu đã có mp3, bỏ qua)" if len(todo) < len(parts) else ""
        voice_id = self.voice_id_input.text().strip()
        voice_desc = f"Voice ID: {voice_id}" if voice_id else self.voice_combo.currentText()
        auto_tag_note = ", Auto-tag ElevenLabs: Bật" if self.auto_tag_check.isChecked() else ""
        preview_lines = []
        for part in parts[:8]:
            mark = "✓ đã có" if part.path.exists() else "⏳ sẽ tạo"
            snippet = part.text if len(part.text) <= 70 else part.text[:69] + "…"
            preview_lines.append(f"  {part.path.name} [{mark}]: {snippet}")
        if len(parts) > 8:
            preview_lines.append(f"  … và {len(parts) - 8} câu nữa (xem đầy đủ ở bảng Danh sách Todo bên phải).")
        preview_block = "\n".join(preview_lines)
        if not self._confirm(
            f"{srt.name}: {len(parts)} câu → mỗi câu một file mp3{skipped}:\n"
            f"1.mp3 … {parts[-1].path.name} trong thư mục {parts[0].path.parent}\n"
            f"Ngôn ngữ {self.lang_combo.currentData()}, Stability {self.stability_slider.value()}% / "
            f"Similarity {self.similarity_slider.value()}%, giọng: {voice_desc}{auto_tag_note}.\n"
            f"Cần khoảng {characters:,} credits; hết credit sẽ tự chuyển sang tài khoản khác trong config.\n\n"
            f"Danh sách sẽ tạo:\n{preview_block}\n\n"
            "Bắt đầu tạo voice? (Chọn No nếu muốn chỉnh thêm thanh trượt rồi bấm 'Bắt đầu tạo' ở bảng Todo.)"
        ):
            self._set_status(
                f"Đã nạp danh sách {len(parts)} câu vào bảng Todo (chưa chạy). "
                "Chỉnh thanh trượt / giọng rồi bấm 'Bắt đầu tạo' ở bảng Todo khi sẵn sàng."
            )
            return
        self.queue_panel.set_job_state("running", "Đang áp dụng cấu hình TTS…")
        self._srt_plan = parts
        self._srt_tried = {self._current_id}
        self.srt_button.setText(SRT_BUSY)
        self.paste_text_button.setEnabled(False)
        self.apply_tts()  # the job starts once language, preset and voice are set

    def pause_srt(self) -> None:
        """Tạm dừng tạo voice nhưng giữ nguyên danh sách Todo để bấm 'Tiếp tục' bất cứ lúc nào."""
        if self._voice_job is not None:
            if hasattr(self._voice_job, "pause"):
                self._voice_job.pause()
            else:
                self._voice_job.stop()
            return
        if self._srt_plan is not None:
            self._srt_plan = None
            self._srt_idle()
            self.queue_panel.set_job_state("paused", "Đã chuyển tài khoản")
            self.queue_panel.set_job_state("paused")
            self._set_status(
                f"Tạo voice: đã tạm dừng ({self.queue_panel.done_count()}/{self.queue_panel.total_count()} câu xong). "
                "Bấm 'Tiếp tục' trong danh sách Todo để chạy tiếp."
            )

    def resume_srt(self) -> None:
        """Chạy tiếp từ câu chưa có mp3 trong danh sách Todo hiện tại."""
        if self._voice_job is not None or self._srt_plan is not None or not self._srt_parts:
            return
        if not self.lang_combo.currentData():
            self._set_status("Tạo voice: chọn ngôn ngữ đích trước khi tiếp tục.")
            return
        self.queue_panel.set_parts(self._srt_parts)
        self._refresh_queue_button()
        if not self.queue_panel.has_pending():
            self.queue_panel.set_job_state("done")
            self._set_status("Tạo voice: tất cả các câu trong danh sách Todo đã có file mp3.")
            return
        self._srt_plan = list(self._srt_parts)
        self._srt_tried = {self._current_id}
        self.srt_button.setText(SRT_BUSY)
        self.paste_text_button.setEnabled(False)
        self.queue_panel.set_job_state("running", "Đang tiếp tục…")
        self.queue_panel.setVisible(True)
        self.apply_tts()

    def _open_queue_folder(self) -> None:
        folder = self.queue_panel.output_folder()
        if folder is None:
            return
        target = folder if folder.exists() else folder.parent
        if target.exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(target)))

    def _refresh_queue_button(self) -> None:
        total = self.queue_panel.total_count()
        done = self.queue_panel.done_count()
        self.queue_toggle_button.setText(f"Todo ({done}/{total})" if total else "Todo")

    def _on_cue_changed(self, cue_index: int, state: str, detail: str) -> None:
        self.queue_panel.set_cue_state(cue_index, state, detail)
        self._refresh_queue_button()

    def _start_voice_job(self) -> None:
        if self._srt_plan is None:
            return
        parts, self._srt_plan = self._srt_plan, None
        if self._runner is not None:
            self._runner.stop()
        voice_id = self.voice_id_input.text().strip()
        locked_voice = self._resolved_voice_name if voice_id else (self.voice_combo.currentData() or "")
        kwargs: dict[str, object] = {"voice": locked_voice}
        if self.auto_tag_check.isChecked():
            kwargs["auto_tag"] = True
        if voice_id:
            kwargs["select_script"] = lambda n, vid=voice_id: voice_select_script(n, voice_id=vid)
        self._voice_job = VoiceJob(self.page, parts, self, **kwargs)
        self._voice_job.progress.connect(lambda text: self._set_status(f"Tạo voice: {text}"))
        if hasattr(self._voice_job, "cue_changed"):
            self._voice_job.cue_changed.connect(self._on_cue_changed)
        self._voice_job.finished.connect(lambda status, message, p=parts: self._on_voice_job_done(status, message, p))
        self.queue_panel.set_job_state("running")
        self.srt_button.setText(SRT_BUSY)
        self.apply_button.setEnabled(False)  # the voice picker would get in the job's way
        self.paste_text_button.setEnabled(False)
        self._voice_job.start()

    def _on_voice_job_done(self, status: str, message: str, parts: list) -> None:
        if self._voice_job is not None:
            self._voice_job.deleteLater()
        self._voice_job = None
        if status == QUOTA and self._switch_account_for(parts, message):
            self.queue_panel.set_job_state("running", "Đang chuyển tài khoản khác…")
            return
        self._srt_idle()
        if status == DONE:
            self.queue_panel.set_parts(parts)
            self.queue_panel.set_job_state("done")
            self._set_status(f"Tạo voice: {message}")
        elif status == PAUSED:
            self.queue_panel.set_job_state("paused")
            self._set_status(
                f"Tạo voice: đã tạm dừng ({self.queue_panel.done_count()}/{self.queue_panel.total_count()} câu xong). "
                "Bấm 'Tiếp tục' trong danh sách Todo để chạy tiếp."
            )
        elif status == QUOTA:
            self.queue_panel.set_job_state("paused", "Hết credit ở tất cả tài khoản")
            self._set_status(f"Tạo voice dừng: Hết credit ở tất cả {len(self._srt_tried)} tài khoản ({message}). "
                             "Thêm tài khoản rồi bấm 'Tiếp tục' trong danh sách Todo: câu đã có mp3 được bỏ qua.")
        else:
            self.queue_panel.set_job_state("error", "Đã dừng")
            self._set_status(f"Tạo voice dừng: {message}")
        self._refresh_queue_button()

    def _switch_account_for(self, parts: list, reason: str) -> bool:
        """Hết credit: mở tài khoản kế tiếp chưa dùng (theo thứ tự config), tạo tiếp sau khi đăng nhập."""
        ids = [account.account_id for account in self.accounts]
        start = ids.index(self._current_id) + 1 if self._current_id in ids else 0
        nxt = next((ids[(start + i) % len(ids)] for i in range(len(ids))
                    if ids[(start + i) % len(ids)] not in self._srt_tried), None)
        if nxt is None:
            return False
        old = self._credentials(self._current_id)[0]
        self._srt_tried.add(nxt)
        self.combo.setCurrentIndex(ids.index(nxt))  # opens its page: sign-in, then the saved settings
        self._srt_plan = parts  # after the switch (opening a page drops any plan); same cues, done ones skipped
        self.srt_button.setText(SRT_BUSY)
        self._set_status(f"Tạo voice: {old} hết credit ({reason}). Chuyển sang {self._credentials(nxt)[0]}, "
                         "tạo tiếp sau khi đăng nhập…")
        return True

    def _srt_idle(self) -> None:
        self.srt_button.setText(SRT_IDLE)
        has_language = self.lang_combo.currentData() is not None
        self.apply_button.setEnabled(has_language)
        self.paste_text_button.setEnabled(has_language)

    def _confirm(self, text: str) -> bool:
        return QMessageBox.question(self, "Tạo voice từ phụ đề", text) == QMessageBox.Yes

    def _warn(self, text: str) -> None:
        QMessageBox.warning(self, "Tạo voice từ phụ đề", text)

    # -- session / cookie import & export -----------------------------------
    def _build_session_menu(self) -> None:
        menu = QMenu(self)
        menu.addAction("Import phiên từ file JSON… (chọn 1 hoặc nhiều file)", self.import_session_files)
        menu.addAction("Import phiên từ Clipboard (dán JSON)", self.import_session_clipboard)
        menu.addSeparator()
        menu.addAction("Export phiên tài khoản hiện tại…", self.export_session_file)
        menu.addAction("Copy phiên hiện tại vào Clipboard", self.export_session_clipboard)
        menu.addSeparator()
        menu.addAction("Hướng dẫn & Copy mã lấy phiên trên trình duyệt khác…", self.show_browser_export_helper)
        menu.addAction("Xóa phiên đăng nhập của tài khoản này", self.clear_current_session)
        self.session_button.setMenu(menu)

    def _warn_session(self, text: str) -> None:
        QMessageBox.warning(self, "Phiên / Cookie ElevenLabs", text)

    def _confirm_session(self, text: str) -> bool:
        return QMessageBox.question(self, "Phiên / Cookie ElevenLabs", text) == QMessageBox.Yes

    def _set_session_busy(self, busy: bool) -> None:
        self._session_busy = busy
        self.session_button.setEnabled(not busy)

    def import_session_files(self) -> None:
        if self._session_busy:
            return
        paths, _ = QFileDialog.getOpenFileNames(
            self,
            "Chọn 1 hoặc nhiều file phiên ElevenLabs",
            "",
            "Phiên JSON (*.json);;Mọi file (*)",
        )
        if not paths:
            return
        payloads: list[tuple[str, str]] = []
        read_errors: list[str] = []
        for raw_path in paths:
            p = Path(raw_path)
            try:
                payloads.append((p.name, p.read_text(encoding="utf-8-sig")))
            except OSError as error:
                read_errors.append(f"{p.name}: không đọc được ({error}).")
        self.import_session_payloads(payloads, extra_errors=read_errors)

    def import_session_clipboard(self) -> None:
        if self._session_busy:
            return
        text = QApplication.clipboard().text()
        if not text.strip():
            self._warn_session("Clipboard đang trống. Hãy Copy phiên JSON trước rồi bấm Import.")
            return
        self.import_session_payloads([("Clipboard", text)])

    def import_session_payloads(
        self,
        payloads: list[tuple[str, str]],
        *,
        extra_errors: list[str] | None = None,
    ) -> None:
        """Import 1 hoặc nhiều chuỗi JSON phiên (hỗ trợ nhiều tài khoản trong cùng 1 lượt)."""
        if self._session_busy:
            return
        valid: list[tuple[str, SessionBundle]] = []
        cookie_only: list[str] = []
        errors: list[str] = list(extra_errors or [])
        for source, raw in payloads:
            for result in parse_sessions_json(raw):
                if result.error:
                    errors.append(f"{source}: {result.error}")
                elif result.bundle is None:
                    errors.append(f"{source}: không có dữ liệu phiên.")
                elif not result.has_firebase_auth:
                    cookie_only.append(source)
                else:
                    valid.append((source, result.bundle))
        if not valid:
            if cookie_only:
                self._warn_session(COOKIE_ONLY_WARNING)
                self._set_status("Import phiên: file chỉ có cookie thuần (thiếu Firebase IndexedDB), chưa nạp.")
            else:
                self._warn_session("\n".join(errors) or "Không đọc được dữ liệu phiên hợp lệ.")
                self._set_status("Import phiên thất bại: JSON không hợp lệ.")
            return
        notes: list[str] = []
        if cookie_only:
            notes.append(f"Bỏ qua {len(cookie_only)} file chỉ chứa cookie thuần: {', '.join(cookie_only[:5])}.")
        if errors:
            notes.extend(errors[:5])
        if notes:
            self._warn_session("Một số mục không hợp lệ đã bị bỏ qua:\n\n" + "\n".join(notes))

        # Tự thêm các email mới vào config/accounts.json (nếu file chưa tồn tại hoặc hợp lệ).
        resolved: list[tuple[str, SessionBundle]] = []
        emails_to_register: list[str] = []
        for _source, bundle in valid:
            if bundle.email:
                account_id = account_id_for(bundle.email)
                emails_to_register.append(bundle.email)
            else:
                account_id = self._current_id or MANUAL_PROFILE
            resolved.append((account_id, bundle))
        self._register_imported_emails(emails_to_register)

        if self.autofill is not None:
            self.autofill.stop()
        self._set_session_busy(True)
        self._run_import_queue(resolved, index=0, ok_ids=[], ok_emails=[], failed=[])

    def _register_imported_emails(self, emails: list[str]) -> None:
        unique_emails: list[str] = []
        seen_ids: set[str] = set()
        for email in emails:
            clean = email.strip()
            if not clean:
                continue
            aid = account_id_for(clean)
            if aid not in seen_ids:
                seen_ids.add(aid)
                unique_emails.append(clean)
        if not unique_emails:
            return
        if self._config_path.is_file():
            current, problems = load_accounts(self._config_path)
            if problems:
                self._set_status(
                    f"Đã nhận phiên nhưng chưa tự ghi config vì {self._config_path.name} đang lỗi: {' '.join(problems)}"
                )
                return
        else:
            current = []
        existing_ids = {a.account_id for a in current}
        added = False
        for email in unique_emails:
            aid = account_id_for(email)
            if aid not in existing_ids:
                current.append(Account(aid, email, "", ""))
                existing_ids.add(aid)
                added = True
        if not added and self.accounts:
            return
        try:
            save_accounts(current, self._config_path)
        except OSError as error:
            self._set_status(f"Không lưu được tài khoản mới vào {self._config_path}: {error}")
            return
        self.accounts = current
        self.combo.blockSignals(True)
        self.combo.clear()
        self.combo.addItems([a.email for a in current])
        ids = [a.account_id for a in current]
        if self._current_id in ids:
            self.combo.setCurrentIndex(ids.index(self._current_id))
        self.combo.blockSignals(False)
        self.config_label.clear()
        self.config_label.setVisible(False)

    def _run_import_queue(
        self,
        queue: list[tuple[str, SessionBundle]],
        *,
        index: int,
        ok_ids: list[str],
        ok_emails: list[str],
        failed: list[str],
    ) -> None:
        if index >= len(queue):
            self._set_session_busy(False)
            if ok_ids:
                target_id = ok_ids[0]
                ids = [a.account_id for a in self.accounts]
                if target_id in ids:
                    self.combo.blockSignals(True)
                    self.combo.setCurrentIndex(ids.index(target_id))
                    self.combo.blockSignals(False)
                self._open(target_id)
                summary = (
                    f"Đã nạp phiên cho {len(ok_emails)} tài khoản ({', '.join(ok_emails[:4])}"
                    + ("…" if len(ok_emails) > 4 else "")
                    + "). Đang mở ElevenLabs…"
                )
                if failed:
                    summary += f" Lỗi {len(failed)} mục."
                self._set_status(summary)
            if failed:
                self._warn_session("Một số phiên không nạp được:\n\n" + "\n".join(failed))
            return
        account_id, bundle = queue[index]
        label = bundle.email or self._credentials(account_id)[0] or account_id
        self._set_status(f"Đang nạp phiên {index + 1}/{len(queue)}: {label}…")
        profile = profile_for(account_id, QApplication.instance())

        def on_done(ok: bool, message: str) -> None:
            if ok:
                ok_ids.append(account_id)
                ok_emails.append(label)
            else:
                failed.append(f"{label}: {message}")
            self._run_import_queue(queue, index=index + 1, ok_ids=ok_ids, ok_emails=ok_emails, failed=failed)

        self._session_transfer.import_into(profile, bundle, on_done)

    def export_session_file(self) -> None:
        self._export_session(to_clipboard=False)

    def export_session_clipboard(self) -> None:
        self._export_session(to_clipboard=True)

    def _export_session(self, *, to_clipboard: bool) -> None:
        if self._session_busy or self.page is None:
            return
        self._set_session_busy(True)
        fallback_email = self._credentials(self._current_id)[0]
        self._set_status("Đang xuất phiên ElevenLabs (Firebase IndexedDB + Cookie)…")

        def on_done(bundle: SessionBundle | None, error: str) -> None:
            self._set_session_busy(False)
            if bundle is None:
                self._warn_session(error or "Không xuất được phiên.")
                self._set_status(f"Export phiên: {error}")
                return
            payload = serialize_session(bundle)
            label = bundle.email or fallback_email or "tài khoản hiện tại"
            if to_clipboard:
                QApplication.clipboard().setText(payload)
                self._set_status(
                    f"Đã copy phiên {label} vào Clipboard "
                    f"({len(bundle.firebase_local_storage)} Firebase, {len(bundle.cookies)} cookie)."
                )
                return
            default_name = safe_filename_for(bundle.email or fallback_email)
            path, _ = QFileDialog.getSaveFileName(
                self,
                "Lưu file phiên ElevenLabs",
                default_name,
                "Phiên JSON (*.json);;Mọi file (*)",
            )
            if not path:
                self._set_status("Đã hủy lưu file phiên.")
                return
            try:
                Path(path).write_text(payload, encoding="utf-8")
            except OSError as write_error:
                self._warn_session(f"Không lưu được file phiên: {write_error}")
                return
            self._set_status(
                f"Đã xuất phiên {label} ra {Path(path).name} "
                f"({len(bundle.firebase_local_storage)} Firebase, {len(bundle.cookies)} cookie)."
            )

        self._session_transfer.export_from(self.page.profile(), self.page, fallback_email, on_done)

    def clear_current_session(self) -> None:
        if self._session_busy or self.page is None:
            return
        label = self._credentials(self._current_id)[0] or "profile hiện tại"
        if not self._confirm_session(
            f"Xóa toàn bộ cookie và phiên đăng nhập ElevenLabs của {label}?\n"
            "(Tài khoản vẫn giữ trong danh sách config.)"
        ):
            return
        if self.autofill is not None:
            self.autofill.stop()
        self._set_session_busy(True)
        self._set_status(f"Đang xóa phiên của {label}…")

        def on_done(ok: bool, message: str) -> None:
            self._set_session_busy(False)
            if not ok:
                self._warn_session(message)
                self._set_status(f"Xóa phiên lỗi: {message}")
                return
            self._set_status(message)
            self.page.setUrl(QUrl(self._start_url or SIGNIN_URL))

        self._session_transfer.clear_profile(self.page.profile(), on_done)

    def show_browser_export_helper(self) -> None:
        dialog = QDialog(self)
        dialog.setWindowTitle("Lấy / nhập phiên ElevenLabs trên trình duyệt khác")
        dialog.resize(760, 520)
        layout = QVBoxLayout(dialog)
        ext_dir = Path(__file__).resolve().parents[1] / "extension"
        guide = QLabel(
            "<b>Vì sao file cookie thuần (J2TEAM / Cookie-Editor) không đăng nhập được?</b><br>"
            "ElevenLabs lưu phiên đăng nhập thật trong <code>IndexedDB → firebaseLocalStorageDb</code>, "
            "không nằm trong HTTP Cookie.<br><br>"
            "<b>Cách 1 (Khuyên dùng — Chrome / Edge / Brave / Cốc Cốc / Antidetect, 1-click 2 chiều):</b><br>"
            f"Mở <code>chrome://extensions</code> → bật <b>Developer mode</b> → bấm <b>Load unpacked</b> "
            f"→ chọn thư mục <code>{ext_dir}</code>. Sau đó mở <code>https://elevenlabs.io/app</code> "
            "và bấm icon <b>ElevenLabs Session Sync</b> để Xuất / Nhập file JSON.<br><br>"
            "<b>Cách 2 (Mọi trình duyệt, kể cả Firefox — không cần cài Extension):</b><br>"
            "Mở tab <code>https://elevenlabs.io/app</code> đã đăng nhập → nhấn <b>F12</b> → tab <b>Console</b> "
            "→ dán đoạn mã bên dưới rồi nhấn <b>Enter</b> (tự tải file <code>elevenlabs-session-*.json</code> "
            "và copy vào Clipboard). Có thể chọn nhiều file JSON cùng lúc khi Import vào tool để dùng nhiều tài khoản."
        )
        guide.setWordWrap(True)
        layout.addWidget(guide)
        editor = QPlainTextEdit(BROWSER_EXPORT_SNIPPET)
        editor.setReadOnly(True)
        layout.addWidget(editor, 1)
        buttons = QHBoxLayout()
        copy_btn = QPushButton("Copy mã Console")
        copy_btn.clicked.connect(
            lambda: (
                QApplication.clipboard().setText(BROWSER_EXPORT_SNIPPET),
                self._set_status("Đã copy mã lấy phiên cho F12 Console vào Clipboard."),
            )
        )
        buttons.addWidget(copy_btn)
        if ext_dir.is_dir():
            open_ext = QPushButton("Mở thư mục extension/")
            open_ext.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(ext_dir))))
            buttons.addWidget(open_ext)
        buttons.addStretch(1)
        close_btn = QPushButton("Đóng")
        close_btn.clicked.connect(dialog.accept)
        buttons.addWidget(close_btn)
        layout.addLayout(buttons)
        dialog.exec()

    # -- accounts -----------------------------------------------------------
    def reload_config(self, initial: bool = False) -> None:
        keep = self._current_id if not initial else load_last()
        self.accounts, problems = load_accounts(self._config_path)
        ids = [account.account_id for account in self.accounts]
        self.combo.blockSignals(True)
        self.combo.clear()
        self.combo.addItems([account.email for account in self.accounts])
        index = ids.index(keep) if keep in ids else 0
        self.combo.setCurrentIndex(index if ids else -1)
        self.combo.blockSignals(False)
        target = ids[index] if ids else MANUAL_PROFILE
        if target != self._current_id:
            self._open(target)  # same account: credentials() reads the reloaded list
        if problems:
            self.config_label.setText(" ".join(problems))
        elif not ids:
            self.config_label.setText("Chưa có tài khoản trong config/accounts.json.")
        else:
            self.config_label.clear()
        self.config_label.setVisible(bool(self.config_label.text()))

    def open_config(self) -> None:
        dialog = AccountsDialog(self.accounts, self)
        if dialog.exec() == AccountsDialog.Accepted:
            self.apply_config(dialog.accounts())

    def apply_config(self, accounts: list[Account]) -> None:
        try:
            save_accounts(accounts, self._config_path)
        except OSError as error:
            QMessageBox.warning(self, "Config tài khoản", f"Không lưu được {self._config_path}: {error}")
            return
        self.reload_config()

    def _account(self, account_id: str) -> Account | None:
        return next((a for a in self.accounts if a.account_id == account_id), None)

    def _credentials(self, account_id: str) -> tuple[str, str]:
        account = self._account(account_id)
        return (account.email, account.password) if account else ("", "")

    def _otp(self, account_id: str) -> str:
        account = self._account(account_id)
        return totp(account.totp_secret) if account and account.totp_secret else ""

    def _on_combo(self, index: int) -> None:
        if 0 <= index < len(self.accounts):
            self._open(self.accounts[index].account_id)

    # -- page ---------------------------------------------------------------
    def _login(self) -> None:
        if self.autofill is not None:
            self.autofill.allow_submit_again()
        self.page.setUrl(QUrl(SIGNIN_URL))

    def _open(self, account_id: str) -> None:
        if self._runner is not None:
            self._runner.stop()
        if self._preloader is not None:
            self._preloader.stop()
            self._preloader.deleteLater()
            self._preloader = None  # new page: load again once signed in (its own voices)
        self._apply_pending = False
        self._auto_tts_done = False
        if self._srt_plan is not None:
            self._srt_plan = None
            self._srt_idle()
            self.queue_panel.set_job_state("paused", "Đã chuyển tài khoản")
        if self._voice_job is not None:
            self._voice_job.stop()  # its page goes away
        if self.autofill is not None:
            self.autofill.stop()
            self.autofill.deleteLater()
            self.autofill = None
        old_page = self.page
        self._current_id = account_id
        self.page = BrowserPage(profile_for(account_id, QApplication.instance()), self.view)
        self.view.setPage(self.page)
        if old_page is not None:
            old_page.deleteLater()
        self.page.urlChanged.connect(self._refresh_signed_in)
        self._typed = ("", "")
        if account_id == MANUAL_PROFILE:
            self._capture.start()
        else:
            self._capture.stop()
        if account_id != MANUAL_PROFILE:  # manual: nothing to fill, sign in by hand
            self.autofill = LoginAutofill(
                self.page,
                lambda current=account_id: self._credentials(current),
                self,
                otp=lambda current=account_id: self._otp(current),
            )
            self.autofill.status_changed.connect(self._set_status)
            save_last(account_id)
            self._set_status(f"Đang mở ElevenLabs cho {self._credentials(account_id)[0]}…")
        self.page.setUrl(QUrl(self._start_url or (APP_URL if account_id != MANUAL_PROFILE else SIGNIN_URL)))

    def _refresh_signed_in(self, url: QUrl) -> None:
        # Bare /app may still redirect to sign-in; a deeper /app/... page means signed in.
        signed_in_by_autofill = self.autofill is not None and self.autofill.state == STATUS_SIGNED_IN
        signed_in = is_signed_in_url(url) and url.path().rstrip("/") != "/app"
        if signed_in and not signed_in_by_autofill:
            self._set_status("Đã đăng nhập.")
        if signed_in and self._current_id == MANUAL_PROFILE and self._typed[1]:
            self._save_manual_account()
        if signed_in and self._preloader is None:
            self.preload_voices(url)  # API only: no navigation, fine in tests too
        if self._start_url:  # tests: no automatic navigation
            return
        if is_tts_url(url) and self._apply_pending:
            self._apply_pending = False
            self.apply_tts()
        elif signed_in and not self._auto_tts_done and self.lang_combo.currentData():
            # After sign-in: open Text to Speech once and apply the saved settings.
            self._auto_tts_done = True
            self.apply_tts()  # opens the page first if needed (then applies on arrival)

    def _read_typed(self) -> None:
        if self._current_id == MANUAL_PROFILE and is_signin_url(self.page.url()):
            self.page.runJavaScript(_READ_TYPED, 0, self._on_typed)

    def _on_typed(self, result: object) -> None:
        if self._current_id != MANUAL_PROFILE:
            return
        try:
            email, password = (str(v).strip() for v in json.loads(result))
        except (TypeError, ValueError):
            return
        if email and password:
            self._typed = (email, password)

    def _save_manual_account(self) -> None:
        """Đăng nhập tay thành công: thêm (hoặc cập nhật mật khẩu) tài khoản vào config, secret 2FA để trống."""
        email, password = self._typed
        self._typed = ("", "")
        current, problems = load_accounts(self._config_path)
        if problems:  # saving now would drop the rows the loader skipped
            self._set_status(f"Đã đăng nhập {email}, chưa lưu vào config vì config đang lỗi: {' '.join(problems)}")
            return
        account_id = account_id_for(email)
        known = next((a for a in current if a.account_id == account_id), None)
        if known:
            current = [Account(a.account_id, a.email, password, a.totp_secret) if a is known else a for a in current]
        else:
            current.append(Account(account_id, email, password, ""))
        try:
            save_accounts(current, self._config_path)
        except OSError as error:
            self._set_status(f"Đã đăng nhập {email}, không lưu được config: {error}")
            return
        # Keep this signed-in page: only the list changes.
        self.accounts = current
        self._current_id = account_id
        self.combo.blockSignals(True)
        self.combo.clear()
        self.combo.addItems([a.email for a in current])
        self.combo.setCurrentIndex([a.account_id for a in current].index(account_id))
        self.combo.blockSignals(False)
        self._capture.stop()
        save_last(account_id)
        self.config_label.clear()
        self.config_label.setVisible(False)
        self._set_status(f"Đã lưu tài khoản {email} vào config (chưa có secret 2FA: thêm trong Config… nếu cần).")

    def _set_status(self, message: str) -> None:
        self.status_label.setText(message)
