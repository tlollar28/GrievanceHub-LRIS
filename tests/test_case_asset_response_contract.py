"""Steward-facing asset API responses must not expose local storage details."""

from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from app.main import app
from app.database.session import get_db
from app.schemas.case_asset_schema import (
    CaseAssetListResponse,
    CaseAssetMetadata,
    CaseAssetUploadResponse,
    CaseAssetResponseMetadata,
    case_asset_response_payload,
)
from app.services.case_asset_service import CaseAssetService

CASE_UUID = "00000000-0000-4000-8000-000000000501"
ASSET_UUID = "00000000-0000-4000-8000-000000000502"


def _internal():
    return CaseAssetMetadata(
        asset_uuid=ASSET_UUID,
        case_uuid=CASE_UUID,
        asset_category="uploaded_document",
        original_filename="evidence.pdf",
        stored_filename="private-on-disk.pdf",
        stored_path="C:/private/user/files/evidence.pdf",
        mime_type="application/pdf",
        file_size=42,
        sha256="internal-file-hash",
        uploaded_by="steward",
        asset_metadata={"extracted_text": "sensitive full file body", "internal_key": "secret"},
    )


def _assert_public(asset):
    assert asset["asset_uuid"] == ASSET_UUID
    assert asset["original_filename"] == "evidence.pdf"
    for field in ("stored_filename", "stored_path", "asset_metadata", "extracted_text", "sha256"):
        assert field not in asset


def test_public_projection_allowlists_fields():
    raw = _internal().model_dump(mode="json")
    raw["extracted_text"] = "sensitive full file body"
    _assert_public(case_asset_response_payload(raw))
    _assert_public(CaseAssetResponseMetadata.model_validate(raw).model_dump(mode="json"))


def test_asset_routes_filter_internal_storage_metadata():
    asset = _internal()
    app.dependency_overrides[get_db] = lambda: MagicMock()
    client = TestClient(app)
    try:
        with patch.object(
            CaseAssetService, "list_assets", return_value=CaseAssetListResponse(
                case_uuid=CASE_UUID, count=1, assets=[asset]
            )
        ), patch.object(CaseAssetService, "get_asset", return_value=asset), patch.object(
            CaseAssetService, "create_asset", return_value=CaseAssetUploadResponse(
                case_uuid=CASE_UUID, asset=asset
            )
        ):
            listed = client.get(f"/cases/{CASE_UUID}/assets")
            assert listed.status_code == 200, listed.text
            _assert_public(listed.json()["assets"][0])

            detail = client.get(f"/cases/{CASE_UUID}/assets/{ASSET_UUID}")
            assert detail.status_code == 200, detail.text
            _assert_public(detail.json())

            uploaded = client.post(
                f"/cases/{CASE_UUID}/assets",
                files={"file": ("evidence.pdf", b"PDF data", "application/pdf")},
            )
            assert uploaded.status_code == 200, uploaded.text
            _assert_public(uploaded.json()["asset"])
    finally:
        client.close()
        app.dependency_overrides.pop(get_db, None)
