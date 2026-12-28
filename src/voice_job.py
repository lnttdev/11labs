"""Tạo voice từ phụ đề: từng câu một (dán, Generate, tải mp3 xong mới sang câu sau) (user, 2026-12-23)."""
from __future__ import annotations

import time

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWebEngineCore import QWebEngineDownloadRequest

from srt_voice import Part
from tts_setup import StepRunner, generate_script, voice_select_script

_STEPS = {
    "loading": "đang chờ trang Text to Speech", "waiting-auth": "đang chờ trang đăng nhập xong",
    "clearing": "đang xóa văn bản cũ", "pasting": "đang dán văn bản",
    "auto-tagging": "đang chạy Auto-tag của ElevenLabs", "preparing": "đang kiểm tra credit",
    "api-error": "lỗi API, đang thử lại", "generating": "đang tạo giọng (Generate speech)",
    "downloading": "đang tải mp3",
    "voice-mismatch": "giọng trên trang bị đổi, đang chọn lại giọng",
}
_RESELECTS = 2  # per cue: the page switched voices by itself once in a real run
DONE, QUOTA, ERROR, PAUSED = "done", "quota", "error", "paused"


class VoiceJob(QObject):
    progress = Signal(str)
    cue_changed = Signal(int, str, str)  # (part.index, "done" | "running" | "paused" | "quota" | "error", detail)
    finished = Signal(str, str)  # (DONE | QUOTA | ERROR | PAUSED, thông báo)

    def __init__(self, page, parts: list[Part], parent: QObject | None = None, *,
                 retry_ms: int = 1000, max_attempts: int = 300, download_timeout_ms: int = 120000,
                 voice: str = "", auto_tag: bool = False, select_script=voice_select_script) -> None:
        super().__init__(parent)
        self._page = page
        self._parts = parts
        self._voice = voice  # "" = Auto-select: whatever the page has
        self._auto_tag = auto_tag
        self._select_script = select_script
        self._reselects = 0
        self._retry_ms = retry_ms
        self._max_attempts = max_attempts  # 300 x 1 s per cue
        self._current: Part | None = None
        self._runner: StepRunner | None = None
        self._timeout = QTimer(self, singleShot=True, interval=download_timeout_ms)
        self._timeout.timeout.connect(lambda: self._finish(ERROR, "Không nhận được file mp3 tải về."))
        self._done = False
        self._finished_parts: list[Part] = []
        self.created = 0  # mp3 made by this job (not counting the ones already there)

    def start(self) -> None:
        # An mp3 already there (earlier run, or another account before a switch) is kept.
        self._finished_parts = [p for p in self._parts if p.path.exists()]
        for part in self._finished_parts:
            self.cue_changed.emit(part.index, DONE, "Đã có sẵn")
        self._page.profile().downloadRequested.connect(self._on_download)
        self._next()

    def pause(self) -> None:
        if self._current is not None:
            self.cue_changed.emit(self._current.index, PAUSED, "Tạm dừng")
        self._finish(PAUSED, "Đã tạm dừng tạo voice.")

    def stop(self) -> None:
        if self._current is not None:
            self.cue_changed.emit(self._current.index, PAUSED, "Đã dừng")
        self._finish(ERROR, "Đã dừng tạo voice.")

    def _label(self, part: Part) -> str:
        return f"Câu {part.index} ({self._parts.index(part) + 1}/{len(self._parts)})"

    def _next(self) -> None:
        if self._runner is not None:
            # The download can finish before this runner saw "download-started": stop it, or
            # it would fight the next cue's runner over the editor.
            self._runner.stop()
            self._runner.deleteLater()
            self._runner = None
        todo = [p for p in self._parts if p not in self._finished_parts]
        if not todo:
            folder = self._parts[0].path.parent if self._parts else ""
            self._finish(DONE, f"Đã đủ {len(self._parts)} file mp3 ({self.created} file mới) trong {folder}")
            return
        part = self._current = todo[0]
        self.cue_changed.emit(part.index, "running", "đang bắt đầu…")
        run_id = f"{time.time()}-{part.index}"
        self._runner = StepRunner(
            self._page,
            lambda: generate_script(part.text, part.path.name, run_id, self._voice, auto_tag=self._auto_tag),
            {"download-started", "blocked", "quota", "clear-missing", "paste-mismatch",
             "voice-mismatch", "voice-wrong"},
            self,
            retry_ms=self._retry_ms,
            max_attempts=self._max_attempts,
        )
        self._runner.progress.connect(
            lambda s, p=part: (
                self.cue_changed.emit(p.index, "running", f"{_STEPS.get(s, s)}…"),
                self.progress.emit(f"{self._label(p)}: {_STEPS.get(s, s)}…"),
            )
        )
        self._runner.finished.connect(self._on_step)
        self._runner.start()

    def _on_step(self, status: str, data: dict) -> None:
        if status == "download-started":
            self._timeout.start()  # the file itself arrives through downloadRequested
            return
        label = self._label(self._current) if self._current else ""
        if status == "voice-mismatch":
            current = data.get("current", "")
            if self._reselects >= _RESELECTS:
                self._finish(ERROR, f"{label}: không chọn lại được giọng \"{self._voice}\" (trang đang là \"{current}\").")
                return
            self._reselects += 1
            self.progress.emit(f"{label}: trang đang là giọng \"{current}\", chọn lại giọng \"{self._voice}\"…")
            self._runner = StepRunner(self._page, lambda: self._select_script(self._voice), {"voice-done"}, self,
                                      retry_ms=self._retry_ms, max_attempts=60)
            self._runner.finished.connect(self._on_reselected)
            self._runner.start()
            return
        if status == "voice-wrong":
            if self._current is not None:
                self.cue_changed.emit(self._current.index, ERROR, f"sai giọng ({data.get('used', '')})")
            self._finish(ERROR, f"{label}: ElevenLabs đã tạo bằng giọng \"{data.get('used', '')}\" thay vì "
                                f"\"{self._voice}\"; không lưu file này.")
            return
        if status == "quota":
            if self._current is not None:
                self.cue_changed.emit(self._current.index, QUOTA, "hết credit")
            self._finish(QUOTA, f"{label.lower()}: {data.get('message', 'hết credit')}")
            return
        reasons = {
            "blocked": "ElevenLabs tạm khóa gói free từ mạng (địa chỉ IP) này (\"Unusual activity detected\"). "
                       "Đổi tài khoản free không giúp được; chờ ElevenLabs mở lại hoặc dùng tài khoản trả phí.",
            "clear-missing": "Không xóa được văn bản cũ trong ô soạn (trang đã đổi cấu trúc).",
            "paste-mismatch": "Văn bản trong ô soạn khác văn bản đã dán.",
            "left-page": "Đã rời trang Text to Speech.",
        }
        if self._current is not None:
            self.cue_changed.emit(self._current.index, ERROR, status)
        self._finish(ERROR, f"{label}: " + reasons.get(status, f"không tạo được (bước cuối: {data.get('last', status)})."))

    def _on_reselected(self, status: str, data: dict) -> None:
        if status != "voice-done":
            self._finish(ERROR, f"{self._label(self._current)}: không chọn lại được giọng \"{self._voice}\".")
            return
        self._next()  # same cue again, from the start (paste, check voice, Generate)

    def _on_download(self, item: QWebEngineDownloadRequest) -> None:
        part = self._current
        if self._done or part is None or item.suggestedFileName() != part.path.name:
            return  # not ours
        item.setDownloadDirectory(str(part.path.parent))
        item.setDownloadFileName(part.path.name)
        item.isFinishedChanged.connect(lambda: self._on_downloaded(item, part))
        item.accept()

    def _on_downloaded(self, item: QWebEngineDownloadRequest, part: Part) -> None:
        if self._done or part is not self._current:
            return
        self._timeout.stop()
        if item.state() != QWebEngineDownloadRequest.DownloadCompleted or not part.path.exists():
            self.cue_changed.emit(part.index, ERROR, "tải mp3 lỗi")
            self._finish(ERROR, f"{self._label(part)}: tải mp3 lỗi ({item.interruptReasonString()}).")
            return
        self.cue_changed.emit(part.index, DONE, f"đã tải {part.path.name}")
        self.progress.emit(f"{self._label(part)}: đã tải {part.path.name}.")
        self._finished_parts.append(part)
        self.created += 1
        self._reselects = 0
        self._current = None
        self._next()

    def _finish(self, status: str, message: str) -> None:
        if self._done:
            return
        self._done = True
        self._timeout.stop()
        if self._runner is not None:
            self._runner.stop()
        try:
            self._page.profile().downloadRequested.disconnect(self._on_download)
        except (RuntimeError, TypeError):
            pass
        self.finished.emit(status, message)
