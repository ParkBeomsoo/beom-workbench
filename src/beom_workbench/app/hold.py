"""Hold a page open in the toolkit's own browser engine while the design detector reads it through the engine's DevTools port.

    python -m beom_workbench.app.hold  < '{"urls": ["http://127.0.0.1:3000/"], "argv": ["impeccable", "detect", "--json"]}'

The detector's own address scan starts whichever Chromium-based browser the machine has, on the graphics card. While another job
fills the card that browser's screenshots stall: one address took 386 s and 407 s (measured twice, card full by a model job) against
12 s on a browser without the card, and the detector then skips its pixel pass (contrast) and says so only on stderr. The toolkit's
engine draws without the card (core/screens.engine_env): the same page held here was read in 15 s with the same findings. A machine
without an installed browser can scan addresses too.

stdin:  {"urls": [...], "argv": [detector, "detect", "--json", ...], "size": [1280, 800]}
stdout: one JSON line, {"pages": [{"url", "loaded", "code", "out", "err"}]} in the order of urls. `code` is the detector's exit
        status (None when the page did not load or the detector did not start).
The DevTools port listens on 127.0.0.1 only and only while this process lives; the detector is told the port with --cdp."""
from __future__ import annotations

import json
import os
import socket
import sys

READY_LOOKS = 50  # limit: a page whose fonts never finish loading is read as it stands after about 5 s — what a visitor sees by then
READY_JS = "document.readyState === 'complete' && (!document.fonts || document.fonts.status === 'loaded')"


def main() -> int:
    spec = json.loads(sys.argv[1] if len(sys.argv) > 1 else sys.stdin.buffer.read().decode("utf-8-sig"))
    urls = [str(u) for u in spec.get("urls") or []]
    argv = [str(a) for a in spec.get("argv") or []]
    size = spec.get("size") or [1280, 800]
    width, height = int(size[0]), int(size[1])
    if not urls or not argv:
        sys.stdout.write(json.dumps({"pages": []}) + "\n")
        return 0
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    os.environ["QTWEBENGINE_REMOTE_DEBUGGING"] = f"127.0.0.1:{port}"
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--disable-gpu --disable-lcd-text")
    os.environ.setdefault("QSG_RHI_PREFER_SOFTWARE_RENDERER", "1")  # no device on the graphics card either (core/screens.engine_env)
    from PySide6.QtCore import QProcess, QTimer, QUrl
    from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile
    from PySide6.QtWebEngineWidgets import QWebEngineView
    from PySide6.QtWidgets import QApplication

    app = QApplication([])

    class Page(QWebEnginePage):
        # The browser's own alert/confirm/prompt windows wait for an answer nobody gives in an engine that is not shown
        def javaScriptAlert(self, origin, msg):  # noqa: N802 — Qt's name
            pass

        def javaScriptConfirm(self, origin, msg):  # noqa: N802
            return True

        def javaScriptPrompt(self, origin, msg, default):  # noqa: N802
            return (False, "")

    view = QWebEngineView()
    prof = QWebEngineProfile(view)  # a profile without a name keeps nothing on disk
    view.setPage(Page(prof, view))
    view.resize(width, height)
    view.show()
    rows: list[dict] = []
    # stage: "load" until the page's load ends, "settle" while its fonts come in, "scan" while the detector reads it
    state = {"i": -1, "stage": "", "looks": 0, "proc": None}

    def step():
        state["i"] += 1
        if state["i"] >= len(urls):
            sys.stdout.write(json.dumps({"pages": rows}, ensure_ascii=False) + "\n")
            sys.stdout.flush()
            app.quit()
            return
        state.update(stage="load", looks=0, proc=None)
        view.load(QUrl(urls[state["i"]]))

    def row(loaded: bool, code, out: str = "", err: str = ""):
        state["stage"] = ""
        rows.append({"url": urls[state["i"]], "loaded": loaded, "code": code, "out": out, "err": err})
        QTimer.singleShot(0, step)

    def loaded(ok: bool):
        if state["stage"] != "load":  # a later load of the same page (its own reload or a redirect after the scan began)
            return
        if not ok:
            return row(False, None, err="the page did not load")
        state["stage"] = "settle"
        look()

    def look():
        state["looks"] += 1
        view.page().runJavaScript(READY_JS, 0, settled)

    def settled(ready):
        if state["stage"] != "settle":
            return
        if ready or state["looks"] >= READY_LOOKS:
            return scan()
        QTimer.singleShot(100, look)

    def scan():
        state["stage"] = "scan"
        proc = QProcess(app)
        state["proc"] = proc
        proc.setProgram(argv[0])
        proc.setArguments([*argv[1:], "--cdp", str(port)])
        proc.finished.connect(lambda code, _status: ended(proc, code))
        proc.errorOccurred.connect(lambda _e: ended(proc, None) if proc.state() == QProcess.ProcessState.NotRunning else None)
        proc.start()

    def ended(proc, code):
        if state["stage"] != "scan" or state["proc"] is not proc:  # a crash reports twice (errorOccurred, then finished)
            return
        out = bytes(proc.readAllStandardOutput()).decode("utf-8", "replace")
        err = bytes(proc.readAllStandardError()).decode("utf-8", "replace")
        row(True, code, out, err or ("" if code is not None else proc.errorString()))

    view.loadFinished.connect(loaded)
    QTimer.singleShot(0, step)
    app.exec()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
