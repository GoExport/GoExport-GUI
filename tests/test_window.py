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

from goexport_gui.browser_picker import (  # noqa: E402
    BrowserMatch,
    browser_picker_config,
)
from goexport_gui.presets import Preset, load_presets  # noqa: E402
from goexport_gui.service import GoExportService  # noqa: E402
from goexport_gui.window import MainWindow  # noqa: E402
from PyQt6.QtCore import Qt  # noqa: E402
from PyQt6.QtWidgets import QApplication, QDialog, QFormLayout  # noqa: E402


class MainWindowBrowserPickerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.window = MainWindow()

    def tearDown(self) -> None:
        self.window.close()

    def _use_preset_with_both_pickers(self) -> None:
        picker = browser_picker_config(
            {
                "start_url": "https://wrapper.example/",
                "video_url_regex": r"^https://wrapper\.example/movie/(?P<id>\w+)$",
                "user_url_regex": r"^https://wrapper\.example/user/(?P<id>[0-9]+)$",
            },
            preset_name="Example",
        )
        self.window._presets = [Preset("Example", {}, picker)]
        self.window.preset.setCurrentIndex(0)
        self.window._apply_preset(0)

    def test_version_is_shown_in_status_bar(self):
        self.assertEqual(
            self.window.version_status.text(),
            self.window.windowTitle().removeprefix("GoExport "),
        )
        self.assertIs(
            self.window.version_status.parentWidget(), self.window.statusBar()
        )

    def test_picker_availability_follows_selected_preset(self):
        self._use_preset_with_both_pickers()
        self.assertTrue(self.window.browse_video.isEnabled())
        self.assertTrue(self.window.browse_user.isEnabled())

        self.window._presets = load_presets()
        self.window._apply_preset(self.window.preset.findText("Wrapper Offline 2.1+"))
        self.assertTrue(self.window.browse_video.isEnabled())
        self.assertFalse(self.window.browse_user.isEnabled())

    def test_video_match_only_updates_video_field(self):
        self.window.movie_id.setText("old-video")
        self.window.user_id.setText("existing-user")

        self.window._apply_browser_match(BrowserMatch("video", "new-video"))

        self.assertEqual(self.window.movie_id.text(), "new-video")
        self.assertEqual(self.window.user_id.text(), "existing-user")

    def test_user_match_only_updates_user_field(self):
        self.window.movie_id.setText("existing-video")
        self.window.user_id.setText("old-user")

        self.window._apply_browser_match(BrowserMatch("user", "new-user"))

        self.assertEqual(self.window.movie_id.text(), "existing-video")
        self.assertEqual(self.window.user_id.text(), "new-user")

    def test_cancel_does_not_update_either_field(self):
        self._use_preset_with_both_pickers()
        self.window.movie_id.setText("video")
        self.window.user_id.setText("user")

        with patch("goexport_gui.window.BrowserDialog") as dialog_type:
            dialog_type.return_value.exec.return_value = QDialog.DialogCode.Rejected
            dialog_type.return_value.selected_match = BrowserMatch("video", "ignored")
            self.window._browse_for_id("video")

        self.assertEqual(self.window.movie_id.text(), "video")
        self.assertEqual(self.window.user_id.text(), "user")
        dialog_type.assert_called_once()
        self.assertEqual(dialog_type.call_args.args[1], "video")

    def test_export_cancel_button_tracks_active_service(self):
        self.assertFalse(self.window.cancel_export_button.isEnabled())
        service = MagicMock()
        service.cancel.return_value = True
        self.window._service = service

        self.window._export_started()
        self.assertTrue(self.window.cancel_export_button.isEnabled())
        self.window._cancel_export()

        service.cancel.assert_called_once_with()
        self.assertFalse(self.window.cancel_export_button.isEnabled())
        self.assertEqual(self.window.status.text(), "Cancelling export...")

        self.window._export_finished()
        self.assertFalse(self.window.cancel_export_button.isEnabled())

    def test_obs_options_are_not_offered(self):
        form = self.window.capturekit_audio.parentWidget().layout()
        labels = [
            form.itemAt(row, QFormLayout.ItemRole.LabelRole).widget().text()
            for row in range(form.rowCount())
        ]
        self.assertIn("Audio capture", labels)
        self.assertNotIn("Capture backend", labels)
        self.assertFalse([label for label in labels if "OBS" in label])

    def test_audio_modes_and_default(self):
        combo = self.window.capturekit_audio
        self.assertEqual(
            [(combo.itemText(i), combo.itemData(i)) for i in range(combo.count())],
            [
                ("Application audio (Chromium only)", "process"),
                ("System audio (all desktop sounds)", "system"),
                ("No audio", "none"),
            ],
        )
        self.assertEqual(combo.currentData(), "process")
        self.assertTrue(combo.isEnabled())
        for index in range(combo.count()):
            self.assertTrue(combo.itemData(index, Qt.ItemDataRole.ToolTipRole))
        form = combo.parentWidget().layout()
        self.assertEqual(form.labelForField(combo).text(), "Audio capture")

    def test_audio_tooltip_follows_selection(self):
        combo = self.window.capturekit_audio
        for index in range(combo.count()):
            combo.setCurrentIndex(index)
            self.assertEqual(
                combo.toolTip(), combo.itemData(index, Qt.ItemDataRole.ToolTipRole)
            )

    def test_audio_selection_reaches_record_command(self):
        self.window.movie_id.setText("movie")
        for mode in ("process", "system", "none"):
            with self.subTest(mode=mode):
                self.window.capturekit_audio.setCurrentIndex(
                    self.window.capturekit_audio.findData(mode)
                )
                options = self.window._options()
                self.assertEqual(options["capturekit_audio"], mode)
                arguments = GoExportService(options)._arguments()
                audio_index = arguments.index("--capturekit-audio")
                self.assertGreater(audio_index, arguments.index("record"))
                self.assertEqual(arguments[audio_index + 1], mode)

    def test_preset_can_override_audio_default(self):
        self.window._presets = [Preset("System audio", {"capturekit_audio": "system"})]
        self.window._apply_preset(0)
        self.assertEqual(self.window.capturekit_audio.currentData(), "system")

    def test_unsupported_application_audio_error_explains_gui_recovery(self):
        message = (
            "CaptureKit cannot capture Chromium's application audio here: "
            "requires build 20348+ (this: 19044)."
        )
        with patch("goexport_gui.window.QMessageBox.critical") as critical:
            self.window._on_failed(message, "original diagnostic")
        text = critical.call_args.args[2]
        self.assertIn(message, text)
        self.assertIn("Open Advanced settings", text)
        self.assertIn("Audio capture", text)
        self.assertIn("System audio", text)
        self.assertIn("No audio", text)
        self.assertEqual(self.window.capturekit_audio.currentData(), "process")
        self.assertIn("original diagnostic", self.window.log_panel.toPlainText())

    def test_other_errors_keep_existing_message(self):
        with patch("goexport_gui.window.QMessageBox.critical") as critical:
            self.window._on_failed("Connection failed", "detail")
        self.assertEqual(
            critical.call_args.args[2],
            "Connection failed\n\nOpen details for troubleshooting information.",
        )


if __name__ == "__main__":
    unittest.main()
