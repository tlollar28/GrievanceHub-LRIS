"""Case asset metadata and API response contracts.

Evidence uploads and system-generated files share the same case-owned asset
model. The legacy category constants describe direct-upload eligibility,
not whether a category can be generated internally.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

CaseAssetCategory = Literal[
    "uploaded_document",
    "generated_report",
    "generated_grievance",
    "future_export",
    "future_attachment",
]

CaseAssetStatus = Literal["active", "superseded", "archived"]

CaseAssetSource = Literal[
    "manual_ui",
    "api",
    "system",
    "update_analysis",
    "generate_grievance",
    "export",
]

EXECUTABLE_ASSET_CATEGORIES: frozenset[str] = frozenset({"uploaded_document"})

PLACEHOLDER_ASSET_CATEGORIES: frozenset[str] = frozenset(
    {
        "generated_report",
        "generated_grievance",
        "future_export",
        "future_attachment",
    }
)


class CaseAssetMetadata(BaseModel):
    """Internal asset metadata used by persistence and trusted services."""

    asset_uuid: str
    case_uuid: str
    asset_category: CaseAssetCategory
    original_filename: str | None = None
    stored_filename: str | None = None
    stored_path: str | None = Field(
        default=None,
        description="Local storage path, relative to the project root when possible.",
    )
    mime_type: str | None = None
    file_size: int | None = Field(default=None, ge=0)
    sha256: str | None = None
    uploaded_by: str | None = Field(
        default=None,
        description="Steward/user label when known.",
    )
    source: CaseAssetSource | str = "api"
    version_number: int = Field(default=1, ge=1)
    parent_asset_uuid: str | None = Field(
        default=None,
        description="Prior asset UUID when this row is a newer version.",
    )
    report_version_id: int | None = None
    report_version_number: int | None = None
    draft_record_uuid: str | None = None
    status: CaseAssetStatus = "active"
    asset_metadata: dict | None = Field(
        default=None,
        description="Category-specific metadata, including extraction details and artifact references.",
    )
    created_at: datetime | None = None
    updated_at: datetime | None = None


class CaseAssetResponseMetadata(BaseModel):
    """Allowlisted attachment fields safe for steward-facing API responses.

    Internal file locations and text extracts stay in service/database models.
    Content is obtained through the case-owned asset content endpoint.
    """

    asset_uuid: str
    case_uuid: str
    asset_category: CaseAssetCategory
    original_filename: str | None = None
    mime_type: str | None = None
    file_size: int | None = Field(default=None, ge=0)
    uploaded_by: str | None = None
    source: CaseAssetSource | str = "api"
    version_number: int = Field(default=1, ge=1)
    parent_asset_uuid: str | None = None
    report_version_id: int | None = None
    report_version_number: int | None = None
    draft_record_uuid: str | None = None
    status: CaseAssetStatus = "active"
    created_at: datetime | None = None
    updated_at: datetime | None = None


class CaseAssetListApiResponse(BaseModel):
    case_uuid: str
    count: int
    assets: list[CaseAssetResponseMetadata] = Field(default_factory=list)


class CaseAssetUploadApiResponse(BaseModel):
    case_uuid: str
    asset: CaseAssetResponseMetadata
    message: str = "Case asset uploaded successfully."


def case_asset_response_payload(asset: dict) -> dict:
    """Project internal case-asset dictionaries to the browser allowlist."""
    return {
        field: asset[field]
        for field in CaseAssetResponseMetadata.model_fields
        if field in asset
    }


class CaseAssetListResponse(BaseModel):
    """List of assets attached to one case."""

    case_uuid: str
    count: int
    assets: list[CaseAssetMetadata] = Field(default_factory=list)


class CaseAssetUploadResponse(BaseModel):
    """Result of uploading an uploaded_document asset."""

    case_uuid: str
    asset: CaseAssetMetadata
    message: str = "Case asset uploaded successfully."


class CaseAssetCategoryInfo(BaseModel):
    """Describes an asset category and its direct-upload availability."""

    category: CaseAssetCategory
    executable_in_w3: bool
    description: str
