from app.services.utc_time import storage_now
from datetime import datetime
from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.session import Base
from pgvector.sqlalchemy import Vector


class Organization(Base):
    __tablename__ = "organizations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    union_type: Mapped[str] = mapped_column(String(100), nullable=False)
    local_number: Mapped[str | None] = mapped_column(String(100), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=storage_now)

    source_documents: Mapped[list["SourceDocument"]] = relationship(back_populates="organization")


class SourceDocument(Base):
    __tablename__ = "source_documents"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    organization_id: Mapped[int | None] = mapped_column(ForeignKey("organizations.id", ondelete="SET NULL"), nullable=True)

    source_id: Mapped[str] = mapped_column(String(150), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    source_type: Mapped[str] = mapped_column(String(100), nullable=False)

    official_page: Mapped[str | None] = mapped_column(Text, nullable=True)
    download_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    final_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    local_path: Mapped[str | None] = mapped_column(Text, nullable=True)

    sha256: Mapped[str | None] = mapped_column(String(128), nullable=True)
    content_type: Mapped[str | None] = mapped_column(String(100), nullable=True)

    version: Mapped[str | None] = mapped_column(String(80), nullable=True)
    document_metadata: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    processing_strategy: Mapped[str | None] = mapped_column(
        String(80),
        nullable=True,
    )
    processing_status: Mapped[str] = mapped_column(
        String(40),
        nullable=False,
        default="pending",
        index=True,
    )
    processed_sha256: Mapped[str | None] = mapped_column(
        String(128),
        nullable=True,
    )
    processed_at: Mapped[datetime | None] = mapped_column(
        DateTime,
        nullable=True,
    )
    processing_error: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    is_current: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=storage_now)

    organization: Mapped["Organization"] = relationship(back_populates="source_documents")
    chunks: Mapped[list["SourceChunk"]] = relationship(back_populates="source_document")


