"""PostgreSQL replay races with independent worker transactions and case-scoped cleanup."""

from __future__ import annotations

import threading
from contextlib import contextmanager
from datetime import datetime
from uuid import uuid4

import pytest
from sqlalchemy import delete, event, text

from app.database.models import (
    CaseDomainEvent,
    CaseFormDraftRecord,
    CaseReportVersion,
    CaseSavedArtifact,
    GlobalAssistantAttachment,
    GlobalAssistantConversation,
    GlobalAssistantMessage,
    GrievanceCase,
)
from app.database.session import SessionLocal
from app.schemas.case_saved_artifact_schema import (
    SaveAndPrintGrievanceRequest,
    SaveAndPrintReportRequest,
)
from app.services.case_domain_event_service import CaseDomainEventService
from app.services.case_saved_artifact_service import CaseSavedArtifactNotFoundError, CaseSavedArtifactService
from app.services.case_service import CaseService
from app.services.case_step_progression_persistence_service import (
    CaseStepProgressionPersistenceService,
)

pytestmark = [pytest.mark.integration, pytest.mark.postgres]


def _delete_owned_cases(connection, case_uuids):
    connection.execute(delete(GrievanceCase).where(GrievanceCase.case_uuid.in_(case_uuids)))


@pytest.fixture
def new_case(migrated_postgres_engine):
    owned = []
    with migrated_postgres_engine.connect() as connection:
        assert connection.scalar(text("SELECT current_database()")) == migrated_postgres_engine.url.database

    def create(**options):
        case_uuid = str(uuid4())
        owned.append(case_uuid)
        return _new_case(case_uuid, **options)

    try:
        yield create
    finally:
        with migrated_postgres_engine.begin() as connection:
            connection.execute(text("SET LOCAL lock_timeout = '5s'"))
            _delete_owned_cases(connection, owned)


def test_case_cleanup_preserves_unrelated_assistant_history(new_case, migrated_postgres_engine):
    owned_uuid, owned_id, _ = new_case()
    _, unrelated_id, _ = new_case()
    conversation_uuid = str(uuid4())
    conversation = GlobalAssistantConversation(conversation_uuid=conversation_uuid, owner_id=str(uuid4()))
    message = GlobalAssistantMessage(message_uuid=str(uuid4()), role="user", content="Keep me")
    attachment = GlobalAssistantAttachment(
        attachment_uuid=str(uuid4()), original_filename="note.txt", stored_filename="note.txt",
        stored_path="synthetic/note.txt", mime_type="text/plain", file_size=0, sha256="0" * 64,
    )
    conversation.messages.append(message)
    conversation.attachments.append(attachment)
    try:
        with SessionLocal.begin() as db:
            db.add(conversation)
            db.flush()
            survivors = [(GrievanceCase, unrelated_id)] + [
                (type(row), row.id) for row in (conversation, message, attachment)
            ]
        with migrated_postgres_engine.begin() as connection:
            _delete_owned_cases(connection, [owned_uuid])
        with SessionLocal() as observer:
            assert observer.get(GrievanceCase, owned_id) is None
            for model, row_id in survivors:
                assert observer.get(model, row_id) is not None
    finally:
        with migrated_postgres_engine.begin() as connection:
            connection.execute(delete(GlobalAssistantConversation).where(
                GlobalAssistantConversation.conversation_uuid == conversation_uuid
            ))


@contextmanager
def _synchronized_insert(model, engine, *, key_attr: str, key_value: str):
    """Pause exactly two racing flushes at the moment they attempt to INSERT.

    Registered on the SQLAlchemy mapper (not a single session), so it fires
    for whichever of the two threads' sessions reaches the contested insert,
    regardless of ordering. Only instances matching ``key_value`` synchronize,
    so unrelated inserts (e.g. from other fixtures) are unaffected.
    """
    barrier = threading.Barrier(2, timeout=15)
    backends = set()
    conflicts = []

    def record_conflict(context):
        error = context.original_exception
        conflicts.append((error.sqlstate, error.diag.constraint_name))

    def _pause(mapper, connection, target) -> None:
        if getattr(target, key_attr, None) == key_value:
            backends.add(connection.scalar(text("select pg_backend_pid()")))
            barrier.wait()
            assert len(backends) == 2

    event.listen(model, "before_insert", _pause)
    event.listen(engine, "handle_error", record_conflict)
    try:
        yield conflicts
    finally:
        event.remove(engine, "handle_error", record_conflict)
        event.remove(model, "before_insert", _pause)



