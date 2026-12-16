"""Generated PDF files must follow the transaction that owns their metadata.

Uses temporary directories, SQLAlchemy SQLite session lifecycle events, and
mocked inserts; never connects to PostgreSQL or the user's case storage.
"""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

import app.services.case_asset_service as asset_module
from app.services.case_asset_service import CaseAssetService

CASE_UUID = "00000000-0000-4000-8000-000000000777"
PDF_BYTES = b"%PDF-1.4 synthetic transaction test"


def _service(db):
    service = CaseAssetService(db)
    case = SimpleNamespace(id=7, user_name="Synthetic Steward", updated_at=None)
    return service, case


def _store(service, *, commit):
    return service.store_system_generated_file(
        CASE_UUID,
        category="generated_report",
        filename="synthetic.pdf",
        content=PDF_BYTES,
        commit=commit,
    )


def _files(root: Path):
    return list(root.rglob("*.pdf"))


def test_generated_file_removed_when_caller_owned_flush_fails(tmp_path, monkeypatch):
    monkeypatch.setattr(asset_module, "CASE_ASSET_DIR", tmp_path)
    db = MagicMock()
    db.flush.side_effect = RuntimeError("synthetic flush failure")
    service, case = _service(db)
    with patch.object(service, "_require_case", return_value=case):
        with pytest.raises(RuntimeError, match="synthetic flush failure"):
            _store(service, commit=False)
    assert _files(tmp_path) == []
    db.flush.assert_called_once()
    db.rollback.assert_not_called()  # caller owns the outer transaction


def test_generated_file_removed_when_owned_commit_fails(tmp_path, monkeypatch):
    monkeypatch.setattr(asset_module, "CASE_ASSET_DIR", tmp_path)
    db = MagicMock()
    db.commit.side_effect = RuntimeError("synthetic commit failure")
    service, case = _service(db)
    with patch.object(service, "_require_case", return_value=case):
        with pytest.raises(RuntimeError, match="synthetic commit failure"):
            _store(service, commit=True)
    assert _files(tmp_path) == []
    db.rollback.assert_called_once()


def test_committed_file_is_not_removed_when_refresh_fails(tmp_path, monkeypatch):
    monkeypatch.setattr(asset_module, "CASE_ASSET_DIR", tmp_path)
    db = MagicMock()
    db.refresh.side_effect = RuntimeError("refresh failed after commit")
    service, case = _service(db)
    with patch.object(service, "_require_case", return_value=case):
        with pytest.raises(RuntimeError, match="refresh failed after commit"):
            _store(service, commit=True)
    assert len(_files(tmp_path)) == 1
    assert _files(tmp_path)[0].read_bytes() == PDF_BYTES
    db.rollback.assert_not_called()


def _real_session_service(monkeypatch, tmp_path):
    monkeypatch.setattr(asset_module, "CASE_ASSET_DIR", tmp_path)
    db = Session(create_engine("sqlite+pysqlite:///:memory:"))
    # The test uses the real SQLAlchemy transaction lifecycle, but does not
    # need application tables: isolate metadata flushing from lifecycle tests.
    monkeypatch.setattr(db, "flush", lambda *args, **kwargs: None)
    monkeypatch.setattr(db, "add", lambda _row: None)
    service, case = _service(db)
    monkeypatch.setattr(service, "_require_case", lambda _uuid: case)
    return db, service


def test_generated_file_removed_when_caller_rolls_back_later(tmp_path, monkeypatch):
    db, service = _real_session_service(monkeypatch, tmp_path)
    try:
        db.execute(text("SELECT 1"))
        _store(service, commit=False)
        assert len(_files(tmp_path)) == 1
        db.rollback()
        assert _files(tmp_path) == []
    finally:
        db.close()


def test_generated_file_removed_when_caller_closes_uncommitted_session(tmp_path, monkeypatch):
    db, service = _real_session_service(monkeypatch, tmp_path)
    db.execute(text("SELECT 1"))
    _store(service, commit=False)
    assert len(_files(tmp_path)) == 1
    db.close()
    assert _files(tmp_path) == []


def test_generated_file_survives_outer_commit(tmp_path, monkeypatch):
    db, service = _real_session_service(monkeypatch, tmp_path)
    try:
        db.execute(text("SELECT 1"))
        _store(service, commit=False)
        assert len(_files(tmp_path)) == 1
        db.commit()
        assert len(_files(tmp_path)) == 1
        db.close()
        assert len(_files(tmp_path)) == 1
    finally:
        db.close()


def test_released_savepoint_does_not_keep_file_after_outer_rollback(tmp_path, monkeypatch):
    db, service = _real_session_service(monkeypatch, tmp_path)
    try:
        db.execute(text("SELECT 1"))
        nested = db.begin_nested()
        _store(service, commit=False)
        assert len(_files(tmp_path)) == 1
        nested.commit()
        assert len(_files(tmp_path)) == 1
        db.rollback()
        assert _files(tmp_path) == []
    finally:
        db.close()


def test_savepoint_rollback_removes_only_files_written_inside_it(tmp_path, monkeypatch):
    db, service = _real_session_service(monkeypatch, tmp_path)
    try:
        db.execute(text("SELECT 1"))
        _store(service, commit=False)
        outer_path = _files(tmp_path)[0]
        nested = db.begin_nested()
        _store(service, commit=False)
        assert len(_files(tmp_path)) == 2
        nested.rollback()
        assert _files(tmp_path) == [outer_path]
        db.commit()
        assert _files(tmp_path) == [outer_path]
    finally:
        db.close()
