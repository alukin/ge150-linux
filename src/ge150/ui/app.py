"""``ge150`` entry point: open the pedal (or the simulator) and show the editor."""

from __future__ import annotations

import argparse
import logging
import os
import sys
from importlib import resources

from PySide6.QtCore import (
    QCoreApplication,
    QLibraryInfo,
    QLoggingCategory,
    QStandardPaths,
    Qt,
    QTimer,
    QTranslator,
)
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QLabel, QMainWindow

from ge150.i18n import DEFAULT_LANGUAGE, languages, set_language, tr
from ge150.protocol.session import DeviceSession
from ge150.services.editor import Editor
from ge150.ui import scale
from ge150.ui.main_window import MainWindow, create_device_tabs
from ge150.ui.pocket_master_page import PocketMasterPage
from ge150.ui.theme import apply_theme
from ge150.usb import open_transport
from ge150.usb.transport import Transport, TransportError


def _transport(args: argparse.Namespace) -> Transport:
    if args.sim:
        from ge150.sim.sim_transport import SimTransport

        return SimTransport()
    return open_transport(args.backend, args.device)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ge150", description="GE150 graphical editor")
    parser.add_argument("--sim", action="store_true", help="use the built-in simulator")
    parser.add_argument("--backend", choices=("auto", "hidraw", "usb"), default="auto")
    parser.add_argument("--device", help="hidraw node, e.g. /dev/hidraw4")
    parser.add_argument("--language", choices=languages(), default=DEFAULT_LANGUAGE,
                        help="interface language (default: %(default)s)")
    parser.add_argument("-v", "--verbose", action="store_true")
    return parser


def _create_application(language: str) -> QApplication:
    """Initialize Qt before opening a device connection."""
    # Before the QApplication exists: Qt registers the app ID with the desktop portal at
    # start-up, and setting it later makes a second registration that the portal rejects.
    QApplication.setApplicationName("GE150 Editor")
    if QStandardPaths.locate(QStandardPaths.StandardLocation.ApplicationsLocation,
                             "ge150.desktop"):
        # Only when installed: the portal rejects an app ID without a .desktop file.
        QApplication.setDesktopFileName("ge150")
    if "QT_LOGGING_RULES" not in os.environ:
        # Harmless Qt Wayland bug when the focus moves between text fields.
        QLoggingCategory.setFilterRules("qt.qpa.wayland.textinput.warning=false")
    # Qt WebEngine (TONE3000 tab) needs this before the QApplication exists.
    QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    app = QApplication(sys.argv[:1])
    if language != DEFAULT_LANGUAGE:
        # Qt supplies the translations for standard dialog buttons.
        qt_catalog = QTranslator(app)
        qt_directory = QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)
        if qt_catalog.load(f"qtbase_{language}", qt_directory):
            app.installTranslator(qt_catalog)
    scale.apply(app)  # may restart the process with a bigger interface (4K, 1440p)
    apply_theme(app)
    icon = resources.files("ge150.data").joinpath("ge150.svg")
    app.setWindowIcon(QIcon(str(icon)))
    return app


def _pocket_master_window(ge150_error: str) -> QMainWindow:
    status = QLabel(ge150_error)
    status.setTextFormat(Qt.TextFormat.PlainText)
    status.setWordWrap(True)
    status.setAlignment(Qt.AlignmentFlag.AlignCenter)
    tabs = create_device_tabs(status)
    pocket = PocketMasterPage()
    tabs.addTab(pocket, tr("Pocket Master · Bajo"))
    tabs.setCurrentWidget(pocket)
    window = QMainWindow()
    window.setWindowTitle("GE150 Editor")
    window.resize(1280, 820)
    window.setCentralWidget(tabs)
    return window


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    set_language(args.language)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.WARNING)
    app = _create_application(args.language)
    try:
        session = DeviceSession(_transport(args)).start()
    except TransportError as exc:
        message = tr(
            "No se pudo abrir la pedalera:\n{exc}\n\n"
            "Prueba «ge150 --sim» para usar el simulador.", exc=exc,
        )
        pocket_window = _pocket_master_window(message)
        pocket_window.show()
        return app.exec()
    window = MainWindow(Editor(session), session)
    if not args.sim:
        window.add_pocket_master()
    window.show()
    window.start_sync()
    QTimer.singleShot(0, window.offer_shortcuts)  # first start: menu entry and desktop icon
    try:
        code = app.exec()
    finally:
        session.close()
    if code == scale.RESTART:  # the user changed the interface size
        scale.restart()
    return code


if __name__ == "__main__":
    sys.exit(main())
