from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--disable-gpu")

GUI_ROOT = Path(__file__).resolve().parent.parent
if str(GUI_ROOT) not in sys.path:
    sys.path.insert(0, str(GUI_ROOT))

from goexport_gui.components import (  # noqa: E402
    ComponentsDialog,
    ComponentService,
    action_arguments,
)
from goexport_gui.window import MainWindow  # noqa: E402
from PyQt6.QtCore import QObject, QProcess, pyqtSignal  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402


def protocol(state: str, actions: list[str], **fields) -> dict:
    labels = {
        "installed": "Installed",
        "not_installed": "Not installed",
        "stale": "Stale registration",
        "error": "Registration error",
        "unsupported": "Unsupported",
    }
    return {
        "id": "protocol",
        "name": "GoExport URL Protocol",
        "state": state,
        "label": labels[state],
        "valid": state == "installed",
        "system": "Windows",
        "scope": "Current user (HKCU)",
        "detail": f"{state} detail",
        "location": r"HKEY_CURRENT_USER\Software\Classes\goexport",
        "launcher": [r"C:\GoExport\GoExport.exe"],
        "registered_launcher": [],
        "problems": [],
        "notes": [],
        "actions": actions,
        **fields,
    }


class FakeService(QObject):
    succeeded = pyqtSignal(dict)
    failed = pyqtSignal(str, str)
    finished = pyqtSignal()

    def __init__(self, arguments, parent=None):
        super().__init__(parent)
        self.arguments = arguments
        self.started = False

    def start(self):
        self.started = True

    def succeed(self, result):
        self.succeeded.emit(result)
        self.finished.emit()

    def fail(self, message, detail=""):
        self.failed.emit(message, detail)
        self.finished.emit()


class GuiTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])


class ActionArgumentTests(unittest.TestCase):
    def test_actions_map_to_goexport_cli_commands(self):
        self.assertEqual(
            action_arguments("protocol", "install"), ["-y", "install", "protocol"]
        )
        self.assertEqual(
            action_arguments("protocol", "repair"),
            ["-y", "install", "protocol", "--reinstall"],
        )
        self.assertEqual(
            action_arguments("protocol", "uninstall"), ["-y", "uninstall", "protocol"]
        )

    def test_gui_contains_no_operating_system_registration_logic(self):
        package = GUI_ROOT / "goexport_gui"
        source = "\n".join(
            path.read_text(encoding="utf-8") for path in package.glob("*.py")
        )
        for marker in ("winreg", "xdg-mime", "mimeapps", "lsregister", "osacompile"):
            with self.subTest(marker=marker):
                self.assertNotIn(marker, source)


class ComponentServiceTests(GuiTestCase):
    def service(self, arguments=("status",)):
        process = MagicMock()
        process.readAllStandardOutput.return_value = b""
        process.readAllStandardError.return_value = b""
        with patch("goexport_gui.components.QProcess", return_value=process):
            service = ComponentService(list(arguments))
        self.results: list[dict] = []
        self.failures: list[tuple[str, str]] = []
        self.finished: list[bool] = []
        service.succeeded.connect(self.results.append)
        service.failed.connect(
            lambda message, detail: self.failures.append((message, detail))
        )
        service.finished.connect(lambda: self.finished.append(True))
        return service, process

    def test_start_runs_goexport_in_json_mode(self):
        service, process = self.service(["-y", "install", "protocol"])
        with patch(
            "goexport_gui.components.find_goexport_executable",
            return_value=Path("C:/GoExport/GoExport.exe"),
        ):
            service.start()
        program, arguments = process.start.call_args.args
        self.assertTrue(program.endswith("GoExport.exe"))
        self.assertEqual(arguments, ["--json", "-y", "install", "protocol"])

    def test_result_event_is_reported(self):
        service, process = self.service()
        process.readAllStandardOutput.return_value = (
            b'{"event":"result","command":"status","components":[]}\n'
        )
        service._process_finished(0, QProcess.ExitStatus.NormalExit)
        self.assertEqual(self.results[0]["command"], "status")
        self.assertEqual(self.failures, [])
        self.assertEqual(self.finished, [True])

    def test_error_event_is_reported_as_failure(self):
        service, process = self.service()
        process.readAllStandardOutput.return_value = b'{"event":"error","message":"goexport:// is registered by another","code":1}\n'
        process.readAllStandardError.return_value = b"diagnostic"
        service._process_finished(1, QProcess.ExitStatus.NormalExit)
        self.assertEqual(
            self.failures, [("goexport:// is registered by another", "diagnostic")]
        )
        self.assertEqual(self.results, [])

    def test_old_goexport_without_components_is_explained(self):
        service, process = self.service()
        process.readAllStandardError.return_value = (
            b"usage: GoExport ... invalid choice"
        )
        service._process_finished(2, QProcess.ExitStatus.NormalExit)
        self.assertIn("does not support component management", self.failures[0][0])

    def test_failed_start_finishes_once(self):
        service, process = self.service()
        process.errorString.return_value = "not found"
        service._process_error(QProcess.ProcessError.FailedToStart)
        self.assertEqual(self.failures, [("Unable to start GoExport.", "not found")])
        self.assertEqual(self.finished, [True])
        service._process_error(QProcess.ProcessError.Crashed)
        self.assertEqual(self.finished, [True])


