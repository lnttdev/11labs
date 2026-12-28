"""Bảng danh sách Todo render từng câu (hiển thị tiến độ, Tạm dừng / Tiếp tục, mở thư mục mp3)."""
from __future__ import annotations

from pathlib import Path
from typing import Sequence

from PySide6.QtCore import Signal
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from srt_voice import Part

_STATE_STYLE: dict[str, tuple[str, str, bool]] = {
    "done": ("✓", "#065f46", False),
    "running": ("▶", "#1d4ed8", True),
    "paused": ("⏸", "#b45309", True),
    "quota": ("⚠", "#b45309", True),
    "error": ("✗", "#b91c1c", True),
    "pending": ("⏳", "#4b5563", False),
}


def _preview(text: str, limit: int = 58) -> str:
    clean = " ".join(text.split())
    return clean if len(clean) <= limit else clean[: limit - 1] + "…"


class RenderQueuePanel(QWidget):
    """Panel bên phải theo dõi từng câu cần render thành mp3, hỗ trợ Tạm dừng / Tiếp tục."""

    pause_requested = Signal()
    resume_requested = Signal()
    open_folder_requested = Signal()
    close_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumWidth(310)
        self._parts: list[Part] = []
        self._states: dict[int, str] = {}
        self._items: dict[int, QListWidgetItem] = {}
        self._mode = "idle"  # idle | running | paused | done | error

        self.title_label = QLabel("<b>Danh sách Todo render</b>")
        self.summary_label = QLabel("Chưa có danh sách nào.")
        self.summary_label.setWordWrap(True)
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 1)
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(True)

        self.pause_resume_button = QPushButton("Tạm dừng")
        self.pause_resume_button.setEnabled(False)
        self.open_folder_button = QPushButton("Mở thư mục")
        self.open_folder_button.setEnabled(False)
        self.hide_button = QPushButton("Ẩn")

        self.list_widget = QListWidget()
        self.list_widget.setAlternatingRowColors(True)

        header = QHBoxLayout()
        header.addWidget(self.title_label, 1)
        header.addWidget(self.hide_button)

        actions = QHBoxLayout()
        actions.addWidget(self.pause_resume_button)
        actions.addWidget(self.open_folder_button)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 4, 4, 4)
        layout.setSpacing(6)
        layout.addLayout(header)
        layout.addWidget(self.summary_label)
        layout.addWidget(self.progress_bar)
        layout.addLayout(actions)
        layout.addWidget(self.list_widget, 1)

        self.pause_resume_button.clicked.connect(self._on_pause_resume)
        self.open_folder_button.clicked.connect(self.open_folder_requested.emit)
        self.hide_button.clicked.connect(self.close_requested.emit)

    def _on_pause_resume(self) -> None:
        if self._mode == "running":
            self.pause_requested.emit()
        elif self.has_pending():
            self.resume_requested.emit()

    def set_parts(self, parts: Sequence[Part]) -> None:
        self._parts = list(parts)
        self._states.clear()
        self._items.clear()
        self.list_widget.clear()
        for part in self._parts:
            state = "done" if part.path.exists() else "pending"
            item = QListWidgetItem()
            item.setToolTip(f"{part.path}\n\n{part.text}")
            self.list_widget.addItem(item)
            self._items[part.index] = item
            self._apply_item(part, state, "đã có sẵn" if state == "done" else "")
        total = len(self._parts)
        self.progress_bar.setRange(0, max(1, total))
        self.open_folder_button.setEnabled(bool(self._parts))
        self._refresh_summary()

    def set_cue_state(self, cue_index: int, state: str, detail: str = "") -> None:
        part = next((p for p in self._parts if p.index == cue_index), None)
        if part is None:
            return
        self._apply_item(part, state, detail)
        if state == "running" and cue_index in self._items:
            self.list_widget.scrollToItem(self._items[cue_index])
        self._refresh_summary()

    def set_job_state(self, mode: str, note: str = "") -> None:
        self._mode = mode
        if mode == "running":
            self.pause_resume_button.setText("Tạm dừng")
            self.pause_resume_button.setEnabled(True)
        elif mode == "idle" and self.has_pending():
            self.pause_resume_button.setText("Bắt đầu tạo")
            self.pause_resume_button.setEnabled(True)
        elif mode in {"paused", "error"} and self.has_pending():
            self.pause_resume_button.setText("Tiếp tục")
            self.pause_resume_button.setEnabled(True)
        else:
            self.pause_resume_button.setText("Bắt đầu tạo" if self.has_pending() else "Đã xong")
            self.pause_resume_button.setEnabled(self.has_pending())
        self._refresh_summary(note)

    def output_folder(self) -> Path | None:
        return self._parts[0].path.parent if self._parts else None

    def done_count(self) -> int:
        return sum(1 for state in self._states.values() if state == "done")

    def total_count(self) -> int:
        return len(self._parts)

    def has_pending(self) -> bool:
        return self.total_count() > 0 and self.done_count() < self.total_count()

    def state_of(self, cue_index: int) -> str:
        return self._states.get(cue_index, "")

    def _apply_item(self, part: Part, state: str, detail: str = "") -> None:
        self._states[part.index] = state
        item = self._items.get(part.index)
        if item is None:
            return
        icon, color, bold = _STATE_STYLE.get(state, _STATE_STYLE["pending"])
        suffix = f" ({detail})" if detail else ""
        item.setText(f"{icon} {part.path.name} — {_preview(part.text)}{suffix}")
        item.setForeground(QColor(color))
        font = item.font()
        font.setBold(bold)
        item.setFont(font)

    def _refresh_summary(self, note: str = "") -> None:
        total = self.total_count()
        done = self.done_count()
        self.progress_bar.setValue(done)
        if not total:
            self.summary_label.setText("Chưa có danh sách nào.")
            return
        mode_labels = {
            "running": "Đang tạo…",
            "paused": "Đang tạm dừng",
            "done": "Hoàn tất ✓",
            "error": "Đã dừng",
            "idle": "Sẵn sàng",
        }
        status = note or mode_labels.get(self._mode, "")
        self.summary_label.setText(f"Tiến độ: {done}/{total} câu xong • {status}")