@contextmanager
def _synchronized_artifact_lock(case_id):
    """Make both callers contend for the same parent-case lock.

    Both have passed the initial idempotency lookup, but neither
    has acquired the serialization lock yet. The INSERT-barrier
    helper remains unchanged for domain-event concurrency tests.
    """
    from unittest.mock import patch

    barrier = threading.Barrier(2, timeout=15)
    backends = set()
    conflicts = []

    def record_conflict(context):
        error = context.original_exception
        conflicts.append((error.sqlstate, error.diag.constraint_name))

    original = CaseSavedArtifactService._lock_case_for_artifact_save

    def pause_before_lock(self, requested_case_id):
        if requested_case_id == case_id:
            backends.add(self.db.scalar(text("select pg_backend_pid()")))
            barrier.wait()
            assert len(backends) == 2
        return original(self, requested_case_id)

    with patch.object(
        CaseSavedArtifactService,
        "_lock_case_for_artifact_save",
        pause_before_lock,
    ):
        from app.database.session import get_engine

        engine = get_engine()
        event.listen(engine, "handle_error", record_conflict)
        try:
            yield conflicts
        finally:
            event.remove(engine, "handle_error", record_conflict)


def _run_concurrently(fn_a, fn_b):
    """Run two callables in separate threads; surface exceptions and hangs."""
    outcomes: dict[str, object] = {}
    errors: dict[str, BaseException] = {}

    def _wrap(name, fn):
        try:
            outcomes[name] = fn()
        except BaseException as exc:  # noqa: BLE001 - surfaced to the test below
            errors[name] = exc

    t_a = threading.Thread(target=_wrap, args=("a", fn_a))
    t_b = threading.Thread(target=_wrap, args=("b", fn_b))
    t_a.start()
    t_b.start()
    t_a.join(timeout=30)
    t_b.join(timeout=30)
    if t_a.is_alive() or t_b.is_alive():
        pytest.fail("Concurrent requests did not complete in time (possible deadlock).")
    if errors:
        raise AssertionError(f"Concurrent thread(s) raised: {errors}")
    return outcomes["a"], outcomes["b"]


def _assert_session_usable(db) -> None:
    """The session's transaction must not be left aborted by a losing race."""
    assert db.execute(text("SELECT 1")).scalar() == 1


def review_id(case_uuid):
    from app.services.case_memory_service import CaseMemoryService

    with SessionLocal() as reader:
        return CaseMemoryService(reader).current_analysis_preview(case_uuid)["preview_id"]


def _new_case(case_uuid, *, with_report_version: bool = False, with_progression: bool = False):
    db = SessionLocal()
    try:
        case = CaseService.create_case(
            db,
            case_uuid=case_uuid,
            question="Concurrency test case for idempotent replay.",
            user_name="Concurrency Test",
            local_number="999",
        )
        case_uuid = case.case_uuid
        case_id = case.id
        version_number = None
        if with_report_version:
            version = CaseReportVersion(
                case_id=case_id,
                version_number=1,
                report_data={
                    "report": {
                        "quick_assessment": {
                            "summary": "Synthetic concurrency-test report.",
                            "grievability": "Likely Grievable",
                        }
                    }
                },
                report_summary={"primary_issue": "Synthetic issue", "authority_count": 0},
            )
            db.add(version)
            db.commit()
            db.refresh(version)
            version_number = version.version_number
            CaseService.review_existing_report(db, case_uuid, version_number)
        if with_progression:
            CaseStepProgressionPersistenceService(db).ensure_case_progression(
                case_uuid, commit=True
            )
        return case_uuid, case_id, version_number
    finally:
        db.close()