class SourceChunk(Base):
    __tablename__ = "source_chunks"
    __table_args__ = (
        UniqueConstraint(
            "source_document_id", "chunk_index",
            name="uq_source_chunks_document_chunk_index",
        ),
        Index("ix_source_chunks_source_document_id", "source_document_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    source_document_id: Mapped[int] = mapped_column(ForeignKey("source_documents.id", ondelete="CASCADE"), nullable=False)

    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    page_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    section_label: Mapped[str | None] = mapped_column(String(100), nullable=True)
    text: Mapped[str] = mapped_column(Text, nullable=False)

    # Corpus-specific structure such as handbook code, chapter, section,
    # heading, and the chunking-strategy version used to create this chunk.
    chunk_metadata: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    embedding: Mapped[list[float] | None] = mapped_column(Vector(1536), nullable=True)
    # NULL signifies historical / unverified embedding provenance.
    embedding_model: Mapped[str | None] = mapped_column(String(150), nullable=True)
    embedding_dimensions: Mapped[int | None] = mapped_column(Integer, nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime, default=storage_now)

    source_document: Mapped["SourceDocument"] = relationship(back_populates="chunks")


class GrievanceCase(Base):
    """Grievance case with its conversation, workflow, memory, and artifacts."""

    __tablename__ = "grievance_cases"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    case_uuid: Mapped[str] = mapped_column(String(36), unique=True, nullable=False, index=True)
    case_number: Mapped[str | None] = mapped_column(String(120), nullable=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    user_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    local_number: Mapped[str | None] = mapped_column(String(100), nullable=True)
    initial_question: Mapped[str] = mapped_column(Text, nullable=False)
    known_facts: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    status: Mapped[str] = mapped_column(String(50), default="open")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=storage_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        default=storage_now,
        onupdate=storage_now,
    )

    messages: Mapped[list["CaseMessage"]] = relationship(back_populates="case")
    report_versions: Mapped[list["CaseReportVersion"]] = relationship(
        back_populates="case"
    )
    case_steps: Mapped[list["CaseStep"]] = relationship(back_populates="case")
    timeline_events: Mapped[list["CaseTimelineEventRecord"]] = relationship(
        back_populates="case",
    )
    form_draft_records: Mapped[list["CaseFormDraftRecord"]] = relationship(
        back_populates="case",
    )
    saved_artifacts: Mapped[list["CaseSavedArtifact"]] = relationship(
        back_populates="case",
    )
    assets: Mapped[list["CaseAsset"]] = relationship(back_populates="case")
    case_memory: Mapped["CaseMemoryRecord | None"] = relationship(
        back_populates="case",
        uselist=False,
    )
    domain_events: Mapped[list["CaseDomainEvent"]] = relationship(
        back_populates="case",
    )


class CaseMemoryRecord(Base):
    """Durable structured case memory used for workflow and AI continuity."""

    __tablename__ = "case_memories"
    __table_args__ = (
        UniqueConstraint("case_id", name="case_memories_case_id_key"),
        UniqueConstraint("case_uuid", name="case_memories_case_uuid_key"),
        Index("ix_case_memories_case_id", "case_id"),
        Index("ix_case_memories_case_uuid", "case_uuid"),
        Index("ix_case_memories_workflow_state", "workflow_state"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    case_id: Mapped[int] = mapped_column(
        ForeignKey("grievance_cases.id", ondelete="CASCADE"),
        nullable=False,
    )
    case_uuid: Mapped[str] = mapped_column(
        String(36),
        nullable=False,
    )
    schema_version: Mapped[str] = mapped_column(
        String(40),
        nullable=False,
        default="case_memory_v1",
    )
    memory_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    workflow_state: Mapped[str | None] = mapped_column(String(80), nullable=True)
    reopen_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=storage_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        default=storage_now,
        onupdate=storage_now,
    )

    case: Mapped["GrievanceCase"] = relationship(back_populates="case_memory")


class CaseDomainEvent(Base):
    """Internal case-domain event for event-driven Case Memory updates.

    Not a steward-facing Official Case Record substitute. Steward timeline
    events remain in case_timeline_events; this table drives memory/workflow
    projections with idempotent synchronous processing.
    """

    __tablename__ = "case_domain_events"
    __table_args__ = (
        UniqueConstraint("event_id", name="case_domain_events_event_id_key"),
        # Enforces the replay contract in CaseDomainEventService.publish_payload:
        # a given case may publish a given idempotency_key at most once. NULL
        # keys are unrestricted (standard SQL unique-index NULL semantics).
        Index(
            "ix_case_domain_events_case_idempotency",
            "case_uuid",
            "idempotency_key",
            unique=True,
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    event_id: Mapped[str] = mapped_column(String(36), nullable=False)
    case_id: Mapped[int] = mapped_column(
        ForeignKey("grievance_cases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    case_uuid: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    event_type: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, index=True)
    actor_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    grievance_step: Mapped[str | None] = mapped_column(String(50), nullable=True)
    source_type: Mapped[str | None] = mapped_column(String(80), nullable=True)
    source_uuid: Mapped[str | None] = mapped_column(String(36), nullable=True)
    metadata_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(160), nullable=True)
    schema_version: Mapped[str] = mapped_column(
        String(40), nullable=False, default="case_domain_event_v1"
    )
    processed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    processing_status: Mapped[str] = mapped_column(
        String(40), nullable=False, default="pending"
    )
    steward_timeline_event_uuid: Mapped[str | None] = mapped_column(
        String(36), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, default=storage_now)

    case: Mapped["GrievanceCase"] = relationship(back_populates="domain_events")


class CaseMessage(Base):
    """Conversation history within a grievance case."""

    __tablename__ = "case_messages"
    __table_args__ = (
        # Supports recent and paginated message reads ordered by created_at and id.
        Index("ix_case_messages_case_id_created_at", "case_id", "created_at", "id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    case_id: Mapped[int] = mapped_column(ForeignKey("grievance_cases.id", ondelete="CASCADE"), nullable=False)
    role: Mapped[str] = mapped_column(String(20), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    message_metadata: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=storage_now)

    case: Mapped["GrievanceCase"] = relationship(back_populates="messages")


class CaseReportVersion(Base):
    """Saved analysis report version; previews are stored separately in Case Memory."""

    __tablename__ = "case_report_versions"
    __table_args__ = (
        UniqueConstraint(
            "case_id",
            "version_number",
            name="uq_case_report_versions_case_id_version_number",
        ),
        # Serves the dashboard ROW_NUMBER() OVER (PARTITION BY case_id
        # ORDER BY version_number DESC, id DESC) query in saved_case_service.
        Index(
            "ix_case_report_versions_case_id_version",
            "case_id",
            "version_number",
            "id",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    case_id: Mapped[int] = mapped_column(ForeignKey("grievance_cases.id", ondelete="CASCADE"), nullable=False)
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    trigger_message_id: Mapped[int | None] = mapped_column(
        ForeignKey("case_messages.id", ondelete="SET NULL"),
        nullable=True,
    )
    report_data: Mapped[dict] = mapped_column(JSON, nullable=False)
    ranked_authorities: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    issue_analysis: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    evidence_items: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    retrieval_gaps: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    source_coverage_audit: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    report_summary: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=storage_now)

    case: Mapped["GrievanceCase"] = relationship(back_populates="report_versions")


class CaseStep(Base):
    """Grievance step within a case workspace, including historical steps."""

    __tablename__ = "case_steps"
    __table_args__ = (
        UniqueConstraint(
            "case_id",
            "step_type",
            name="uq_case_steps_case_id_step_type",
        ),
        # Already covers plain case_id lookups via the leftmost-prefix rule;
        # no separate single-column case_id index is needed.
        Index("ix_case_steps_case_id_step_type", "case_id", "step_type"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    case_id: Mapped[int] = mapped_column(ForeignKey("grievance_cases.id", ondelete="CASCADE"), nullable=False)
    case_uuid: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    step_type: Mapped[str] = mapped_column(String(50), nullable=False)
    step_number: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(50), nullable=False, default="open")
    is_closed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    was_reopened: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    appealed_from_prior_step: Mapped[str | None] = mapped_column(String(50), nullable=True)
    prior_step_id: Mapped[int | None] = mapped_column(
        ForeignKey("case_steps.id", ondelete="SET NULL"),
        nullable=True,
    )
    prior_step_outcome_uuid: Mapped[str | None] = mapped_column(String(36), nullable=True)
    report_version_id: Mapped[int | None] = mapped_column(
        ForeignKey("case_report_versions.id", ondelete="SET NULL"),
        nullable=True,
    )
    report_version_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    follow_up_message_ids: Mapped[list | None] = mapped_column(JSON, nullable=True)
    template_id: Mapped[str | None] = mapped_column(String(150), nullable=True)
    template_available: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    template_availability: Mapped[str | None] = mapped_column(String(80), nullable=True)
    step_metadata: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    opened_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    reopened_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=storage_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        default=storage_now,
        onupdate=storage_now,
    )

    case: Mapped["GrievanceCase"] = relationship(back_populates="case_steps")
    prior_step: Mapped["CaseStep | None"] = relationship(
        remote_side="CaseStep.id",
        foreign_keys=[prior_step_id],
    )
    outcomes: Mapped[list["CaseStepOutcome"]] = relationship(
        back_populates="case_step",
        foreign_keys="CaseStepOutcome.case_step_id",
    )
    timeline_events: Mapped[list["CaseTimelineEventRecord"]] = relationship(
        back_populates="case_step",
    )
    form_draft_records: Mapped[list["CaseFormDraftRecord"]] = relationship(
        back_populates="case_step",
    )


class CaseStepOutcome(Base):
    """Recorded decision or outcome for a grievance step."""

    __tablename__ = "case_step_outcomes"
    __table_args__ = (
        UniqueConstraint(
            "outcome_uuid",
            name="case_step_outcomes_outcome_uuid_key",
        ),
        # Serves saved_case_service's per-case outcome lookups and the
        # dashboard ROW_NUMBER() OVER (PARTITION BY case_id ORDER BY
        # recorded_at DESC, id DESC) window query.
        Index(
            "ix_case_step_outcomes_case_id_recorded_at",
            "case_id",
            "recorded_at",
            "id",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    outcome_uuid: Mapped[str] = mapped_column(String(36), nullable=False)
    case_id: Mapped[int] = mapped_column(ForeignKey("grievance_cases.id", ondelete="CASCADE"), nullable=False)
    case_uuid: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    case_step_id: Mapped[int] = mapped_column(ForeignKey("case_steps.id", ondelete="CASCADE"), nullable=False)
    step_type: Mapped[str] = mapped_column(String(50), nullable=False)
    outcome_type: Mapped[str] = mapped_column(String(50), nullable=False, default="pending")
    decision_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    decision_date: Mapped[str | None] = mapped_column(String(50), nullable=True)
    decision_maker_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    decision_maker_title: Mapped[str | None] = mapped_column(String(255), nullable=True)
    decision_document_refs: Mapped[list | None] = mapped_column(JSON, nullable=True)
    steward_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    close_step: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    close_case: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    appeal_to_next_step: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    next_step_type: Mapped[str | None] = mapped_column(String(50), nullable=True)
    recorded_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=storage_now)

    case_step: Mapped["CaseStep"] = relationship(
        back_populates="outcomes",
        foreign_keys=[case_step_id],
    )


class CaseTimelineEventRecord(Base):
    """Timestamped case workspace history event."""

    __tablename__ = "case_timeline_events"
    __table_args__ = (
        UniqueConstraint(
            "event_uuid",
            name="case_timeline_events_event_uuid_key",
        ),
        # Supports case history context lookups by case UUID and event timestamp.
        Index(
            "ix_case_timeline_events_case_uuid_event_timestamp",
            "case_uuid",
            "event_timestamp",
        ),
        # Supports per-case activity scans and dashboard event ranking by timestamp and id.
        Index(
            "ix_case_timeline_events_case_id_event_timestamp",
            "case_id",
            "event_timestamp",
            "id",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    event_uuid: Mapped[str] = mapped_column(String(36), nullable=False)
    case_id: Mapped[int] = mapped_column(ForeignKey("grievance_cases.id", ondelete="CASCADE"), nullable=False)
    case_uuid: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    case_step_id: Mapped[int | None] = mapped_column(
        ForeignKey("case_steps.id", ondelete="SET NULL"),
        nullable=True,
    )
    step_type: Mapped[str | None] = mapped_column(String(50), nullable=True)
    event_type: Mapped[str] = mapped_column(String(80), nullable=False)
    event_timestamp: Mapped[datetime] = mapped_column(DateTime, nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    details: Mapped[str | None] = mapped_column(Text, nullable=True)
    report_version_id: Mapped[int | None] = mapped_column(
        ForeignKey("case_report_versions.id", ondelete="SET NULL"),
        nullable=True,
    )
    report_version_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    follow_up_message_ids: Mapped[list | None] = mapped_column(JSON, nullable=True)
    draft_record_id: Mapped[int | None] = mapped_column(
        ForeignKey("case_form_draft_records.id", ondelete="SET NULL"),
        nullable=True,
    )
    draft_record_uuid: Mapped[str | None] = mapped_column(String(36), nullable=True)
    upload_refs: Mapped[list | None] = mapped_column(JSON, nullable=True)
    outcome_uuid: Mapped[str | None] = mapped_column(String(36), nullable=True)
    prior_step_type: Mapped[str | None] = mapped_column(String(50), nullable=True)
    next_step_type: Mapped[str | None] = mapped_column(String(50), nullable=True)
    export_ref: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=storage_now)

    case: Mapped["GrievanceCase"] = relationship(back_populates="timeline_events")
    case_step: Mapped["CaseStep | None"] = relationship(back_populates="timeline_events")


class CaseFormDraftRecord(Base):
    """Editable working draft and official grievance form versions."""

    __tablename__ = "case_form_draft_records"
    __table_args__ = (
        # Official draft versions are unique per case; working drafts are excluded.
        Index(
            "ux_case_form_drafts_official_version",
            "case_id",
            "draft_version",
            unique=True,
            postgresql_where=text("is_official IS TRUE"),
            sqlite_where=text("is_official IS TRUE"),
        ),
        UniqueConstraint(
            "draft_uuid",
            name="case_form_draft_records_draft_uuid_key",
        ),
        # Enforces the replay contract in
        # CaseSavedArtifactService.save_and_print_grievance: a given case may
        # save one official grievance draft per idempotency_key. NULL keys
        # (working/unofficial drafts) are unrestricted.
        Index(
            "ix_case_form_draft_records_idempotency",
            "case_uuid",
            "idempotency_key",
            unique=True,
        ),
        # Supports per-case draft reads ordered by created_at.
        Index("ix_case_form_draft_records_case_id_created_at", "case_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    draft_uuid: Mapped[str] = mapped_column(String(36), nullable=False)
    case_id: Mapped[int] = mapped_column(ForeignKey("grievance_cases.id", ondelete="CASCADE"), nullable=False)
    case_uuid: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    case_step_id: Mapped[int] = mapped_column(ForeignKey("case_steps.id", ondelete="CASCADE"), nullable=False)
    template_id: Mapped[str] = mapped_column(String(150), nullable=False)
    template_version: Mapped[str | None] = mapped_column(String(80), nullable=True)
    report_version_id: Mapped[int | None] = mapped_column(
        ForeignKey("case_report_versions.id", ondelete="SET NULL"),
        nullable=True,
    )
    report_version_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    follow_up_message_ids: Mapped[list | None] = mapped_column(JSON, nullable=True)
    draft_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    draft_status: Mapped[str] = mapped_column(String(50), nullable=False)
    validation_status: Mapped[str | None] = mapped_column(String(50), nullable=True)
    missing_required_field_ids: Mapped[list | None] = mapped_column(JSON, nullable=True)
    steward_override_field_ids: Mapped[list | None] = mapped_column(JSON, nullable=True)
    field_values: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    content_snapshot: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    is_official: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    saved_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    printed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    pdf_asset_uuid: Mapped[str | None] = mapped_column(String(36), nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(120), nullable=True)
    approval_status: Mapped[str | None] = mapped_column(String(50), nullable=True)
    export_status: Mapped[str | None] = mapped_column(String(50), nullable=True)
    export_attempted: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    exported_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)

    case: Mapped["GrievanceCase"] = relationship(back_populates="form_draft_records")
    case_step: Mapped["CaseStep"] = relationship(back_populates="form_draft_records")


class CaseSavedArtifact(Base):
    """Official saved case artifact with versioned content and mutable print status."""

    __tablename__ = "case_saved_artifacts"
    __table_args__ = (
        UniqueConstraint(
            "case_id",
            "artifact_type",
            "version_number",
            name="uq_case_saved_artifacts_case_type_version",
        ),
        Index(
            "ux_case_saved_artifacts_one_latest_official",
            "case_id",
            "artifact_type",
            unique=True,
            postgresql_where=text("is_latest_official IS TRUE"),
            sqlite_where=text("is_latest_official IS TRUE"),
        ),
        UniqueConstraint(
            "artifact_uuid",
            name="case_saved_artifacts_artifact_uuid_key",
        ),
        # Enforces the replay contract in CaseSavedArtifactService
        # (save_and_print_report / save_and_print_grievance): one official
        # artifact per case per idempotency_key. NULL keys are unrestricted.
        Index(
            "ix_case_saved_artifacts_idempotency",
            "case_uuid",
            "idempotency_key",
            unique=True,
        ),
        # Already covers plain case_id lookups via the leftmost-prefix rule
        # (_next_artifact_version, _clear_latest_flag); no separate
        # single-column case_id index is needed.
        Index("ix_case_saved_artifacts_case_type", "case_id", "artifact_type"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    artifact_uuid: Mapped[str] = mapped_column(String(36), nullable=False)
    case_id: Mapped[int] = mapped_column(ForeignKey("grievance_cases.id", ondelete="CASCADE"), nullable=False)
    case_uuid: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    artifact_type: Mapped[str] = mapped_column(String(50), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    version_label: Mapped[str] = mapped_column(String(255), nullable=False)
    grievance_step: Mapped[str | None] = mapped_column(String(50), nullable=True)
    template_id: Mapped[str | None] = mapped_column(String(150), nullable=True)
    template_version: Mapped[str | None] = mapped_column(String(80), nullable=True)
    content_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    key_summary_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    source_report_version_id: Mapped[int | None] = mapped_column(
        ForeignKey("case_report_versions.id", ondelete="SET NULL"),
        nullable=True,
    )
    source_report_version_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source_draft_record_uuid: Mapped[str | None] = mapped_column(String(36), nullable=True)
    pdf_asset_uuid: Mapped[str | None] = mapped_column(String(36), nullable=True)
    pdf_status: Mapped[str] = mapped_column(String(50), nullable=False, default="pending")
    printed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_latest_official: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    saved_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    saved_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    idempotency_key: Mapped[str | None] = mapped_column(String(120), nullable=True)
    status: Mapped[str] = mapped_column(String(50), nullable=False, default="official")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=storage_now)

    case: Mapped["GrievanceCase"] = relationship(back_populates="saved_artifacts")


class CaseAsset(Base):
    """Metadata and file references for case-owned uploads and generated artifacts."""

    __tablename__ = "case_assets"
    __table_args__ = (
        UniqueConstraint("asset_uuid", name="case_assets_asset_uuid_key"),
        # Already covers plain case_id lookups (selectinload(GrievanceCase.
        # assets)) via the leftmost-prefix rule; no separate single-column
        # case_id index is needed.
        Index("ix_case_assets_case_id_category", "case_id", "asset_category"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    asset_uuid: Mapped[str] = mapped_column(String(36), nullable=False)
    case_id: Mapped[int] = mapped_column(ForeignKey("grievance_cases.id", ondelete="CASCADE"), nullable=False)
    case_uuid: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    asset_category: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    original_filename: Mapped[str | None] = mapped_column(String(255), nullable=True)
    stored_filename: Mapped[str | None] = mapped_column(String(255), nullable=True)
    stored_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    mime_type: Mapped[str | None] = mapped_column(String(150), nullable=True)
    file_size: Mapped[int | None] = mapped_column(Integer, nullable=True)
    sha256: Mapped[str | None] = mapped_column(String(128), nullable=True)
    uploaded_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    source: Mapped[str] = mapped_column(String(50), nullable=False, default="api")
    version_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    parent_asset_uuid: Mapped[str | None] = mapped_column(String(36), nullable=True)
    report_version_id: Mapped[int | None] = mapped_column(
        ForeignKey("case_report_versions.id", ondelete="SET NULL"),
        nullable=True,
    )
    report_version_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    draft_record_uuid: Mapped[str | None] = mapped_column(String(36), nullable=True)
    status: Mapped[str] = mapped_column(String(50), nullable=False, default="active")
    asset_metadata: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=storage_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        default=storage_now,
        onupdate=storage_now,
    )

    case: Mapped["GrievanceCase"] = relationship(back_populates="assets")


class GlobalAssistantConversation(Base):
    """Global assistant conversation scoped to a steward browser session."""

    __tablename__ = "global_assistant_conversations"
    __table_args__ = (
        UniqueConstraint(
            "conversation_uuid",
            name="gac_conversation_uuid_key",
        ),
        Index("ix_gac_owner_id", "owner_id"),
        Index("ix_gac_converted_case_uuid", "converted_case_uuid"),
        Index("ix_gac_owner_updated", "owner_id", "updated_at"),
        Index("ix_gac_owner_created", "owner_id", "created_at"),
        Index(
            "ix_gac_owner_one_active",
            "owner_id",
            unique=True,
            postgresql_where=text("status = 'active' AND deleted_at IS NULL"),
            sqlite_where=text("status = 'active' AND deleted_at IS NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    conversation_uuid: Mapped[str] = mapped_column(String(36), nullable=False)
    owner_id: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(String(120), nullable=False, default="New conversation")
    title_source: Mapped[str] = mapped_column(String(20), nullable=False, default="fallback")
    preview_text: Mapped[str | None] = mapped_column(String(240), nullable=True)
    pinned: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="active")
    converted_case_uuid: Mapped[str | None] = mapped_column(String(36), ForeignKey("grievance_cases.case_uuid", name="fk_gac_converted_case_uuid", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=storage_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=storage_now, nullable=False)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    messages: Mapped[list["GlobalAssistantMessage"]] = relationship(
        back_populates="conversation",
        cascade="all, delete-orphan",
        order_by="GlobalAssistantMessage.created_at",
    )
    attachments: Mapped[list["GlobalAssistantAttachment"]] = relationship(
        back_populates="conversation",
        cascade="all, delete-orphan",
    )


class GlobalAssistantMessage(Base):
    """Message belonging to a global assistant conversation."""

    __tablename__ = "global_assistant_messages"
    __table_args__ = (
        UniqueConstraint("message_uuid", name="gam_message_uuid_key"),
        Index("ix_gam_conversation_created", "conversation_id", "created_at", "id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    message_uuid: Mapped[str] = mapped_column(String(36), nullable=False)
    conversation_id: Mapped[int] = mapped_column(
        ForeignKey("global_assistant_conversations.id", ondelete="CASCADE"),
        nullable=False,
    )
    role: Mapped[str] = mapped_column(String(20), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    message_metadata: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=storage_now, nullable=False)

    conversation: Mapped["GlobalAssistantConversation"] = relationship(
        back_populates="messages",
    )


class GlobalAssistantAttachment(Base):
    """Non-case attachment owned by a global assistant conversation."""

    __tablename__ = "global_assistant_attachments"
    __table_args__ = (
        UniqueConstraint("attachment_uuid", name="gaa_attachment_uuid_key"),
        Index("ix_gaa_conversation_id", "conversation_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    attachment_uuid: Mapped[str] = mapped_column(String(36), nullable=False)
    conversation_id: Mapped[int] = mapped_column(
        ForeignKey("global_assistant_conversations.id", ondelete="CASCADE"),
        nullable=False,
    )
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    stored_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    stored_path: Mapped[str] = mapped_column(Text, nullable=False)
    mime_type: Mapped[str] = mapped_column(String(150), nullable=False)
    file_size: Mapped[int] = mapped_column(Integer, nullable=False)
    sha256: Mapped[str] = mapped_column(String(128), nullable=False)
    kind: Mapped[str] = mapped_column(String(20), nullable=False, default="file")
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="ready")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=storage_now, nullable=False)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    conversation: Mapped["GlobalAssistantConversation"] = relationship(
        back_populates="attachments",
    )


class StewardCasePin(Base):
    """Steward-scoped pin for an existing case. Does not own the case."""

    __tablename__ = "steward_case_pins"
    __table_args__ = (
        UniqueConstraint("owner_id", "case_uuid", name="scp_owner_case_key"),
        Index("ix_scp_owner", "owner_id"),
        Index("ix_scp_case_uuid", "case_uuid"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[str] = mapped_column(String(64), nullable=False)
    case_uuid: Mapped[str] = mapped_column(String(36), ForeignKey("grievance_cases.case_uuid", name="fk_scp_case_uuid_grievance_cases", ondelete="CASCADE"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=storage_now, nullable=False)
