# Copyright 2026 Nicolas Bruna
# SPDX-License-Identifier: Apache-2.0
"""Asynchronous native Core requests on the fixed Desktop loopback listener."""


from castlearq_desktop.core import deb_transport
from dataclasses import asdict, dataclass
import json
import re
from urllib.parse import urlencode

from PySide6.QtCore import QObject, QUrl
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkProxy, QNetworkRequest


HUB = "/v1/model-hub"
OPERATIONS = HUB + "/acquisitions"
OPERATION_ID = re.compile(r"[0-9a-f]{32}")
COMMIT = re.compile(r"[0-9a-fA-F]{40}")


def observation(value):
    return value.get("value") if isinstance(value, dict) else value


@dataclass(frozen=True)
class Selection:
    repository: str
    filename: str
    revision: str

    @classmethod
    def parse(cls, item):
        repository = item.get("repository")
        filename = item.get("filename")
        revision = observation(item.get("revision"))
        if (isinstance(repository, str) and repository and isinstance(filename, str) and filename
                and isinstance(revision, str) and COMMIT.fullmatch(revision)):
            return cls(repository, filename, revision.lower())
        return None

    def payload(self):
        return asdict(self)


class ModelHubClient(QObject):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._network = QNetworkAccessManager(self)
        self._network.setProxy(QNetworkProxy(QNetworkProxy.ProxyType.NoProxy))
        self._pending = {}

    def request(self, method, path, callback, *, query=None, payload=None):
        suffix = "?" + urlencode(query) if query else ""
        url = QUrl.fromEncoded(("http://127.0.0.1:8000" + path + suffix).encode())
        request = QNetworkRequest(url)
        request.setAttribute(QNetworkRequest.Attribute.RedirectPolicyAttribute,
                             QNetworkRequest.RedirectPolicy.ManualRedirectPolicy)
        request.setTransferTimeout(15_000)
        try:
            deb_transport.configure_qt(self._network, request)
        except OSError:
            callback(0, {"error": "Core privado no disponible."})
            return
        if method == "GET":
            reply = self._network.get(request)
        else:
            body = b"" if payload is None else json.dumps(payload).encode()
            if payload is not None:
                request.setHeader(QNetworkRequest.KnownHeaders.ContentTypeHeader, "application/json")
            reply = self._network.post(request, body)
        self._pending[reply] = callback
        reply.finished.connect(lambda: self._finish(reply))

    def _finish(self, reply):
        callback = self._pending.pop(reply, None)
        try:
            if callback is None:
                return
            status = reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute) or 0
            try:
                body = json.loads(bytes(reply.readAll()))
            except (ValueError, RecursionError):
                body = None
            if not isinstance(body, dict):
                message = "Core no responde." if status == 0 else "Core devolvió una respuesta no válida."
                status, body = 0, {"error": message}
            callback(status, body)
        finally:
            reply.deleteLater()

    def abort(self):
        pending = tuple(self._pending)
        self._pending.clear()
        for reply in pending:
            reply.abort()
