"""PDF-rendering dependencies must not break non-PDF workflows."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path


def test_case_workspace_import_is_independent_of_weasyprint_native_libraries():
    # A fresh process catches import-time native-library loading that normal
    # tests can miss when WeasyPrint is already in sys.modules.
    script = r'''
import builtins

original_import = builtins.__import__
weasyprint_imports = []

def simulate_missing_native_libraries(name, *args, **kwargs):
    if name == "weasyprint" or name.startswith("weasyprint."):
        weasyprint_imports.append(name)
        raise OSError("simulated missing WeasyPrint native libraries")
    return original_import(name, *args, **kwargs)

builtins.__import__ = simulate_missing_native_libraries

from app.services.case_saved_artifact_service import CaseSavedArtifactService
from app.services.report_export.pdf_generator import (
    PdfGenerationError,
    ReportPdfGenerator,
)

assert CaseSavedArtifactService is not None
assert weasyprint_imports == [], "Workspace import triggered PDF native dependency"

try:
    ReportPdfGenerator.html_to_pdf_bytes("<p>Example</p>")
except PdfGenerationError as exc:
    assert "simulated missing WeasyPrint native libraries" in str(exc)
else:
    raise AssertionError("PDF rendering must report an unavailable dependency")

assert weasyprint_imports == ["weasyprint"]
'''
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=Path(__file__).resolve().parents[1],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