def test_concurrent_analysis_save_creates_one_artifact(new_case):
    """Two concurrent Save requests, same idempotency_key -> one artifact."""
    case_uuid, _case_id, version_number = new_case(with_report_version=True)
    key = f"concurrency-report-{uuid4()}"

    session_a = SessionLocal()
    session_b = SessionLocal()
    try:
        request = SaveAndPrintReportRequest(
            report_version_number=version_number, preview_id=review_id(case_uuid),
            grievance_step="step_1_initial",
            idempotency_key=key,
            prepare_pdf=False,
        )
        with _synchronized_artifact_lock(_case_id) as conflicts:
            result_a, result_b = _run_concurrently(
                lambda: CaseSavedArtifactService(session_a).save_and_print_report(
                    case_uuid, request
                ),
                lambda: CaseSavedArtifactService(session_b).save_and_print_report(
                    case_uuid, request
                ),
            )

        statuses = sorted([result_a.status, result_b.status])
        assert statuses == ["idempotent_replay", "saved"], statuses
        assert result_a.artifact.artifact_uuid == result_b.artifact.artifact_uuid

        assert conflicts == [("23505", "ix_case_saved_artifacts_idempotency")]
        with SessionLocal() as observer:
            assert observer.scalar(text(
                "SELECT id FROM grievance_cases WHERE id=:id FOR UPDATE NOWAIT"
            ), {"id": _case_id}) == _case_id
        assert not session_a.in_transaction() and not session_b.in_transaction()
        _assert_session_usable(session_a)
        _assert_session_usable(session_b)

        verify = SessionLocal()
        try:
            artifact_count = verify.execute(
                text(
                    "SELECT count(*) FROM case_saved_artifacts "
                    "WHERE case_uuid = :c AND idempotency_key = :k"
                ),
                {"c": case_uuid, "k": key},
            ).scalar()
            assert artifact_count == 1

            event_count = verify.execute(
                text(
                    "SELECT count(*) FROM case_domain_events "
                    "WHERE case_uuid = :c AND source_uuid = :a "
                    "AND event_type IN ('analysis_saved', 'analysis_saved_and_printed')"
                ),
                {"c": case_uuid, "a": result_a.artifact.artifact_uuid},
            ).scalar()
            assert event_count == 1, "domain event must not be duplicated by the race"

            timeline_count = verify.execute(
                text(
                    "SELECT count(*) FROM case_timeline_events "
                    "WHERE case_uuid = :c AND export_ref = :a "
                    "AND event_type IN "
                    "('analysis_report_saved', 'analysis_report_saved_and_printed')"
                ),
                {"c": case_uuid, "a": result_a.artifact.artifact_uuid},
            ).scalar()
            assert timeline_count == 1, "steward timeline must not be duplicated by the race"
        finally:
            verify.close()
    finally:
        session_a.close()
        session_b.close()


def test_concurrent_grievance_save_creates_one_artifact(new_case):
    """Two concurrent grievance Save requests, same key -> one artifact."""
    case_uuid, _case_id, _v = new_case(with_progression=True)
    key = f"concurrency-grievance-{uuid4()}"

    session_a = SessionLocal()
    session_b = SessionLocal()
    try:
        request = SaveAndPrintGrievanceRequest(
            template_id="official_grievance_worksheet_step_1",
            template_version="1.0",
            grievance_step="step_1_initial",
            field_values={"grievant_name": "Concurrency Tester"},
            idempotency_key=key,
            prepare_pdf=False,
        )
        with _synchronized_artifact_lock(_case_id) as conflicts:
            result_a, result_b = _run_concurrently(
                lambda: CaseSavedArtifactService(session_a).save_and_print_grievance(
                    case_uuid, request
                ),
                lambda: CaseSavedArtifactService(session_b).save_and_print_grievance(
                    case_uuid, request
                ),
            )

        statuses = sorted([result_a.status, result_b.status])
        assert statuses == ["idempotent_replay", "saved"], statuses
        assert result_a.artifact.artifact_uuid == result_b.artifact.artifact_uuid

        assert conflicts == [("23505", "ix_case_form_draft_records_idempotency")]
        with SessionLocal() as observer:
            assert observer.scalar(text(
                "SELECT id FROM grievance_cases WHERE id=:id FOR UPDATE NOWAIT"
            ), {"id": _case_id}) == _case_id
        assert not session_a.in_transaction() and not session_b.in_transaction()
        _assert_session_usable(session_a)
        _assert_session_usable(session_b)

        verify = SessionLocal()
        try:
            draft_count = verify.execute(
                text(
                    "SELECT count(*) FROM case_form_draft_records "
                    "WHERE case_uuid = :c AND idempotency_key = :k"
                ),
                {"c": case_uuid, "k": key},
            ).scalar()
            assert draft_count == 1, "draft record must not be duplicated by the race"

            artifact_count = verify.execute(
                text(
                    "SELECT count(*) FROM case_saved_artifacts "
                    "WHERE case_uuid = :c AND idempotency_key = :k"
                ),
                {"c": case_uuid, "k": key},
            ).scalar()
            assert artifact_count == 1
        finally:
            verify.close()
    finally:
        session_a.close()
        session_b.close()


