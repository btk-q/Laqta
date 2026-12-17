"""What the user sees when something in Laqta breaks: a plain message and a button that saves
the diagnostic file, instead of a raw error box full of code.

Used for errors inside the running app (Qt and background threads) and for a failure to start.
Every problem is written to the log; the window is shown at most once per run, so a fault that
repeats cannot bury the screen in boxes.
"""

from __future__ import annotations

import logging
import sys
import threading
import traceback
from pathlib import Path

log = logging.getLogger(__name__)
_shown = threading.Event()


def describe(error: BaseException) -> str:
    """One line for people: the kind of error and its message, no code."""
    text = str(error).strip().splitlines()[0][:200] if str(error).strip() else ""
    return f"{type(error).__name__}: {text}" if text else type(error).__name__


def save_diagnostics(parent=None) -> Path | None:
    """Ask where, then write the diagnostic zip (health checks, log, settings without secrets)."""
    import datetime

    from PySide6.QtWidgets import QFileDialog

    from ..core import health
    from ..i18n import t
    from ..storage import config

    try:
        cfg = config.load()
    except (OSError, ValueError):
        cfg = dict(config.DEFAULTS)
    name = t("health.zip_name", date=datetime.date.today().isoformat()) + ".zip"
    chosen, _ = QFileDialog.getSaveFileName(parent, t("health.zip"), str(Path.home() / "Desktop" / name), "Zip (*.zip)")
    if not chosen:
        return None
    return health.write_zip(Path(chosen), cfg, health.checks(health.gather(cfg)))


def show(error: BaseException, fatal: bool = False) -> None:
    """The message box. On the GUI thread only."""
    from PySide6.QtWidgets import QApplication, QMessageBox

    from ..i18n import t

    if QApplication.instance() is None:
        QApplication([])
    box = QMessageBox()
    box.setIcon(QMessageBox.Icon.Warning)
    box.setWindowTitle(t("problem.title"))
    box.setText(t("problem.fatal" if fatal else "problem.text"))
    box.setInformativeText(describe(error))
    box.setDetailedText("".join(traceback.format_exception(error)))
    save = box.addButton(t("problem.save"), QMessageBox.ButtonRole.ActionRole)
    box.addButton(t("problem.close" if fatal else "problem.continue"), QMessageBox.ButtonRole.AcceptRole)
    box.exec()
    if box.clickedButton() is save:
        try:
            save_diagnostics()
        except Exception:
            log.exception("could not save the diagnostic file")


def install(post) -> None:
    """Catch what nobody else catches. `post(fn)` runs fn on the GUI thread."""

    def report(kind, error, trace) -> None:
        if issubclass(kind, KeyboardInterrupt):
            return sys.__excepthook__(kind, error, trace)
        log.error("unexpected error", exc_info=(kind, error, trace))
        if not _shown.is_set():
            _shown.set()
            post(lambda: show(error))

    sys.excepthook = report
    threading.excepthook = lambda args: report(args.exc_type, args.exc_value, args.exc_traceback)


ISSUES = "https://github.com/btk-q/Laqta/issues/new"


def report_path(desktop: Path, today: str) -> Path:
    """Where the report goes: the Desktop, under a name that does not overwrite an earlier one. Pure."""
    from ..i18n import t

    base = t("health.zip_name", date=today)
    path, n = desktop / f"{base}.zip", 2
    while path.exists():
        path, n = desktop / f"{base} ({n}).zip", n + 1
    return path


def report(parent=None) -> None:
    """Report a problem: the user says what went wrong, Laqta saves the diagnostic zip to the
    Desktop and shows it. Nothing is sent anywhere; the user sends the file themselves."""
    import datetime
    import subprocess
    import webbrowser

    from PySide6.QtCore import QStandardPaths
    from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout

    from ..core import health
    from ..i18n import t
    from ..storage import config

    dialog = QDialog(parent)
    dialog.setWindowTitle(t("report.title"))
    dialog.resize(520, 380)
    layout = QVBoxLayout(dialog)
    intro = QLabel(t("report.intro"))
    intro.setWordWrap(True)
    note = QPlainTextEdit()
    note.setPlaceholderText(t("report.placeholder"))
    status = QLabel()
    status.setObjectName("hint")
    status.setWordWrap(True)
    save, issues, close = QPushButton(t("report.save")), QPushButton(t("report.github")), QPushButton(t("problem.close"))
    save.setObjectName("primary")
    buttons = QHBoxLayout()
    buttons.addWidget(issues)
    buttons.addStretch(1)
    buttons.addWidget(close)
    buttons.addWidget(save)
    for widget in (intro, note, status):
        layout.addWidget(widget)
    layout.addLayout(buttons)

    def do_save() -> None:
        try:
            try:
                cfg = config.load()
            except (OSError, ValueError):
                cfg = dict(config.DEFAULTS)
            desktop = Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DesktopLocation) or Path.home())
            path = health.write_zip(report_path(desktop, datetime.date.today().isoformat()), cfg,
                                    health.checks(health.gather(cfg)), note=note.toPlainText())
        except Exception as e:
            log.exception("could not save the problem report")
            return status.setText(t("health.zip_failed", error=e))
        log.info("problem report saved")
        status.setText(t("report.saved", name=path.name))
        subprocess.Popen(["explorer", "/select,", str(path)])  # show the file, so it is easy to attach

    save.clicked.connect(do_save)
    issues.clicked.connect(lambda: webbrowser.open(ISSUES))
    close.clicked.connect(dialog.accept)
    dialog.exec()
