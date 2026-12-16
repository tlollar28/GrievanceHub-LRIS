"""Source paths must be independent of the process working directory."""

from app.settings import PROJECT_ROOT
from app.api.routes.sources import SOURCE_UPLOAD_DIR
from app.services.source_sync_service import SOURCE_DIR, SourceSyncService


def test_source_data_paths_use_project_root(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    expected = PROJECT_ROOT / "data" / "sources"

    assert SOURCE_UPLOAD_DIR == expected
    assert SOURCE_DIR == expected
    assert SOURCE_UPLOAD_DIR.is_absolute()
    assert SOURCE_DIR.is_absolute()


def test_source_sync_folders_use_project_root(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    folders = {
        "CONTRACT": "contract",
        "ELM": "elm",
        "CIM": "cim",
        "LMOU": "lmou",
        "ARBITRATION": "arbitration",
        "STEP4": "step4",
        "MOU": "mou",
        "SUPERVISOR_MANUAL": "supervisor_manual",
    }

    for source_type, folder in folders.items():
        actual = SourceSyncService.get_local_folder_for_source(source_type)
        assert actual == PROJECT_ROOT / "uploads" / folder
        assert actual.is_absolute()

    assert SourceSyncService.get_local_folder_for_source("UNKNOWN") is None
