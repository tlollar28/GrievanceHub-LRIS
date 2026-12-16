"""Canonical dispute-frame contract for Analysis retrieval and synthesis.

Two historical shapes existed:

- Issue analyzer: summary, management_actions, employee_actions,
  union_concerns, information_sought
- Downstream ranker/report fallback: actor, action, object, direction,
  installation, employee_status

Both are preserved. No stage may drop the other stage's material fields.
"""

from __future__ import annotations

import copy
from typing import Any, Mapping

CANONICAL_DISPUTE_FRAME_KEYS = (
    "summary",
    "management_actions",
    "employee_actions",
    "union_concerns",
    "information_sought",
    "actor",
    "action",
    "object",
    "direction",
    "installation",
    "employee_status",
)

_LIST_KEYS = (
    "management_actions",
    "employee_actions",
    "union_concerns",
    "information_sought",
)

_STRING_KEYS = (
    "summary",
    "actor",
    "action",
    "object",
    "direction",
    "installation",
    "employee_status",
)


def empty_dispute_frame() -> dict[str, Any]:
    return {
        "summary": "",
        "management_actions": [],
        "employee_actions": [],
        "union_concerns": [],
        "information_sought": [],
        "actor": "",
        "action": "",
        "object": "",
        "direction": "",
        "installation": "",
        "employee_status": "",
    }


def _string_list(value: Any) -> list[str]:
    if isinstance(value, str):
        cleaned = value.strip()
        return [cleaned] if cleaned else []
    if not isinstance(value, list):
        return []
    items: list[str] = []
    seen: set[str] = set()
    for item in value:
        cleaned = str(item or "").strip()
        key = cleaned.lower()
        if cleaned and key not in seen:
            items.append(cleaned)
            seen.add(key)
    return items


def _clean_str(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, Mapping):
        return ""
    return str(value).strip()


def normalize_dispute_frame(value: Any) -> dict[str, Any]:
    """Merge either historical shape into the canonical contract."""
    frame = empty_dispute_frame()
    if isinstance(value, str):
        text = value.strip()
        if text and not text.startswith("{"):
            frame["summary"] = text
            frame["action"] = text
        return frame
    if not isinstance(value, Mapping):
        return frame

    for key in _STRING_KEYS:
        frame[key] = _clean_str(value.get(key))
    for key in _LIST_KEYS:
        frame[key] = _string_list(value.get(key, []))

    if not frame["action"]:
        if frame["management_actions"]:
            frame["action"] = frame["management_actions"][0]
            if not frame["actor"]:
                frame["actor"] = "management"
        elif frame["summary"]:
            frame["action"] = frame["summary"]
    if not frame["summary"]:
        frame["summary"] = frame["action"]
    if not frame["actor"] and frame["management_actions"]:
        frame["actor"] = "management"
    return frame


def merge_dispute_frames(*values: Any) -> dict[str, Any]:
    merged = empty_dispute_frame()
    for value in values:
        incoming = normalize_dispute_frame(value)
        for key in _STRING_KEYS:
            if incoming[key] and not merged[key]:
                merged[key] = incoming[key]
        for key in _LIST_KEYS:
            seen = {item.lower() for item in merged[key]}
            for item in incoming[key]:
                if item.lower() not in seen:
                    merged[key].append(item)
                    seen.add(item.lower())
    if not merged["summary"]:
        merged["summary"] = merged["action"]
    return merged


def dispute_frame_to_sentence(frame: Any) -> str:
    """Steward-facing prose. Never returns Python dict syntax."""
    parsed = normalize_dispute_frame(frame)
    summary = (parsed.get("summary") or "").strip()
    actor = (parsed.get("actor") or "").strip().lower()
    action = (parsed.get("action") or "").strip()
    summary_is_action_copy = (
        bool(summary)
        and bool(action)
        and summary.rstrip(".").lower() == action.rstrip(".").lower()
    )
    # Prefer actor + action when summary is only a copy of the action verb phrase.
    if (
        summary
        and not summary_is_action_copy
        and not summary.startswith("{")
        and "'actor'" not in summary
    ):
        text = summary.rstrip(".")
        return f"{text}."

    if action:
        action_clean = action.rstrip(".")
        action_lower = action_clean.lower()
        if actor == "management":
            if action_lower.startswith("management"):
                return f"{action_clean}."
            if action_clean and action_clean[0].isupper():
                return (
                    "The dispute involves "
                    f"{action_clean[0].lower()}{action_clean[1:]}."
                )
            action_text = (
                action_clean[0].lower() + action_clean[1:]
                if action_clean
                else action_clean
            )
            return f"Management {action_text}."
        if actor and not action_lower.startswith(actor):
            return f"{actor.capitalize()} {action_clean}."
        return f"{action_clean}."

    management = parsed.get("management_actions") or []
    if management:
        return "; ".join(management).rstrip(".") + "."
    employee = parsed.get("employee_actions") or []
    if employee:
        return "; ".join(employee).rstrip(".") + "."
    concerns = parsed.get("union_concerns") or []
    if concerns:
        return "; ".join(concerns).rstrip(".") + "."
    return ""


def contains_python_dict_syntax(text: str) -> bool:
    if not text:
        return False
    return "{'actor'" in text or '{"actor"' in text or "management_actions':" in text


def copy_frame(frame: Mapping[str, Any] | None) -> dict[str, Any]:
    return copy.deepcopy(normalize_dispute_frame(frame or {}))
