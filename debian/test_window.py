#!/usr/bin/python3.14 -IBS
"""Offscreen GUI round trip through the shipped entry, with an empty data tree."""
from pathlib import Path
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_private import clean_home, prepare

def exercise():
    launch, pin = prepare()
    from castlearq_desktop import app
    from castlearq_desktop.core import deb_transport
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication
    deb_transport.enable()
    qt = app.create_application([])
    ready = []
    deadline = time.monotonic() + 15

    def check():
        for w in qt.topLevelWidgets():
            if not isinstance(w, app.MainWindow):
                continue
            if w._core_is_ready() and w._confirmed_core_version == pin["version"]:
                if w._controller.private_core_listener_owned:
                    ready.append(w._confirmed_core_version)
                    print("READY", ready, "owned listener")
                    timer.stop()
                    QTimer.singleShot(800, w, w.close)
                    return
            if time.monotonic() > deadline:
                print("NO READY",w._status_label.text(),w._runtime_readiness_error)
                timer.stop()
                w.close()
                return

    timer = QTimer()
    timer.timeout.connect(check)
    timer.start(100)
    QTimer.singleShot(24000, qt, qt.quit)
    result = app.main([], deb=(pin,launch["verify"]))
    assert result == 0 and ready
    assert deb_transport._session.process.wait(timeout=4) == 0
    assert launch["verify"]() == pin
    print("window: clean close, child reaped and seal unchanged")


if __name__ == "__main__":
    assert __debug__ and sys.flags.no_site and sys.flags.isolated
    with tempfile.TemporaryDirectory() as tmp:
        clean_home(tmp)
        exercise()
