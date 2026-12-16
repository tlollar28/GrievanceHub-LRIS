"""Case-scoped asset file retrieval and access-control tests."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from app.main import app
from app.services.case_asset_service import (
    CaseAssetFilePayload,
    CaseAssetNotFoundError,
    CaseAssetService,
)
from app.services.case_service import CaseNotFoundError

SYNTHETIC_CASE_UUID = "00000000-0000-4000-8000-000000000601"
OTHER_CASE_UUID = "00000000-0000-4000-8000-000000000602"
SYNTHETIC_ASSET_UUID = "00000000-0000-4000-8000-000000000603"
OTHER_ASSET_UUID = "00000000-0000-4000-8000-000000000604"
MISSING_ASSET_UUID = "00000000-0000-4000-8000-000000000699"


def _client() -> TestClient:
    return TestClient(app)


def _case(case_uuid: str = SYNTHETIC_CASE_UUID) -> SimpleNamespace:
    return SimpleNamespace(
        id=11,
        case_uuid=case_uuid,
        user_name="Steward A",
        updated_at=None,
    )


def _row(
    *,
    case_uuid: str = SYNTHETIC_CASE_UUID,
    asset_uuid: str = SYNTHETIC_ASSET_UUID,
    stored_filename: str | None = None,
    stored_path: str | None = "ignored-must-not-be-opened",
    original_filename: str = "note.txt",
    mime_type: str | None = "text/plain",
    status: str = "active",
) -> SimpleNamespace:
    return SimpleNamespace(
        asset_uuid=asset_uuid,
        case_uuid=case_uuid,
        stored_filename=stored_filename or f"{asset_uuid}_note.txt",
        stored_path=stored_path,
        original_filename=original_filename,
        mime_type=mime_type,
        status=status,
    )


def _query_side_effect(case, row):
    def _query(model):
        chain = MagicMock()
        if model.__name__ == "GrievanceCase":
            chain.filter.return_value.first.return_value = case
        else:
            chain.filter.return_value.first.return_value = row
        return chain

    return _query


def test_get_asset_file_returns_body_and_safe_headers(tmp_path, monkeypatch):
    monkeypatch.setattr("app.services.case_asset_service.CASE_ASSET_DIR", tmp_path)
    case_dir = tmp_path / SYNTHETIC_CASE_UUID
    case_dir.mkdir()
    stored_name = f"{SYNTHETIC_ASSET_UUID}_note.txt"
    body = b"usable uploaded material"
    (case_dir / stored_name).write_bytes(body)

    db = MagicMock()
    db.query.side_effect = _query_side_effect(
        _case(),
        _row(stored_filename=stored_name, original_filename="note.txt"),
    )
    payload = CaseAssetService(db).get_asset_file(
        SYNTHETIC_CASE_UUID, SYNTHETIC_ASSET_UUID
    )
    assert payload.content == body
    assert payload.filename == "note.txt"
    assert payload.media_type == "text/plain"
    assert payload.inline is True


def test_get_asset_file_pdf_is_inline(tmp_path, monkeypatch):
    monkeypatch.setattr("app.services.case_asset_service.CASE_ASSET_DIR", tmp_path)
    case_dir = tmp_path / SYNTHETIC_CASE_UUID
    case_dir.mkdir()
    stored_name = f"{SYNTHETIC_ASSET_UUID}_letter.pdf"
    (case_dir / stored_name).write_bytes(b"%PDF-1.4")
    db = MagicMock()
    db.query.side_effect = _query_side_effect(
        _case(),
        _row(
            stored_filename=stored_name,
            original_filename="letter.pdf",
            mime_type="application/pdf",
        ),
    )
    payload = CaseAssetService(db).get_asset_file(
        SYNTHETIC_CASE_UUID, SYNTHETIC_ASSET_UUID
    )
    assert payload.media_type == "application/pdf"
    assert payload.inline is True
    assert payload.filename == "letter.pdf"


def test_unknown_media_type_uses_attachment(tmp_path, monkeypatch):
    monkeypatch.setattr("app.services.case_asset_service.CASE_ASSET_DIR", tmp_path)
    case_dir = tmp_path / SYNTHETIC_CASE_UUID
    case_dir.mkdir()
    stored_name = f"{SYNTHETIC_ASSET_UUID}_archive.zip"
    (case_dir / stored_name).write_bytes(b"PK\x03\x04")
    db = MagicMock()
    db.query.side_effect = _query_side_effect(
        _case(),
        _row(
            stored_filename=stored_name,
            original_filename="archive.zip",
            mime_type="application/zip",
        ),
    )
    payload = CaseAssetService(db).get_asset_file(
        SYNTHETIC_CASE_UUID, SYNTHETIC_ASSET_UUID
    )
    assert payload.inline is False
    assert payload.media_type == "application/zip"


def test_cross_case_asset_is_not_found(tmp_path, monkeypatch):
    monkeypatch.setattr("app.services.case_asset_service.CASE_ASSET_DIR", tmp_path)
    db = MagicMock()
    db.query.side_effect = _query_side_effect(_case(), None)
    service = CaseAssetService(db)
    try:
        service.get_asset_file(SYNTHETIC_CASE_UUID, OTHER_ASSET_UUID)
        raised = False
    except CaseAssetNotFoundError:
        raised = True
    assert raised is True


def test_missing_asset_is_not_found(tmp_path, monkeypatch):
    monkeypatch.setattr("app.services.case_asset_service.CASE_ASSET_DIR", tmp_path)
    db = MagicMock()
    db.query.side_effect = _query_side_effect(_case(), None)
    service = CaseAssetService(db)
    try:
        service.get_asset_file(SYNTHETIC_CASE_UUID, MISSING_ASSET_UUID)
        raised = False
    except CaseAssetNotFoundError:
        raised = True
    assert raised is True


def test_stored_path_metadata_is_not_opened(tmp_path, monkeypatch):
    monkeypatch.setattr("app.services.case_asset_service.CASE_ASSET_DIR", tmp_path)
    secret = tmp_path.parent / "outside-secret.bin"
    secret.write_bytes(b"should-not-be-read")
    case_dir = tmp_path / SYNTHETIC_CASE_UUID
    case_dir.mkdir()
    stored_name = f"{SYNTHETIC_ASSET_UUID}_note.txt"
    (case_dir / stored_name).write_bytes(b"owned-bytes")
    db = MagicMock()
    db.query.side_effect = _query_side_effect(
        _case(),
        _row(
            stored_filename=stored_name,
            stored_path=str(secret),
        ),
    )
    payload = CaseAssetService(db).get_asset_file(
        SYNTHETIC_CASE_UUID, SYNTHETIC_ASSET_UUID
    )
    assert payload.content == b"owned-bytes"


def test_stored_filename_traversal_cannot_leave_case_dir(tmp_path, monkeypatch):
    monkeypatch.setattr("app.services.case_asset_service.CASE_ASSET_DIR", tmp_path)
    secret = tmp_path / "secret-outside-case.bin"
    secret.write_bytes(b"secret")
    case_dir = tmp_path / SYNTHETIC_CASE_UUID
    case_dir.mkdir()
    db = MagicMock()
    db.query.side_effect = _query_side_effect(
        _case(),
        _row(stored_filename="../secret-outside-case.bin"),
    )
    service = CaseAssetService(db)
    try:
        service.get_asset_file(SYNTHETIC_CASE_UUID, SYNTHETIC_ASSET_UUID)
        raised = False
    except CaseAssetNotFoundError:
        raised = True
    assert raised is True


def test_missing_backing_file_fails_safely(tmp_path, monkeypatch):
    monkeypatch.setattr("app.services.case_asset_service.CASE_ASSET_DIR", tmp_path)
    (tmp_path / SYNTHETIC_CASE_UUID).mkdir()
    db = MagicMock()
    db.query.side_effect = _query_side_effect(_case(), _row())
    service = CaseAssetService(db)
    try:
        service.get_asset_file(SYNTHETIC_CASE_UUID, SYNTHETIC_ASSET_UUID)
        raised = False
    except CaseAssetNotFoundError:
        raised = True
    assert raised is True


def test_inactive_asset_is_not_served(tmp_path, monkeypatch):
    monkeypatch.setattr("app.services.case_asset_service.CASE_ASSET_DIR", tmp_path)
    case_dir = tmp_path / SYNTHETIC_CASE_UUID
    case_dir.mkdir()
    stored_name = f"{SYNTHETIC_ASSET_UUID}_note.txt"
    (case_dir / stored_name).write_bytes(b"retired")
    db = MagicMock()
    db.query.side_effect = _query_side_effect(
        _case(),
        _row(stored_filename=stored_name, status="archived"),
    )
    service = CaseAssetService(db)
    try:
        service.get_asset_file(SYNTHETIC_CASE_UUID, SYNTHETIC_ASSET_UUID)
        raised = False
    except CaseAssetNotFoundError:
        raised = True
    assert raised is True


def test_content_route_returns_body_and_disposition():
    payload = CaseAssetFilePayload(
        content=b"hello-file",
        filename="note.txt",
        media_type="text/plain",
        inline=True,
    )
    with patch.object(CaseAssetService, "get_asset_file", return_value=payload):
        response = _client().get(
            f"/cases/{SYNTHETIC_CASE_UUID}/assets/{SYNTHETIC_ASSET_UUID}/content"
        )
    assert response.status_code == 200
    assert response.content == b"hello-file"
    assert response.headers["content-type"].startswith("text/plain")
    assert 'filename="note.txt"' in response.headers["content-disposition"]
    assert "inline" in response.headers["content-disposition"]
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert "case_assets" not in response.text
    assert str(Path("data") / "case_assets") not in response.text


def test_content_route_ignores_supplied_filesystem_path():
    payload = CaseAssetFilePayload(
        content=b"owned",
        filename="note.txt",
        media_type="text/plain",
        inline=True,
    )
    with patch.object(
        CaseAssetService, "get_asset_file", return_value=payload
    ) as mock_get:
        response = _client().get(
            f"/cases/{SYNTHETIC_CASE_UUID}/assets/{SYNTHETIC_ASSET_UUID}/content",
            params={
                "path": "/etc/passwd",
                "stored_path": "/tmp/evil.bin",
                "stored_filename": "../evil.bin",
            },
        )
    assert response.status_code == 200
    assert response.content == b"owned"
    mock_get.assert_called_once_with(SYNTHETIC_CASE_UUID, SYNTHETIC_ASSET_UUID)


def test_content_route_rejects_cross_case_asset():
    with patch.object(
        CaseAssetService,
        "get_asset_file",
        side_effect=CaseAssetNotFoundError(OTHER_ASSET_UUID),
    ):
        response = _client().get(
            f"/cases/{SYNTHETIC_CASE_UUID}/assets/{OTHER_ASSET_UUID}/content"
        )
    assert response.status_code == 404
    assert response.json()["detail"] == "Case asset not found"
    assert "path" not in response.text.lower() or "not found" in response.text.lower()


def test_content_route_missing_asset_is_not_found():
    with patch.object(
        CaseAssetService,
        "get_asset_file",
        side_effect=CaseAssetNotFoundError(MISSING_ASSET_UUID),
    ):
        response = _client().get(
            f"/cases/{SYNTHETIC_CASE_UUID}/assets/{MISSING_ASSET_UUID}/content"
        )
    assert response.status_code == 404
    assert response.json()["detail"] == "Case asset not found"


def test_content_route_traversal_asset_id_is_not_found():
    with patch.object(
        CaseAssetService,
        "get_asset_file",
        side_effect=CaseAssetNotFoundError("..\\..\\etc\\passwd"),
    ) as mock_get:
        encoded_slashes = _client().get(
            f"/cases/{SYNTHETIC_CASE_UUID}/assets/%2e%2e%2f%2e%2e%2fetc%2fpasswd/content"
        )
        single_segment = _client().get(
            f"/cases/{SYNTHETIC_CASE_UUID}/assets/..%5C..%5Cetc%5Cpasswd/content"
        )
    assert encoded_slashes.status_code == 404
    assert single_segment.status_code == 404
    assert single_segment.json()["detail"] == "Case asset not found"
    mock_get.assert_called_once_with(SYNTHETIC_CASE_UUID, "..\\..\\etc\\passwd")


def test_content_route_missing_case():
    with patch.object(
        CaseAssetService,
        "get_asset_file",
        side_effect=CaseNotFoundError(SYNTHETIC_CASE_UUID),
    ):
        response = _client().get(
            f"/cases/{SYNTHETIC_CASE_UUID}/assets/{SYNTHETIC_ASSET_UUID}/content"
        )
    assert response.status_code == 404
    assert response.json()["detail"] == "Case not found"


def test_unrelated_case_asset_listing_remains_available():
    expected = {
        "case_uuid": OTHER_CASE_UUID,
        "count": 1,
        "assets": [
            {
                "asset_uuid": OTHER_ASSET_UUID,
                "case_uuid": OTHER_CASE_UUID,
                "asset_category": "uploaded_document",
                "original_filename": "other.txt",
                "status": "active",
                "version_number": 1,
                "source": "api",
            }
        ],
    }
    with patch.object(
        CaseAssetService,
        "get_asset_file",
        side_effect=CaseAssetNotFoundError(OTHER_ASSET_UUID),
    ):
        denied = _client().get(
            f"/cases/{SYNTHETIC_CASE_UUID}/assets/{OTHER_ASSET_UUID}/content"
        )
    with patch.object(
        CaseAssetService,
        "list_assets",
        return_value=SimpleNamespace(model_dump=lambda mode="json": expected),
    ):
        listed = _client().get(f"/cases/{OTHER_CASE_UUID}/assets")
    assert denied.status_code == 404
    assert listed.status_code == 200
    assert listed.json()["assets"][0]["asset_uuid"] == OTHER_ASSET_UUID


def test_content_route_is_registered():
    paths = _client().app.openapi()["paths"]
    assert f"/cases/{{case_uuid}}/assets/{{asset_uuid}}/content" in paths
