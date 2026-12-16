"""Actual loopback TLS I/O; production destination policy is tested separately."""
from datetime import datetime, timedelta, timezone
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ssl
import threading
import time

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
import pytest

from app.services import source_acquisition, source_http


@pytest.fixture
def publisher(tmp_path, monkeypatch):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "publisher.example")])
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
        .public_key(key.public_key()).serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=1)).not_valid_after(now + timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName("publisher.example")]), critical=False)
        .sign(key, hashes.SHA256()))
    cert_path, key_path = tmp_path / "synthetic-cert.pem", tmp_path / "synthetic-key.pem"
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "application/pdf")
            self.end_headers()
            if self.path == "/stall":
                time.sleep(.15)
            try:
                self.wfile.write(b"synthetic bytes")
            except (OSError, ssl.SSLError):
                pass  # Client deliberately disconnects in timeout/overflow tests.
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_context.load_cert_chain(cert_path, key_path)
    server.socket = server_context.wrap_socket(server.socket, server_side=True)
    client_context = ssl.create_default_context(cafile=str(cert_path))
    original = source_http._PublicHTTPSConnection
    class LocalTestConnection(original):
        def __init__(self, *args, **kwargs):
            kwargs["context"] = client_context
            super().__init__(*args, **kwargs)
            self.port = server.server_port
    # Only the fixture's destination/CA differ: redirects, TLS hostname check,
    # streaming, deadlines and actual filesystem writes use production code.
    monkeypatch.setattr(source_http, "_PublicHTTPSConnection", LocalTestConnection)
    monkeypatch.setattr(source_http, "public_destination", lambda *args: "127.0.0.1")
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield "https://publisher.example"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_real_tls_download_metadata(publisher, tmp_path):
    destination = tmp_path / "download"
    result = source_acquisition.download_source(publisher + "/document", destination)
    assert destination.read_bytes() == b"synthetic bytes"
    assert result.sha256 == hashlib.sha256(destination.read_bytes()).hexdigest()
    assert result.content_type == "application/pdf"
    assert result.final_url == publisher + "/document"


@pytest.mark.parametrize("kind", ["overflow", "stall"])
def test_real_tls_refusal_leaves_no_partial_download(publisher, tmp_path, monkeypatch, kind):
    if kind == "overflow":
        monkeypatch.setattr(source_acquisition, "MAX_DOWNLOAD_BYTES", 4)
    else:
        monkeypatch.setattr(source_acquisition, "SOCKET_TIMEOUT_SECONDS", .03)
    destination = tmp_path / "download"
    with pytest.raises((OSError, ValueError)):
        source_acquisition.download_source(publisher + "/" + kind, destination)
    assert not destination.exists()
