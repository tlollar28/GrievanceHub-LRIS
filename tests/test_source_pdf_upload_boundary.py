"""Administrative PDF upload limits, immutable versions and failure cleanup."""
import hashlib
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

from fastapi import HTTPException, UploadFile
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.api.routes import sources
from app.database.models import SourceDocument
from app.database.session import get_db
from app.main import app
from app.settings import reset_settings


@pytest.fixture(autouse=True)
def fresh_settings():
    reset_settings()
    yield
    reset_settings()


@pytest.fixture
def upload_context(tmp_path, monkeypatch, synthetic_report_pdf):
    limit = 64 * 1024 + len(synthetic_report_pdf)
    monkeypatch.setenv("CASE_ASSET_MAX_UPLOAD_BYTES", str(limit))
    monkeypatch.setenv("GRIEVANCEHUB_ADMIN_API_KEY", "synthetic-upload-admin")
    monkeypatch.setenv("GRIEVANCEHUB_API_KEY", "synthetic-upload-reader")
    storage = tmp_path / "sources"
    monkeypatch.setattr(sources, "SOURCE_UPLOAD_DIR", storage)
    engine = create_engine("sqlite+pysqlite:///:memory:",
                           connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SourceDocument.__table__.create(engine)
    with Session(engine) as db:
        monkeypatch.setitem(app.dependency_overrides, get_db, lambda: db)
        client = TestClient(app)
        try:
            yield SimpleNamespace(client=client, engine=engine, storage=storage,
                                  limit=limit, pdf=synthetic_report_pdf)
        finally:
            client.close()
    engine.dispose()


def upload(context, content, key="synthetic-upload-admin", source_id="synthetic-pdf"):
    return context.client.post(
        "/sources/upload-pdf/", headers={"X-API-Key": key} if key else {},
        data={"source_id": source_id, "name": "Synthetic PDF", "source_type": "CONTRACT",
              "official_page": "https://example.invalid/source", "is_current": "true"},
        files={"file": ("same.pdf", content, "application/pdf")},
    )


@pytest.mark.parametrize("extra", [1, 64 * 1024])
def test_oversized_pdf_leaves_no_file_directory_or_record(upload_context, extra):
    context = upload_context
    content = context.pdf + b" " * (context.limit + extra - len(context.pdf))
    response = upload(context, content)
    assert response.status_code == 413
    assert "maximum size" in response.json()["detail"]
    assert list(context.storage.iterdir()) == []
    with Session(context.engine) as db:
        assert db.scalars(select(SourceDocument)).all() == []


@pytest.mark.parametrize("delta", [-1, 0])
def test_pdf_at_or_below_limit_preserves_successful_upload(upload_context, delta):
    context = upload_context
    content = context.pdf + b" " * (context.limit + delta - len(context.pdf))
    response = upload(context, content)
    assert response.status_code == 200
    payload = response.json()
    with Session(context.engine) as db:
        rows = db.scalars(select(SourceDocument)).all()
        assert len(rows) == 1
        source = rows[0]
        published = Path(source.local_path)
        assert published.name == "content.pdf"
        assert published.parent.parent == context.storage
        assert published.read_bytes() == content
        assert source.sha256 == payload["sha256"] == hashlib.sha256(content).hexdigest()
        assert source.id == payload["id"]
        assert source.source_id == payload["source_id"] == "synthetic-pdf"
        assert source.name == payload["name"] == "Synthetic PDF"
        assert source.source_type == payload["source_type"] == "CONTRACT"
        assert source.is_current is payload["is_current"] is True
        assert source.official_page == "https://example.invalid/source"
        assert source.download_url is None
        assert source.processing_status == "pending"
        assert sorted(context.storage.rglob("*")) == sorted([published.parent, published])


def test_rejected_upload_preserves_existing_source_version(upload_context):
    context = upload_context
    first = upload(context, context.pdf, source_id="existing")
    assert first.status_code == 200
    before = {p.relative_to(context.storage): p.read_bytes()
              for p in context.storage.rglob("*") if p.is_file()}
    oversized = context.pdf + b" " * (context.limit + 1 - len(context.pdf))
    assert upload(context, oversized, source_id="rejected").status_code == 413
    assert {p.relative_to(context.storage): p.read_bytes()
            for p in context.storage.rglob("*") if p.is_file()} == before
    assert len(list(context.storage.iterdir())) == 1
    with Session(context.engine) as db:
        assert [row.source_id for row in db.scalars(select(SourceDocument))] == ["existing"]


@pytest.mark.parametrize("key,status", [(None, 401), ("synthetic-upload-reader", 403)])
def test_upload_still_requires_administrator(upload_context, key, status):
    context = upload_context
    assert upload(context, context.pdf, key=key).status_code == status
    assert not context.storage.exists()
    with Session(context.engine) as db:
        assert db.scalars(select(SourceDocument)).all() == []


def test_oversized_stream_stops_after_limit_probe(tmp_path, monkeypatch):
    monkeypatch.setenv("CASE_ASSET_MAX_UPLOAD_BYTES", "10")
    monkeypatch.setattr(sources, "SOURCE_UPLOAD_DIR", tmp_path)

    class Stream(BytesIO):
        def read(self, size=-1):
            assert 0 < size <= 64 * 1024
            return super().read(size)

    stream = Stream(b"x" * 100)
    db = MagicMock()
    with pytest.raises(HTTPException) as error:
        sources.upload_pdf_source(
            source_id="synthetic", name="Synthetic", source_type="CONTRACT",
            official_page=None, is_current=True,
            file=UploadFile(filename="synthetic.pdf", file=stream), db=db, principal=None,
        )
    assert error.value.status_code == 413
    assert stream.tell() == 11
    assert list(tmp_path.iterdir()) == []
    db.add.assert_not_called()
    db.commit.assert_not_called()
