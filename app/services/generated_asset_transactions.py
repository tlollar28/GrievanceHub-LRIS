"""Transaction-bound compensation for generated files and journal markers.

Importing this module registers Session hooks once. Savepoint release retains
pending files until the outer commit; rollback and close remove only owned files.
The journal format and recovery scanner remain in case_asset_generation_journal.
"""
from pathlib import Path
import logging
from sqlalchemy import event
from sqlalchemy.orm import Session

_PENDING_GENERATED_FILES = "grievancehub_pending_generated_asset_files"
_logger = logging.getLogger(__name__)


def _remove_generated_file(path: Path) -> None:
    """Best-effort compensation for filesystem writes not covered by SQL transactions."""
    try:
        path.unlink(missing_ok=True)
    except OSError:
        _logger.exception("generated_asset_file_cleanup_failed")


def _remove_intent_marker(marker_path: Path) -> None:
    try:
        marker_path.unlink(missing_ok=True)
    except OSError:
        _logger.exception("generated_asset_generation_intent_cleanup_failed")


def _discard_generated_pair(path: Path, marker_path: Path) -> None:
    _remove_generated_file(path)
    # If unlinking the PDF failed, preserve the origin record for recovery.
    if not path.exists():
        _remove_intent_marker(marker_path)


def _discard_pending_generated_files(session: Session) -> None:
    for path, _nested_transaction, marker_path in session.info.pop(
        _PENDING_GENERATED_FILES, []
    ):
        _discard_generated_pair(path, marker_path)


@event.listens_for(Session, "after_commit")
def _retain_committed_generated_files(session: Session) -> None:
    # A released SAVEPOINT is not a durable commit. Only the outer commit
    # makes the file/asset pairing permanent.
    if not session.in_nested_transaction():
        for _path, _nested_transaction, marker_path in session.info.pop(
            _PENDING_GENERATED_FILES, []
        ):
            _remove_intent_marker(marker_path)


@event.listens_for(Session, "after_transaction_end")
def _cleanup_generated_files_after_transaction_end(
    session: Session, transaction
) -> None:
    # Successful outer commits have already cleared the registry. Rollback
    # and Session.close() must both compensate the uncommitted file writes.
    if transaction.parent is None:
        _discard_pending_generated_files(session)


@event.listens_for(Session, "after_soft_rollback")
def _cleanup_generated_files_after_savepoint_rollback(
    session: Session, transaction
) -> None:
    if not transaction.nested:
        return
    pending = session.info.get(_PENDING_GENERATED_FILES, [])
    surviving = []
    for path, nested_transaction, marker_path in pending:
        cursor = nested_transaction
        while cursor is not None and cursor is not transaction:
            cursor = cursor.parent
        if cursor is transaction:
            _discard_generated_pair(path, marker_path)
        else:
            surviving.append((path, nested_transaction, marker_path))
    if surviving:
        session.info[_PENDING_GENERATED_FILES] = surviving
    else:
        session.info.pop(_PENDING_GENERATED_FILES, None)


def track_generated_file(session: Session, path: Path, marker_path: Path) -> None:
    session.info.setdefault(_PENDING_GENERATED_FILES, []).append(
        (path, session.get_nested_transaction(), marker_path)
    )
