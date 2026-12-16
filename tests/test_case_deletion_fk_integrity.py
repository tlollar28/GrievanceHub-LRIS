"""Real PostgreSQL fail-before tests for case-deletion FK behavior."""

from datetime import datetime
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.database.models import (
    CaseSavedArtifact,
    GlobalAssistantConversation,
    GrievanceCase,
    StewardCasePin,
)


pytestmark = [pytest.mark.integration, pytest.mark.postgres]


def _case(db):
    row = GrievanceCase(
        case_uuid=str(uuid4()),
        title="Synthetic FK integrity case",
        user_name="FK Test",
        local_number="300",
        initial_question="Synthetic deletion-integrity check.",
        known_facts={},
        status="open",
    )
    db.add(row)
    db.flush()
    return row


def _conversation(db, converted_case_uuid):
    now = datetime.utcnow()
    row = GlobalAssistantConversation(
        conversation_uuid=str(uuid4()),
        owner_id=f"fk-test-{uuid4()}",
        title="Preserved shared conversation",
        status="archived",
        converted_case_uuid=converted_case_uuid,
        created_at=now,
        updated_at=now,
    )
    db.add(row)
    db.flush()
    return row


def _pin(db, case_uuid):
    row = StewardCasePin(
        owner_id=f"fk-test-{uuid4()}",
        case_uuid=case_uuid,
        created_at=datetime.utcnow(),
    )
    db.add(row)
    db.flush()
    return row


def _artifact(db, case):
    now = datetime.utcnow()
    row = CaseSavedArtifact(
        artifact_uuid=str(uuid4()),
        case_id=case.id,
        case_uuid=case.case_uuid,
        artifact_type="analysis_report",
        title="Synthetic official analysis",
        version_number=1,
        version_label="v1",
        content_json={"synthetic": True},
        pdf_status="pending",
        printed=False,
        is_latest_official=True,
        saved_by="FK Test",
        saved_at=now,
        status="official",
        created_at=now,
    )
    db.add(row)
    db.flush()
    return row


def _constraint_name(error):
    return getattr(
        getattr(error.orig, "diag", None),
        "constraint_name",
        None,
    )


def test_pin_rejects_nonexistent_case(
    postgres_transaction_session,
):
    db = postgres_transaction_session
    missing_uuid = str(uuid4())

    with pytest.raises(IntegrityError) as caught:
        with db.begin_nested():
            _pin(db, missing_uuid)

    assert _constraint_name(caught.value) is not None
    assert getattr(caught.value.orig, "sqlstate", None) == "23503"


def test_converted_conversation_rejects_nonexistent_case(
    postgres_transaction_session,
):
    db = postgres_transaction_session
    missing_uuid = str(uuid4())

    with pytest.raises(IntegrityError) as caught:
        with db.begin_nested():
            _conversation(db, missing_uuid)

    assert _constraint_name(caught.value) is not None
    assert getattr(caught.value.orig, "sqlstate", None) == "23503"


def test_direct_case_delete_cascades_owned_data_and_clears_shared_links(
    postgres_transaction_session,
):
    db = postgres_transaction_session

    target = _case(db)
    unrelated = _case(db)

    target_id = target.id
    target_uuid = target.case_uuid
    unrelated_id = unrelated.id
    unrelated_uuid = unrelated.case_uuid

    artifact = _artifact(db, target)
    target_artifact_id = artifact.id

    target_pin = _pin(db, target_uuid)
    unrelated_pin = _pin(db, unrelated_uuid)

    target_chat = _conversation(db, target_uuid)
    unrelated_chat = _conversation(db, unrelated_uuid)

    target_chat_id = target_chat.id
    unrelated_chat_id = unrelated_chat.id
    unrelated_pin_id = unrelated_pin.id

    db.flush()

    try:
        with db.begin_nested():
            deleted = db.execute(
                text(
                    "DELETE FROM grievance_cases "
                    "WHERE id = :case_id"
                ),
                {"case_id": target_id},
            )

            assert deleted.rowcount == 1

    except IntegrityError as exc:
        if getattr(exc.orig, "sqlstate", None) != "23503":
            raise

        pytest.fail(
            "DB-FK-DELETION-RESTRICTED: PostgreSQL blocked "
            "parent-case deletion because dependent foreign keys "
            "lack the intended ON DELETE behavior."
        )

    # The owning case and its owned artifact must disappear.
    assert db.execute(
        text(
            "SELECT count(*) FROM grievance_cases "
            "WHERE id = :id"
        ),
        {"id": target_id},
    ).scalar_one() == 0

    assert db.execute(
        text(
            "SELECT count(*) FROM case_saved_artifacts "
            "WHERE id = :id"
        ),
        {"id": target_artifact_id},
    ).scalar_one() == 0

    # Pins are case references, not independently durable records.
    assert db.execute(
        text(
            "SELECT count(*) FROM steward_case_pins "
            "WHERE id = :id"
        ),
        {"id": target_pin.id},
    ).scalar_one() == 0

    # Shared assistant history must survive, with the deleted link cleared.
    converted = db.execute(
        text(
            "SELECT converted_case_uuid "
            "FROM global_assistant_conversations WHERE id = :id"
        ),
        {"id": target_chat_id},
    ).scalar_one()

    assert converted is None

    # Deleting one case must not affect an unrelated case or its links.
    assert db.execute(
        text(
            "SELECT count(*) FROM grievance_cases WHERE id = :id"
        ),
        {"id": unrelated_id},
    ).scalar_one() == 1

    assert db.execute(
        text(
            "SELECT count(*) FROM steward_case_pins WHERE id = :id"
        ),
        {"id": unrelated_pin_id},
    ).scalar_one() == 1

    assert db.execute(
        text(
            "SELECT converted_case_uuid "
            "FROM global_assistant_conversations WHERE id = :id"
        ),
        {"id": unrelated_chat_id},
    ).scalar_one() == unrelated_uuid


def test_existing_case_can_be_pinned(
    postgres_transaction_session,
):
    db = postgres_transaction_session
    case = _case(db)
    pin = _pin(db, case.case_uuid)

    assert pin.id is not None
    assert pin.case_uuid == case.case_uuid


def test_existing_case_can_be_linked_to_shared_conversation(
    postgres_transaction_session,
):
    db = postgres_transaction_session
    case = _case(db)
    conversation = _conversation(db, case.case_uuid)

    assert conversation.id is not None
    assert conversation.converted_case_uuid == case.case_uuid