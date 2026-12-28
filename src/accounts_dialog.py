"""Màn hình Config: email / mật khẩu / secret 2FA của từng tài khoản ElevenLabs.

Lưu ra config/accounts.json (cùng file anh vẫn có thể sửa tay). Secret 2FA là
chuỗi base32 dùng trên 2fa.live / app authenticator; app tự tính mã 6 số từ nó.
"""
from __future__ import annotations

from typing import Sequence

from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from accounts import Account, account_id_for
from totp import normalize_secret, totp


class _Row:
    def __init__(self, email: QLineEdit, password: QLineEdit, secret: QLineEdit, remove: QPushButton):
        self.email = email
        self.password = password
        self.secret = secret
        self.remove = remove

    def widgets(self) -> tuple[QWidget, ...]:
        return self.email, self.password, self.secret, self.remove


class AccountsDialog(QDialog):
    def __init__(self, accounts: Sequence[Account], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Config tài khoản ElevenLabs")
        self.resize(900, 420)
        self.rows: list[_Row] = []
        layout = QVBoxLayout(self)
        intro = QLabel(
            "Mỗi dòng một tài khoản. Bỏ trống mật khẩu nếu đăng nhập bằng Google/Apple hoặc Import phiên. "
            "Secret 2FA: chuỗi dùng trên 2fa.live / app authenticator (vd. JBSW Y3DP …); "
            "app tự tính mã 6 số khi ElevenLabs hỏi, secret không gửi đi đâu. Bỏ trống nếu "
            "tài khoản không bật 2FA."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)
        host = QWidget()
        self._grid = QGridLayout(host)
        for column, title in enumerate(("Email", "Mật khẩu", "Secret 2FA")):
            self._grid.addWidget(QLabel(f"<b>{title}</b>"), 0, column)
            self._grid.setColumnStretch(column, 1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(host)
        layout.addWidget(scroll, 1)
        actions = QHBoxLayout()
        add = QPushButton("Thêm tài khoản")
        add.clicked.connect(lambda: self.add_row())
        self.show_secrets_check = QCheckBox("Hiện mật khẩu và secret")
        self.show_secrets_check.toggled.connect(self._apply_echo_mode)
        actions.addWidget(add)
        actions.addStretch(1)
        actions.addWidget(self.show_secrets_check)
        layout.addLayout(actions)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("Lưu")
        buttons.button(QDialogButtonBox.Cancel).setText("Hủy")
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        for account in accounts:
            self.add_row(account)
        if not self.rows:
            self.add_row()

    def add_row(self, account: Account | None = None) -> _Row:
        email = QLineEdit(account.email if account else "")
        email.setPlaceholderText("Email đăng nhập ElevenLabs")
        password = QLineEdit(account.password if account else "")
        password.setPlaceholderText("Mật khẩu")
        secret = QLineEdit(account.totp_secret if account else "")
        secret.setPlaceholderText("Secret 2FA (bỏ trống nếu không bật)")
        remove = QPushButton("Xóa")
        row = _Row(email, password, secret, remove)
        remove.clicked.connect(lambda _checked=False, current=row: self.remove_row(current))
        self.rows.append(row)
        self._layout_rows()
        self._apply_echo_mode(self.show_secrets_check.isChecked())
        return row

    def remove_row(self, row: _Row) -> None:
        self.rows.remove(row)
        for widget in row.widgets():
            self._grid.removeWidget(widget)
            widget.deleteLater()
        self._layout_rows()

    def _layout_rows(self) -> None:
        for number, row in enumerate(self.rows, 1):
            for column, widget in enumerate(row.widgets()):
                self._grid.addWidget(widget, number, column)
        self._grid.setRowStretch(len(self.rows) + 1, 1)

    def _apply_echo_mode(self, visible: bool) -> None:
        mode = QLineEdit.Normal if visible else QLineEdit.Password
        for row in self.rows:
            row.password.setEchoMode(mode)
            row.secret.setEchoMode(mode)

    def accounts(self) -> list[Account]:
        """Các dòng có email, theo thứ tự trên màn hình."""
        return [
            Account(
                account_id_for(row.email.text()),
                row.email.text().strip(),
                row.password.text(),
                normalize_secret(row.secret.text()),
            )
            for row in self.rows
            if row.email.text().strip()
        ]

    def problem(self) -> str:
        seen: set[str] = set()
        for account in self.accounts():
            if account.account_id in seen:
                return f"{account.email} có hai lần trong danh sách."
            seen.add(account.account_id)
            if account.totp_secret:
                try:
                    totp(account.totp_secret)
                except ValueError as error:
                    return f"{account.email}: {error}"
        return ""

    def _accept(self) -> None:
        problem = self.problem()
        if problem:
            QMessageBox.warning(self, "Config tài khoản", problem)
            return
        self.accept()