def test_concurrent_domain_event_publish_creates_one_event(new_case):
    """Two concurrent domain-event publications, same key -> one event row."""
    case_uuid, _case_id, _v = new_case()
    key = f"concurrency-event-{uuid4()}"

    session_a = SessionLocal()
    session_b = SessionLocal()
    try:
        with _synchronized_insert(
            CaseDomainEvent, session_a.get_bind(), key_attr="idempotency_key", key_value=key
        ) as conflicts:
            result_a, result_b = _run_concurrently(
                lambda: CaseDomainEventService(session_a).publish(
                    case_uuid,
                    event_type="evidence_uploaded",
                    idempotency_key=key,
                    apply_to_memory=False,
                ),
                lambda: CaseDomainEventService(session_b).publish(
                    case_uuid,
                    event_type="evidence_uploaded",
                    idempotency_key=key,
                    apply_to_memory=False,
                ),
            )

        # Both requests must resolve to the exact same durable event row.
        # (already_processed is not a reliable winner/loser signal here: with
        # apply_to_memory=False the winner also finishes processing
        # synchronously before commit, so both sides legitimately report
        # already_processed=True once the race is resolved.)
        assert result_a.event_id == result_b.event_id
        assert conflicts == [("23505", "ix_case_domain_events_case_idempotency")]

        _assert_session_usable(session_a)
        _assert_session_usable(session_b)

        verify = SessionLocal()
        try:
            event_count = verify.execute(
                text(
                    "SELECT count(*) FROM case_domain_events "
                    "WHERE case_uuid = :c AND idempotency_key = :k"
                ),
                {"c": case_uuid, "k": key},
            ).scalar()
            assert event_count == 1
        finally:
            verify.close()
    finally:
        session_a.close()
        session_b.close()


def test_different_idempotency_keys_create_separate_artifacts(new_case):
    """Sanity check: distinct keys on one case are never conflated."""
    case_uuid, _case_id, version_number = new_case(with_report_version=True)

    db = SessionLocal()
    try:
        service = CaseSavedArtifactService(db)
        first = service.save_and_print_report(
            case_uuid,
            SaveAndPrintReportRequest(
                report_version_number=version_number, preview_id=review_id(case_uuid),
                grievance_step="step_1_initial",
                idempotency_key=f"key-one-{uuid4()}",
                prepare_pdf=False,
            ),
        )
        second = service.save_and_print_report(
            case_uuid,
            SaveAndPrintReportRequest(
                report_version_number=version_number, preview_id=review_id(case_uuid),
                grievance_step="step_1_initial",
                idempotency_key=f"key-two-{uuid4()}",
                prepare_pdf=False,
            ),
        )
        assert first.artifact.artifact_uuid != second.artifact.artifact_uuid
        assert first.status == "saved"
        assert second.status == "saved"
    finally:
        db.close()


def test_same_idempotency_key_allowed_on_different_cases(new_case):
    """Same key on two different cases must not collide (scope is per-case)."""
    case_uuid_1, _c1, version_1 = new_case(with_report_version=True)
    case_uuid_2, _c2, version_2 = new_case(with_report_version=True)
    shared_key = f"shared-key-{uuid4()}"

    db = SessionLocal()
    try:
        service = CaseSavedArtifactService(db)
        first = service.save_and_print_report(
            case_uuid_1,
            SaveAndPrintReportRequest(
                report_version_number=version_1, preview_id=review_id(case_uuid_1),
                grievance_step="step_1_initial",
                idempotency_key=shared_key,
                prepare_pdf=False,
            ),
        )
        second = service.save_and_print_report(
            case_uuid_2,
            SaveAndPrintReportRequest(
                report_version_number=version_2, preview_id=review_id(case_uuid_2),
                grievance_step="step_1_initial",
                idempotency_key=shared_key,
                prepare_pdf=False,
            ),
        )
        assert first.status == "saved"
        assert second.status == "saved"
        assert first.artifact.artifact_uuid != second.artifact.artifact_uuid
        with SessionLocal() as observer:
            reader = CaseSavedArtifactService(observer)
            artifact_uuid = first.artifact.artifact_uuid
            assert reader.get_artifact(case_uuid_1, artifact_uuid).artifact_uuid == artifact_uuid
            with pytest.raises(CaseSavedArtifactNotFoundError):
                reader.get_artifact(case_uuid_2, artifact_uuid)
    finally:
        db.close()