class ComponentsDialogTests(GuiTestCase):
    def setUp(self):
        self.services: list[FakeService] = []
        self.answers: list[bool] = []
        self.questions: list[str] = []
        critical = patch("goexport_gui.components.QMessageBox.critical")
        self.critical = critical.start()
        self.addCleanup(critical.stop)

    def factory(self, arguments, parent):
        service = FakeService(arguments, parent)
        self.services.append(service)
        return service

    def confirm(self, _parent, _title, question):
        self.questions.append(question)
        return self.answers.pop(0) if self.answers else False

    def dialog(self, component):
        dialog = ComponentsDialog(service_factory=self.factory, confirm=self.confirm)
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(self.services[-1].arguments, ["status"])
        self.assertTrue(self.services[-1].started)
        self.services[-1].succeed({"command": "status", "components": [component]})
        return dialog

    def test_not_installed_offers_install_only(self):
        dialog = self.dialog(protocol("not_installed", ["install"]))
        card = dialog.cards[0]
        self.assertEqual(card.state_label.text(), "Not installed")
        self.assertEqual(list(card.buttons), ["install"])
        self.assertEqual(card.fields["Operating system"].text(), "Windows")
        self.assertEqual(card.fields["Scope"].text(), "Current user (HKCU)")
        self.assertEqual(card.fields["Valid"].text(), "No")

    def test_installed_and_stale_offer_repair_and_uninstall(self):
        for state in ("installed", "stale"):
            with self.subTest(state=state):
                dialog = self.dialog(
                    protocol(
                        state,
                        ["repair", "uninstall"],
                        registered_launcher=[r"D:\Old\GoExport.exe"],
                        problems=[r"Missing: D:\Old\GoExport.exe"]
                        if state == "stale"
                        else [],
                    )
                )
                card = dialog.cards[0]
                self.assertEqual(list(card.buttons), ["repair", "uninstall"])
                self.assertEqual(card.buttons["repair"].text(), "Reinstall / Repair")
                self.assertEqual(card.fields["Opens"].text(), r"D:\Old\GoExport.exe")
                if state == "stale":
                    self.assertIn("Missing", card.problem_label.text())

    def test_unsupported_and_conflicts_offer_no_actions(self):
        dialog = self.dialog(protocol("unsupported", []))
        self.assertEqual(dialog.cards[0].buttons, {})
        conflict = self.dialog(
            protocol("error", [], detail="registered by another application")
        )
        self.assertEqual(conflict.cards[0].buttons, {})
        self.assertIn("another application", conflict.cards[0].detail_label.text())

    def test_declined_confirmation_runs_nothing(self):
        dialog = self.dialog(protocol("not_installed", ["install"]))
        self.answers = [False]
        dialog.cards[0].buttons["install"].click()
        self.assertEqual(len(self.services), 1)
        self.assertIn("goexport", self.questions[0])

    def test_install_runs_in_background_and_refreshes(self):
        dialog = self.dialog(protocol("not_installed", ["install"]))
        self.answers = [True]
        dialog.cards[0].buttons["install"].click()

        install = self.services[-1]
        self.assertEqual(install.arguments, ["-y", "install", "protocol"])
        self.assertTrue(dialog.busy)
        self.assertTrue(dialog.progress.isVisibleTo(dialog))
        self.assertFalse(dialog.refresh_button.isEnabled())
        self.assertFalse(dialog.close_button.isEnabled())
        self.assertFalse(dialog.cards[0].buttons["install"].isEnabled())
        dialog.reject()
        self.assertTrue(dialog.busy)

        install.succeed(
            {"command": "install", "action": "installed", "message": "Installed."}
        )
        refresh = self.services[-1]
        self.assertEqual(refresh.arguments, ["status"])
        refresh.succeed(
            {"components": [protocol("installed", ["repair", "uninstall"])]}
        )
        self.assertFalse(dialog.busy)
        self.assertEqual(dialog.status.text(), "Installed.")
        self.assertEqual(dialog.cards[0].state_label.text(), "Installed")
        self.assertTrue(dialog.cards[0].buttons["uninstall"].isEnabled())

    def test_repair_and_uninstall_arguments(self):
        dialog = self.dialog(protocol("stale", ["repair", "uninstall"]))
        self.answers = [True]
        dialog.cards[0].buttons["repair"].click()
        self.assertEqual(
            self.services[-1].arguments, ["-y", "install", "protocol", "--reinstall"]
        )
        self.services[-1].succeed({"message": "Repaired."})
        self.services[-1].succeed(
            {"components": [protocol("installed", ["repair", "uninstall"])]}
        )

        self.answers = [True]
        dialog.cards[0].buttons["uninstall"].click()
        self.assertEqual(self.services[-1].arguments, ["-y", "uninstall", "protocol"])

    def test_failure_is_shown_and_status_is_refreshed(self):
        dialog = self.dialog(protocol("not_installed", ["install"]))
        self.answers = [True]
        dialog.cards[0].buttons["install"].click()
        self.services[-1].fail("Could not write the key.", "traceback text")

        self.critical.assert_called_once()
        self.assertEqual(dialog.details.toPlainText(), "traceback text")
        self.assertEqual(self.services[-1].arguments, ["status"])
        self.services[-1].succeed(
            {"components": [protocol("not_installed", ["install"])]}
        )
        self.assertEqual(dialog.status.text(), "Could not write the key.")

    def test_failed_status_check_does_not_loop(self):
        dialog = ComponentsDialog(service_factory=self.factory, confirm=self.confirm)
        self.addCleanup(dialog.deleteLater)
        self.services[-1].fail("Unable to start GoExport.")
        self.assertEqual(len(self.services), 1)


class WindowComponentsTests(GuiTestCase):
    def test_advanced_panel_opens_components_page(self):
        window = MainWindow()
        self.addCleanup(window.close)
        self.assertTrue(window.advanced_panel.isAncestorOf(window.components_button))
        with patch("goexport_gui.window.ComponentsDialog") as dialog:
            window.components_button.click()
        dialog.assert_called_once_with(window)
        dialog.return_value.exec.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
