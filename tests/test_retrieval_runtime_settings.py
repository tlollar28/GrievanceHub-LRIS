"""Verify retrieval settings are resolved at runtime."""

import ast
import subprocess
import sys

from app.settings import PROJECT_ROOT


def test_import_does_not_evaluate_settings():
    code = """
import app.settings as settings

def reject():
    raise AssertionError("Settings evaluated during module import")

settings.get_settings = reject
import app.retrieval_config
"""

    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )

    assert result.returncode == 0, result.stderr


def test_dynamic_fields_follow_active_settings(monkeypatch):
    from app import retrieval_config
    from app import settings as settings_module

    original = settings_module.get_settings()

    revised_retrieval = original.retrieval.model_copy(
        update={"max_query_chars": 1177}
    )

    revised = original.model_copy(
        update={"retrieval": revised_retrieval}
    )

    monkeypatch.setattr(settings_module, "_SETTINGS", revised)

    assert retrieval_config.RETRIEVAL_MAX_QUERY_CHARS == 1177

    monkeypatch.setattr(settings_module, "_SETTINGS", original)

    assert (
        retrieval_config.RETRIEVAL_MAX_QUERY_CHARS
        == original.retrieval.max_query_chars
    )


def test_static_relevance_policy_is_unchanged():
    from app import retrieval_config

    assert retrieval_config.MIN_EMBEDDING_SIMILARITY == 0.62
    assert retrieval_config.MIN_COMBINED_RETRIEVAL_SCORE == 0.30
    assert retrieval_config.MAX_AUTHORITIES_TO_RANKER == 15
    assert retrieval_config.SOURCE_TYPE_WEIGHTS["CONTRACT"] == 18


def test_production_callers_use_runtime_configuration():
    from app import retrieval_config

    dynamic_fields = set(retrieval_config._RUNTIME_FIELDS)

    files = (
        "app/services/knowledge_retrieval_service.py",
        "app/services/research_service.py",
        "app/services/retrieval/base_agent.py",
        "app/services/retrieval/orchestrator.py",
    )

    for filename in files:
        path = PROJECT_ROOT / filename

        source = path.read_text(encoding="utf-8-sig")
        tree = ast.parse(source, filename=filename)

        assert "get_settings()" in source, filename

        for node in ast.walk(tree):
            if not (
                isinstance(node, ast.ImportFrom)
                and node.module == "app.retrieval_config"
            ):
                continue

            assert not (
                {alias.name for alias in node.names} & dynamic_fields
            ), filename
