#!/usr/bin/python3.14 -IBS
"""Exercise extracted DEB in a temporary HOME. Never contact an existing listener."""
import http.client
from contextlib import closing
import json
import os
from pathlib import Path
import runpy
import socket
import ssl
import subprocess
import sys
import tempfile
import time
from urllib.error import URLError

BASE = "http://127.0.0.1:8000"


def clean_home(tmp):
    os.environ.clear()
    os.environ.update(HOME=tmp, XDG_RUNTIME_DIR=tmp, LANG="C.UTF-8", PATH="/usr/bin:/bin")


def prepare():
    launch = runpy.run_path(str(Path(sys.argv[1]).resolve()/"usr/bin/castlearq-desktop"))
    pin = launch["prepare"]()
    if len(sys.argv) > 2:
        # Optional Ubuntu-provided modules extracted without system installation.
        sys.path.insert(1, str(Path(sys.argv[2]).resolve()/"usr/lib/python3/dist-packages"))
        plugins = Path(sys.argv[2]).resolve()/"usr/lib/x86_64-linux-gnu/qt6/plugins"
        if plugins.exists():
            os.environ["QT_PLUGIN_PATH"] = str(plugins)
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    return launch, pin


def request(session, headers, method="GET", path="/health"):
    conn = http.client.HTTPSConnection("127.0.0.1", 8000, context=session.context, timeout=3)
    try:
        conn.request(method, path, headers=headers)
        r = conn.getresponse()
        r.read()
        return r.status
    finally:
        conn.close()


def exercise():
    launch, pin = prepare()
    from castlearq_desktop.core import deb_transport as dt
    from castlearq_desktop.core.private_core import owns_native_listener
    from PySide6.QtCore import QEventLoop, QTimer, qVersion
    from PySide6.QtWidgets import QApplication
    from PySide6.QtSvg import QSvgRenderer
    from castlearq_desktop.core.model_hub_client import ModelHubClient

    app = QApplication([])
    assert QSvgRenderer(str(launch["ROOT"]/"desktop/castlearq_desktop/assets/castlearq-icon-dark.svg")).isValid()
    assert dt.__file__.startswith(str(launch["ROOT"]))
    print("Qt", qVersion(), "SVG OK")
    subprocess.run([pin["python"], "-I", "-B", "-c", """
from castlearq.api import APIConfigurationError, build_server
try:
    server = build_server()
except APIConfigurationError as exc:
    assert "authenticated session" in str(exc)
else:
    server.server_close()
    raise AssertionError("anonymous server")
"""], check=True, timeout=10)
    print("Packaged public listener rejected")
    dt.enable()
    from castlearq_desktop.core.download_service import build_list_argv, build_store_argv
    for builder in (build_store_argv, build_list_argv):
        assert builder(pin["python"])[1:3] == ["-I", "-B"]
    hub = ModelHubClient()
    def qt_health(client):
        loop = QEventLoop()
        result = []
        client.request("GET", "/health", lambda status, body: (result.append(status), loop.quit()))
        QTimer.singleShot(4000, loop, loop.quit)
        loop.exec()
        return result

    previous = None
    for generation in range(2):
        child = dt.spawn(subprocess.Popen, [pin["python"], "-I", "-B", "-m", "castlearq.main", "serve"],
                         stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         start_new_session=True)
        session = dt._session
        try:
            for _ in range(160):
                if owns_native_listener(child.pid) or child.poll() is not None:
                    break
                time.sleep(.05)
            assert owns_native_listener(child.pid), child.poll()
            for name in ("cmdline","environ"):
                assert session.authorization.split()[1].encode() not in Path(f"/proc/{child.pid}/{name}").read_bytes()
            for path in ("/health", "/v1/models", "/v1/artifacts"):
                with dt.urlopen(BASE+path, timeout=4) as response:
                    body = json.load(response)
                    assert response.status == 200
                    if path == "/health":
                        assert body["version"] == pin["version"]
                assert request(session, {}, path=path) == 401
            assert request(session, {}, "POST", "/v1/chat/sessions") == 401
            assert request(session, {}, "DELETE", "/v1/chat/sessions/anything") == 401
            assert request(session, {"Authorization":"Bearer wrong"}) == 401
            if previous is not None:
                assert previous.ca != session.ca and previous.authorization != session.authorization
                assert request(session, {"Authorization":previous.authorization}) == 401
                try:
                    request(previous, {})
                except ssl.SSLCertVerificationError:
                    pass
                else:
                    raise AssertionError("wrong TLS identity accepted")
                real_ca = session.ca
                session.ca = previous.ca
                try:
                    assert qt_health(ModelHubClient(app)) == [0], "Qt accepted a foreign TLS server"
                finally:
                    session.ca = real_ca
            previous = session
            with socket.create_connection(("127.0.0.1", 8000),timeout=3) as probe:
                probe.sendall(b"GET /health HTTP/1.0\r\n\r\n")
                try:
                    assert not probe.recv(100)
                except ConnectionResetError:
                    pass
            for bad in ("http://localhost:8000/", "http://127.0.0.1:8001/", "http://example.org/"):
                try:
                    dt.urlopen(bad, timeout=1)
                except URLError:
                    pass
                else:
                    raise AssertionError("unapproved URL")
            assert qt_health(hub) == [200]
            with closing(dt.stream_connection(http.client.HTTPConnection,"127.0.0.1",8000,4)) as conn:
                conn.request("GET", "/health")
                assert conn.getresponse().status == 200
            print("session",generation+1,"authenticated TLS, urllib, Qt, stream transport, refusal OK")
        finally:
            child.terminate()
            try:
                out,err = child.communicate(timeout=10)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()
                raise
            assert session.authorization.split()[1].encode() not in out+err
            if child.returncode:
                print("child exit", child.returncode, err[-350:])
        assert child.returncode == 0
        try:
            dt.urlopen(BASE+"/health",timeout=1)
        except URLError:
            pass
        else:
            raise AssertionError("dead session")
    print("rotation, stale clients, exit and no fallback OK")


if __name__ == "__main__":
    assert __debug__ and sys.flags.no_site and sys.flags.isolated
    with tempfile.TemporaryDirectory() as tmp:
        clean_home(tmp)
        exercise()
