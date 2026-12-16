"""Application imports must not create runtime report directories."""

import subprocess
import sys

from fastapi.testclient import TestClient


def test_import_main_does_not_create_report_directory():
    """Importing route definitions cannot write report directories."""
    code = """
from pathlib import Path
from app.config import REPORT_DIR

original_mkdir = Path.mkdir

def reject_report_creation(self, *args, **kwargs):
    if self == REPORT_DIR:
        raise AssertionError("Report directory created during import")
    return original_mkdir(self, *args, **kwargs)

Path.mkdir = reject_report_creation

from app.main import app
assert app.title == "GrievanceHub"
"""

    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )

    assert result.returncode == 0, (
        f"Application import failed or wrote to the reports directory:\n"
        f"{result.stderr}"
    )


def test_lifespan_creates_report_directory(tmp_path, monkeypatch):
    """Runtime directory creation belongs to application startup."""
    from app import main

    reports = tmp_path / "reports"

    monkeypatch.setattr(main, "REPORT_DIR", reports)
    monkeypatch.setattr(main, "initialize_ai_gateway", lambda: None)

    assert not reports.exists()

    with TestClient(main.app) as client:
        assert reports.is_dir()
        response = client.get("/health")
        assert response.status_code == 200
        assert response.json()["status"] == "healthy"