def test_distinct_key_parallel_save_analysis_allocates_versions(new_case):
    case_uuid, case_id, source_version = new_case(with_report_version=True)

    session_a = SessionLocal()
    session_b = SessionLocal()

    try:
        def save(db, key):
            return CaseSavedArtifactService(db).save_and_print_report(
                case_uuid,
                SaveAndPrintReportRequest(
                    report_version_number=source_version, preview_id=review_id(case_uuid),
                    grievance_step="step_1_initial",
                    idempotency_key=key,
                    prepare_pdf=False,
                ),
            )

        with _synchronized_artifact_lock(case_id):
            result_a, result_b = _run_concurrently(
                lambda: save(session_a, f"db03-analysis-a-{uuid4()}"),
                lambda: save(session_b, f"db03-analysis-b-{uuid4()}"),
            )

        assert result_a.status == result_b.status == "saved"
        assert result_a.artifact.artifact_uuid != result_b.artifact.artifact_uuid
        assert sorted([
            result_a.artifact.version_number,
            result_b.artifact.version_number,
        ]) == [1, 2]

        verify = SessionLocal()
        try:
            rows = verify.execute(
                text(
                    "SELECT version_number, is_latest_official, artifact_uuid "
                    "FROM case_saved_artifacts "
                    "WHERE case_id = :case_id AND artifact_type = 'analysis_report' "
                    "ORDER BY version_number"
                ),
                {"case_id": case_id},
            ).all()
        finally:
            verify.close()

        assert [(r[0], r[1]) for r in rows] == [
            (1, False),
            (2, True),
        ]
        assert {r[2] for r in rows} == {
            result_a.artifact.artifact_uuid,
            result_b.artifact.artifact_uuid,
        }

    finally:
        session_a.close()
        session_b.close()


def test_distinct_key_parallel_save_grievance_allocates_versions(new_case):
    case_uuid, case_id, _ = new_case(with_progression=True)

    session_a = SessionLocal()
    session_b = SessionLocal()

    try:
        def save(db, key):
            return CaseSavedArtifactService(db).save_and_print_grievance(
                case_uuid,
                SaveAndPrintGrievanceRequest(
                    template_id="official_grievance_worksheet_step_1",
                    template_version="1.0",
                    grievance_step="step_1_initial",
                    field_values={"grievant_name": "DB-03 Concurrency Test"},
                    idempotency_key=key,
                    prepare_pdf=False,
                ),
            )

        with _synchronized_artifact_lock(case_id):
            result_a, result_b = _run_concurrently(
                lambda: save(session_a, f"db03-grievance-a-{uuid4()}"),
                lambda: save(session_b, f"db03-grievance-b-{uuid4()}"),
            )

        assert result_a.status == result_b.status == "saved"
        assert result_a.artifact.artifact_uuid != result_b.artifact.artifact_uuid
        assert sorted([
            result_a.artifact.version_number,
            result_b.artifact.version_number,
        ]) == [1, 2]

        verify = SessionLocal()
        try:
            rows = verify.execute(
                text(
                    "SELECT version_number, is_latest_official, artifact_uuid "
                    "FROM case_saved_artifacts "
                    "WHERE case_id = :case_id AND artifact_type = 'grievance_form' "
                    "ORDER BY version_number"
                ),
                {"case_id": case_id},
            ).all()

            draft_count = verify.execute(
                text(
                    "SELECT count(*) FROM case_form_draft_records "
                    "WHERE case_id = :case_id AND is_official IS TRUE"
                ),
                {"case_id": case_id},
            ).scalar()
        finally:
            verify.close()

        assert [(r[0], r[1]) for r in rows] == [
            (1, False),
            (2, True),
        ]
        assert {r[2] for r in rows} == {
            result_a.artifact.artifact_uuid,
            result_b.artifact.artifact_uuid,
        }
        assert draft_count == 2

    finally:
        session_a.close()
        session_b.close()
