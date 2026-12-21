# SPDX-License-Identifier: Apache-2.0
"""Session credentials and pinned transports for the native DEB profile only."""
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
import http.client
import ipaddress
import os
import secrets
import ssl
from urllib import request as urllib_request
from urllib.error import URLError
from urllib.parse import urlsplit

_enabled = False
_session = None
_endpoint = "127.0.0.1:8000"


def enable():
    global _enabled
    _enabled = True


def enabled():
    return _enabled


def _credentials():
    # Only Desktop needs cryptography. Core uses its stdlib TLS implementation.
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID, ExtendedKeyUsageOID

    key = ec.generate_private_key(ec.SECP256R1())
    leaf = ec.generate_private_key(ec.SECP256R1())
    now = datetime.now(timezone.utc)
    issuer = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, secrets.token_hex(16))])
    template = (x509.CertificateBuilder().issuer_name(issuer)
                .not_valid_before(now - timedelta(minutes=1))
                .not_valid_after(now + timedelta(days=7)))
    ca = (template.subject_name(issuer).public_key(key.public_key())
          .serial_number(x509.random_serial_number())
          .add_extension(x509.BasicConstraints(True, 0), critical=True)
          .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), False)
          .add_extension(x509.KeyUsage(False, False, False, False, False, True, True, False, False), True)
          .sign(key, hashes.SHA256()))
    server = (template.subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "CastleArq")]))
              .public_key(leaf.public_key()).serial_number(x509.random_serial_number())
              .add_extension(x509.BasicConstraints(False, None), True)
              .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(key.public_key()), False)
              .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), False)
              .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), False)
              .sign(key, hashes.SHA256()))
    pem = serialization.Encoding.PEM
    private = leaf.private_bytes(pem, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    return ca.public_bytes(pem), server.public_bytes(pem) + private, secrets.token_bytes(32)


class Session:
    def __init__(self, ca, token):
        self.ca = ca
        self.authorization = "Bearer " + token.hex()
        self.context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        self.context.minimum_version = ssl.TLSVersion.TLSv1_3
        self.context.load_verify_locations(cadata=ca.decode("ascii"))


def spawn(factory, argv, **options):
    global _session
    if not _enabled:
        return factory(argv, **options)
    if argv[1:6] != ["-I", "-B", "-m", "castlearq.main", "serve"]:
        raise OSError("Unexpected private launch command")
    if _session is not None and _session.process.poll() is None:
        raise OSError("Core already running")
    _session = None
    ca, pem, token = _credentials()
    candidate = Session(ca, token)
    with ExitStack() as stack:
        descriptors = []
        for data in (pem, token):
            fd = os.memfd_create("session")
            stack.callback(os.close, fd)
            os.fchmod(fd, 0o600)
            if os.write(fd, data) != len(data):
                raise OSError("Cannot initialize session")
            os.lseek(fd, 0, os.SEEK_SET)
            descriptors.append(fd)
        parent = os.pidfd_open(os.getpid())
        stack.callback(os.close, parent)
        descriptors.append(parent)
        command = [*argv[:4], "castlearq.deb_private", *map(str, descriptors), *argv[5:]]
        candidate.process = factory(command, pass_fds=tuple(descriptors), **options)
        _session = candidate
        return candidate.process


def _current(url):
    parts = urlsplit(url)
    session = _session
    if (parts.scheme != "http" or parts.netloc != _endpoint or parts.fragment
            or session is None or session.process.poll() is not None):
        raise URLError("Private Core unavailable")
    return session


class _NoRedirect(urllib_request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def urlopen(request, *, timeout):
    if not _enabled:
        return urllib_request.urlopen(request, timeout=timeout)
    if isinstance(request, str):
        request = urllib_request.Request(request)
    session = _current(request.full_url)
    secure = urllib_request.Request("https:" + request.full_url[5:], data=request.data,
                          headers=dict(request.header_items()), method=request.get_method())
    secure.add_unredirected_header("Authorization", session.authorization)
    opener = urllib_request.build_opener(urllib_request.ProxyHandler({}), _NoRedirect(),
                               urllib_request.HTTPSHandler(context=session.context))
    return opener.open(secure, timeout=timeout)


def stream_connection(factory, host, port, timeout):
    if not _enabled:
        return factory(host, port, timeout=timeout)
    session = _current(f"http://{host}:{port}/")

    class Connection(http.client.HTTPSConnection):
        def putrequest(self, *args, **kwargs):
            super().putrequest(*args, **kwargs)
            self.putheader("Authorization", session.authorization)
    return Connection(host, port, timeout=timeout, context=session.context)


def configure_qt(manager, request):
    if not _enabled:
        return
    from PySide6.QtNetwork import (QNetworkProxy, QNetworkRequest, QSsl,
                                   QSslCertificate, QSslSocket)
    url = request.url()
    session = _current(url.toString())
    # QNetworkAccessManager pools connections by origin across Core restarts.
    # A new child has an independent trust anchor even on the same port.
    if getattr(manager, "_desktop_ca", None) != session.ca:
        manager.clearAccessCache()
        manager.setProxy(QNetworkProxy(QNetworkProxy.ProxyType.NoProxy))
        manager._desktop_ca = session.ca
    url.setScheme("https")
    request.setUrl(url)
    request.setAttribute(QNetworkRequest.Attribute.RedirectPolicyAttribute,
                         QNetworkRequest.RedirectPolicy.ManualRedirectPolicy)
    request.setAttribute(QNetworkRequest.Attribute.Http2AllowedAttribute, False)
    config = request.sslConfiguration()
    cert = QSslCertificate(session.ca)
    if cert.isNull():
        raise URLError("Invalid private CA")
    config.setCaCertificates([cert])
    config.setPeerVerifyMode(QSslSocket.PeerVerifyMode.VerifyPeer)
    config.setProtocol(QSsl.SslProtocol.TlsV1_3)
    request.setSslConfiguration(config)
    request.setRawHeader(b"Authorization", session.authorization.encode("ascii"))
