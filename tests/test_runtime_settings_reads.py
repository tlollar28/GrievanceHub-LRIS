"""Protect runtime configuration against import-time snapshots."""

import subprocess
import sys

from app.settings import PROJECT_ROOT


def test_importing_config_does_not_load_settings():
    code = """
import app.settings as settings

def reject():
    raise AssertionError("Settings were evaluated during config import")

settings.get_settings = reject

import app.config
"""

    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        cwd=PROJECT_ROOT,
        timeout=30,
        check=False,
    )

    assert result.returncode == 0, result.stderr


def test_config_has_no_copied_settings_values():
    from app import config

    obsolete_names = (
        "DATABASE_URL",
        "CASE_ASSET_MAX_UPLOAD_BYTES",
        "GLOBAL_ASSISTANT_MAX_UPLOAD_BYTES",
        "GLOBAL_ASSISTANT_MAX_TEXT_BYTES",
        "GLOBAL_ASSISTANT_MAX_ATTACHMENTS",
        "GLOBAL_ASSISTANT_IMAGE_MAX_BYTES",
    )

    for name in obsolete_names:
        assert name not in vars(config)


def test_image_size_default_is_resolved_at_call_time():
    import ast

    path = PROJECT_ROOT / "app/services/media_validation.py"
    tree = ast.parse(
        path.read_text(encoding="utf-8-sig"),
        filename=str(path),
    )

    matching = []

    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue

        positional = node.args.posonlyargs + node.args.args
        defaults = []

        if node.args.defaults:
            defaults.extend(zip(
                positional[-len(node.args.defaults):],
                node.args.defaults,
            ))

        defaults.extend(
            (arg, default)
            for arg, default in zip(
                node.args.kwonlyargs,
                node.args.kw_defaults,
            )
            if default is not None
        )

        for arg, default in defaults:
            if arg.arg != "max_bytes":
                continue

            if not (
                isinstance(default, ast.Constant)
                and default.value is None
            ):
                continue

            # Confirm the function actually retrieves the current
            # image-size setting, rather than merely accepting None.
            runtime_setting_read = any(
                isinstance(child, ast.Attribute)
                and child.attr == "global_assistant_image_max_bytes"
                and isinstance(child.value, ast.Call)
                and isinstance(child.value.func, ast.Name)
                and child.value.func.id == "get_settings"
                for child in ast.walk(node)
            )

            if runtime_setting_read:
                matching.append(node.name)

    assert len(matching) == 1, (
        "Expected exactly one function with a dynamic image-size "
        f"default, found: {matching}"
    )
