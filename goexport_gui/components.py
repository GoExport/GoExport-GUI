"""Components page: manage GoExport system components through its CLI.

The GUI never changes the operating system itself. Every status check and
change runs GoExport's ``status``, ``install`` and ``uninstall`` commands with
``--json`` and displays the ``result`` events they report.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from PyQt6.QtCore import QObject, QProcess, Qt, pyqtSignal
from PyQt6.QtGui import QCloseEvent
from PyQt6.QtWidgets import (
    QDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from goexport_gui.service import child_environment, find_goexport_executable

ACTION_LABELS = {
    "install": "Install",
    "repair": "Reinstall / Repair",
    "uninstall": "Uninstall",
}
ACTION_ARGUMENTS = {
    "install": ["-y", "install"],
    "repair": ["-y", "install"],
    "uninstall": ["-y", "uninstall"],
}
ACTION_PROGRESS = {
    "install": "Installing {name}…",
    "repair": "Repairing {name}…",
    "uninstall": "Uninstalling {name}…",
}
CONFIRMATIONS = {
    "install": (
        "Register goexport:// links for your user account so they open this "
        "copy of GoExport?\n\nLocation: {location}"
    ),
    "repair": (
        "Rewrite GoExport's goexport:// registration so links open this copy "
        "of GoExport?\n\nLocation: {location}"
    ),
    "uninstall": (
        "Remove GoExport's goexport:// registration for your user account?\n\n"
        "Location: {location}"
    ),
}


def action_arguments(component_id: str, action: str) -> list[str]:
    """GoExport arguments for an action; the GUI confirms before passing -y."""
    arguments = [*ACTION_ARGUMENTS[action], component_id]
    if action == "repair":
        arguments.append("--reinstall")
    return arguments


class ComponentService(QObject):
    """Run one GoExport component command and report its ``result`` event."""

    succeeded = pyqtSignal(dict)
    # message, detail
    failed = pyqtSignal(str, str)
    finished = pyqtSignal()

    def __init__(self, arguments: list[str], parent: QObject | None = None):
        super().__init__(parent)
        self.arguments = ["--json", *arguments]
        self._buffer = b""
        self._stderr: list[str] = []
        self._result: dict[str, Any] | None = None
        self._error: str | None = None
        self._failure_reported = False
        self.process = QProcess(self)
        self.process.readyReadStandardOutput.connect(self._read_events)
        self.process.readyReadStandardError.connect(self._read_stderr)
        self.process.errorOccurred.connect(self._process_error)
        self.process.finished.connect(self._process_finished)

    def start(self) -> None:
        executable = find_goexport_executable()
        self.process.setWorkingDirectory(str(executable.parent))
        self.process.setProcessEnvironment(child_environment())
        self.process.start(str(executable), self.arguments)

    def _read_events(self) -> None:
        self._buffer += bytes(self.process.readAllStandardOutput())
        lines = self._buffer.split(b"\n")
        self._buffer = lines.pop()
        for line in lines:
            self._handle_event(line.decode("utf-8", errors="replace").strip())

    def _handle_event(self, line: str) -> None:
        if not line:
            return
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            self._stderr.append(line)
            return
        if event.get("event") == "result":
            self._result = event
        elif event.get("event") == "error":
            self._error = str(event.get("message", "GoExport failed."))

    def _read_stderr(self) -> None:
        text = bytes(self.process.readAllStandardError()).decode(
            "utf-8", errors="replace"
        )
        if text.strip():
            self._stderr.append(text.strip())

    def _fail(self, message: str, detail: str) -> None:
        if not self._failure_reported:
            self._failure_reported = True
            self.failed.emit(message, detail)

    def _process_error(self, error: QProcess.ProcessError) -> None:
        # Only a failed start skips the finished signal.
        if error == QProcess.ProcessError.FailedToStart:
            self._fail("Unable to start GoExport.", self.process.errorString())
            self.finished.emit()

    def _process_finished(self, exit_code: int, _status: QProcess.ExitStatus) -> None:
        self._read_events()
        self._read_stderr()
        detail = "\n".join(self._stderr)
        if self._error is not None:
            self._fail(self._error, detail)
        elif exit_code == 2 and self._result is None:
            self._fail(
                "This GoExport version does not support component management. "
                "Update GoExport to a version with the Components feature.",
                detail,
            )
        elif exit_code or self._result is None:
            self._fail(f"GoExport exited with code {exit_code}.", detail)
        else:
            self.succeeded.emit(self._result)
        self.finished.emit()


ServiceFactory = Callable[[list[str], QObject], ComponentService]


class ComponentCard(QFrame):
    """One component's status and the actions it currently allows."""

    action_requested = pyqtSignal(str, str)  # component id, action

    def __init__(self, component: dict[str, Any], parent: QWidget | None = None):
        super().__init__(parent)
        self.component = component
        self.setObjectName("card")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(8)

        header = QHBoxLayout()
        name = QLabel(str(component.get("name", component.get("id", ""))))
        name.setObjectName("componentName")
        self.state_label = QLabel(str(component.get("label", "")))
        self.state_label.setObjectName("componentState")
        self.state_label.setProperty("state", str(component.get("state", "")))
        header.addWidget(name, 1)
        header.addWidget(self.state_label)
        layout.addLayout(header)

        self.detail_label = QLabel(str(component.get("detail", "")))
        self.detail_label.setWordWrap(True)
        layout.addWidget(self.detail_label)

        form = QFormLayout()
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(4)
        self.fields: dict[str, QLabel] = {}
        rows = [
            ("Operating system", component.get("system")),
            ("Scope", component.get("scope")),
            ("Location", component.get("location")),
            ("Opens", " ".join(component.get("registered_launcher") or [])),
            ("This GoExport", " ".join(component.get("launcher") or [])),
            ("Valid", "Yes" if component.get("valid") else "No"),
        ]
        for label, value in rows:
            if not value:
                continue
            field = QLabel(str(value))
            field.setWordWrap(True)
            field.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            self.fields[label] = field
            form.addRow(label, field)
        layout.addLayout(form)

        self.problem_label = self._list_label(
            "Problems", component.get("problems") or [], "componentProblems"
        )
        self.note_label = self._list_label(
            "Notes", component.get("notes") or [], "componentNotes"
        )
        for label in (self.problem_label, self.note_label):
            if label is not None:
                layout.addWidget(label)

        self.buttons: dict[str, QPushButton] = {}
        actions = [
            action for action in component.get("actions", []) if action in ACTION_LABELS
        ]
        if actions:
            row = QHBoxLayout()
            row.addStretch(1)
            for action in actions:
                button = QPushButton(ACTION_LABELS[action])
                if action == "install":
                    button.setObjectName("primaryButton")
                button.clicked.connect(
                    lambda _checked=False, chosen=action: self.action_requested.emit(
                        str(component.get("id")), chosen
                    )
                )
                self.buttons[action] = button
                row.addWidget(button)
            layout.addLayout(row)
        elif component.get("state") == "unsupported":
            explanation = QLabel(
                "This component cannot be managed on this operating system."
            )
            explanation.setWordWrap(True)
            layout.addWidget(explanation)

    @staticmethod
    def _list_label(title: str, items: list[str], name: str) -> QLabel | None:
        if not items:
            return None
        label = QLabel(f"{title}:\n" + "\n".join(f"• {item}" for item in items))
        label.setObjectName(name)
        label.setWordWrap(True)
        return label

    def set_enabled_actions(self, enabled: bool) -> None:
        for button in self.buttons.values():
            button.setEnabled(enabled)


