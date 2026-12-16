"""Synthetic administrative download and multipart boundary regressions."""
import asyncio
import hashlib
import io
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.services import source_acquisition, source_service
from app.services.upload_streaming import read_upload_within_limit


@pytest.mark.parametrize("length", [None, "invalid", "1000"])
@pytest.mark.parametrize("size", [9, 10])
def test_multipart_request_length_does_not_reject_valid_file(length, size):
    class Upload:
        def __init__(self):
            self.file = io.BytesIO(b"x" * size)
        async def read(self, amount):
            return self.file.read(amount)
    assert asyncio.run(read_upload_within_limit(Upload(), 10,
        content_length_header=length, chunk_size=4)) == b"x" * size


def test_admin_download_overflow_preserves_existing_source(tmp_path, monkeypatch):
    old = tmp_path / "existing.pdf"
    old.write_bytes(b"previous")
    source = SimpleNamespace(id=1, download_url="https://example.invalid/source.pdf",
        local_path=str(old), sha256=hashlib.sha256(b"previous").hexdigest(),
        content_type="application/pdf", final_url="https://example.invalid/old.pdf",
        processing_status="completed", processing_error=None)
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = source
    monkeypatch.setattr(source_service, "DOWNLOAD_DIR", tmp_path / "versions")
    monkeypatch.setattr(source_acquisition, "MAX_DOWNLOAD_BYTES", 4)
    class Response(io.BytesIO):
        headers = {"content-type": "application/pdf"}
        def geturl(self):
            return source.download_url
    monkeypatch.setattr(source_acquisition, "urlopen", lambda *a, **kw: Response(b"oversized"))
    result = source_service.SourceService.download_source(db, 1)
    assert result.get("error") == "Download failed."
    db.commit.assert_not_called()
    assert source.local_path == str(old)
    assert source.sha256 == hashlib.sha256(b"previous").hexdigest()
    assert source.processing_status == "completed"
    assert old.read_bytes() == b"previous"
    assert not list((tmp_path / "versions").rglob("*.part"))


def test_truncated_download_cannot_publish(tmp_path, monkeypatch):
    from tests.source_fakes import SourceResponse
    response = SourceResponse(content=b"short", url="https://example.invalid/source.pdf",
        headers={"content-length": "20"})
    monkeypatch.setattr(source_acquisition, "urlopen", lambda *a, **kw: response)
    target = tmp_path / "partial"
    with pytest.raises(ValueError, match="declared length"):
        source_acquisition.download_source(response.url, target)
    assert not target.exists()


@pytest.mark.postgres
@pytest.mark.parametrize("size,status", [(9, 200), (10, 200), (11, 400)])
def test_actual_multipart_limit_and_persistence(postgres_transaction_session, tmp_path, monkeypatch, size, status):
    from fastapi.testclient import TestClient
    from sqlalchemy import select
    from app.main import app
    from app.database.models import CaseAsset
    from app.database.session import get_db
    from app.services.case_service import CaseService
    from app.settings import get_settings
    db = postgres_transaction_session
    case = CaseService.create_case(db, question="Synthetic multipart boundary", user_name="Synthetic")
    monkeypatch.setattr("app.services.case_asset_service.CASE_ASSET_DIR", tmp_path)
    monkeypatch.setattr("app.api.routes.cases.get_settings", lambda: get_settings().model_copy(update={"case_asset_max_upload_bytes": 10}))
    app.dependency_overrides[get_db] = lambda: db
    try:
        response = TestClient(app).post(f"/cases/{case.case_uuid}/assets",
            files={"file": ("synthetic.txt", b"x" * size, "text/plain")})
    finally:
        app.dependency_overrides.pop(get_db, None)
    assert response.status_code == status
    rows = db.scalars(select(CaseAsset).where(CaseAsset.case_id == case.id)).all()
    files = [path for path in tmp_path.rglob("*") if path.is_file()]
    if status == 200:
        assert len(rows) == len(files) == 1
        assert rows[0].file_size == size
        assert files[0].read_bytes() == b"x" * size
    else:
        assert not rows and not files