class ComponentsDialog(QDialog):
    """Advanced ▸ Components: status and actions for managed components."""

    def __init__(
        self,
        parent: QWidget | None = None,
        service_factory: ServiceFactory | None = None,
        confirm: Callable[[QWidget, str, str], bool] | None = None,
        refresh: bool = True,
    ) -> None:
        super().__init__(parent)
        self._service_factory = service_factory or ComponentService
        self._confirm = confirm or _ask
        self._service: ComponentService | None = None
        self._pending_message: str | None = None
        self._refresh_after = False
        self.cards: list[ComponentCard] = []

        self.setWindowTitle("Components")
        self.resize(640, 520)
        self.setMinimumSize(520, 420)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(12)

        intro = QLabel(
            "Manage optional system integrations for this copy of GoExport. "
            "Changes apply to your user account only and never need "
            "administrator rights."
        )
        intro.setWordWrap(True)
        intro.setObjectName("subtitle")
        layout.addWidget(intro)

        self.cards_container = QWidget()
        self.cards_layout = QVBoxLayout(self.cards_container)
        self.cards_layout.setContentsMargins(0, 0, 0, 0)
        self.cards_layout.setSpacing(10)
        layout.addWidget(self.cards_container)

        self.status = QLabel("")
        self.status.setObjectName("status")
        self.status.setWordWrap(True)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setTextVisible(False)
        self.progress.setVisible(False)
        layout.addWidget(self.status)
        layout.addWidget(self.progress)

        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        self.details.setMaximumBlockCount(300)
        self.details.setVisible(False)
        layout.addWidget(self.details, 1)
        layout.addStretch(1)

        buttons = QHBoxLayout()
        self.refresh_button = QPushButton("Refresh")
        self.refresh_button.clicked.connect(self.refresh)
        self.close_button = QPushButton("Close")
        self.close_button.clicked.connect(self.reject)
        buttons.addWidget(self.refresh_button)
        buttons.addStretch(1)
        buttons.addWidget(self.close_button)
        layout.addLayout(buttons)

        if refresh:
            self.refresh()

    @property
    def busy(self) -> bool:
        return self._service is not None

    def refresh(self) -> None:
        self._run(["status"], "Checking components…", self._show_status)

    def request_action(self, component_id: str, action: str) -> None:
        component = next(
            (
                card.component
                for card in self.cards
                if card.component.get("id") == component_id
            ),
            {},
        )
        name = str(component.get("name", component_id))
        question = CONFIRMATIONS[action].format(
            location=component.get("location") or "unknown"
        )
        if not self._confirm(self, ACTION_LABELS[action], question):
            return
        self._run(
            action_arguments(component_id, action),
            ACTION_PROGRESS[action].format(name=name),
            self._action_succeeded,
            refresh_after=True,
        )

    def _run(
        self,
        arguments: list[str],
        message: str,
        on_success: Callable[[dict], None],
        refresh_after: bool = False,
    ) -> None:
        if self.busy:
            return
        service = self._service_factory(arguments, self)
        self._service = service
        self._refresh_after = refresh_after
        self._set_busy(True, message)
        service.succeeded.connect(on_success)
        service.failed.connect(self._failed)
        service.finished.connect(self._finished)
        try:
            service.start()
        except Exception as error:
            self._failed(str(error), repr(error))
            self._finished()

    def _set_busy(self, busy: bool, message: str = "") -> None:
        self.progress.setVisible(busy)
        if message:
            self.status.setText(message)
        self.refresh_button.setEnabled(not busy)
        self.close_button.setEnabled(not busy)
        for card in self.cards:
            card.set_enabled_actions(not busy)

    def _show_status(self, result: dict) -> None:
        while self.cards_layout.count():
            item = self.cards_layout.takeAt(0)
            if item is not None and (widget := item.widget()) is not None:
                widget.deleteLater()
        self.cards = []
        for component in result.get("components", []):
            card = ComponentCard(component, self.cards_container)
            card.action_requested.connect(self.request_action)
            self.cards_layout.addWidget(card)
            self.cards.append(card)
        if self._pending_message:
            self.status.setText(self._pending_message)
            self._pending_message = None
        else:
            self.status.setText("")

    def _action_succeeded(self, result: dict) -> None:
        self._pending_message = str(result.get("message", "Done."))
        self.status.setText(self._pending_message)

    def _failed(self, message: str, detail: str) -> None:
        self.status.setText(message)
        if self._refresh_after:
            # Keep the failure visible after the follow-up status refresh.
            self._pending_message = message
        if detail:
            self.details.setPlainText(detail)
            self.details.setVisible(True)
        QMessageBox.critical(self, "Components", message)

    def _finished(self) -> None:
        if self._service is not None:
            self._service.deleteLater()
        self._service = None
        self._set_busy(False)
        if self._refresh_after:
            # Show what GoExport reports now, after success or failure.
            self._refresh_after = False
            self.refresh()

    def reject(self) -> None:
        # A registration change must finish before the page closes.
        if not self.busy:
            super().reject()

    def closeEvent(self, event: QCloseEvent | None) -> None:
        if self.busy and event is not None:
            event.ignore()
            return
        super().closeEvent(event)


def _ask(parent: QWidget, title: str, question: str) -> bool:
    answer = QMessageBox.question(
        parent,
        title,
        question,
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        QMessageBox.StandardButton.No,
    )
    return answer == QMessageBox.StandardButton.Yes
