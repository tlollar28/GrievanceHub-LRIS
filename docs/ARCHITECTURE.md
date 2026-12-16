# Architecture

GrievanceHub – LRIS consists of a React frontend, a FastAPI backend, and a PostgreSQL database. The backend is organized into services for documentary research, conversational AI, case management, and document generation.

Application services run within the same backend and share database access, storage infrastructure, and AI execution resources.

## System Overview

```mermaid
flowchart TB
    Steward[Union steward] --> Web[React / TypeScript]
    subgraph LRIS[GrievanceHub – LRIS]
        Web -->|HTTP| API[FastAPI backend]
        API -->|SQLAlchemy| DB[(PostgreSQL / pgvector)]
        API --> Files[File storage]
    end
    API -->|Model and embedding requests| OpenAI[OpenAI API]
```

The frontend manages user interaction and presentation. Case state, workflow validation, research execution, and official document persistence are handled by the backend.

## Frontend

The frontend uses React and TypeScript, with React Router for navigation and TanStack Query for server-state management.

The dashboard provides access to the global assistant and saved cases. Individual case workspaces display the conversation, investigative context, supporting evidence, available workflow actions, and associated documents.

Case workspaces retrieve their state from the backend using the case identifier. Mutations return updated server information, which the frontend uses to refresh the affected views.

Unsaved document edits are maintained separately from persisted document records. This allows grievance fields to be edited without changing the official record until the document is saved.

API clients handle JSON requests, multipart file uploads, and binary document responses. Designated case operations use TypeScript contracts generated from the backend API specification.

Entry points:

- [Application routes](../frontend/src/app/routes.tsx)
- [Steward API client](../frontend/src/api/stewardClient.ts)

## Backend

The FastAPI application is initialized in [`app/main.py`](../app/main.py). Request and response contracts are defined using Pydantic schemas.

Routes are grouped by responsibility:

| Route Group | Operations |
|---|---|
| Assistant | Conversations, attachments, and case conversion |
| Cases | Case interactions, evidence, workflow, and official documents |
| Research | Source discovery, passage retrieval, and documentary research |
| Sources | Source inspection, processing, and knowledge base management |
| Exports | Document previews and rendering |

Route handlers delegate operations to the corresponding backend services. SQLAlchemy sessions provide the database transaction context for these operations.

## Data Model

The relational models are defined in [`app/database/models.py`](../app/database/models.py). Alembic manages schema migrations.

The principal models fall into three areas.

### Knowledge Base

| Model | Purpose |
|---|---|
| `Organization` | Organizational association for source material |
| `SourceDocument` | Document identity, classification, processing state, and provenance |
| `SourceChunk` | Extracted passages, page references, and vector embeddings |

### Case Records

| Model | Purpose |
|---|---|
| `GrievanceCase` | Case identity and current state |
| `CaseMessage` | Persisted case conversations |
| `CaseMemoryRecord` | Structured investigative context |
| `CaseAsset` | Supporting files and associated metadata |
| `CaseStep` | Grievance progression |
| `CaseStepOutcome` | Recorded decisions and outcomes |
| `CaseDomainEvent` | Case operations and memory projection events |
| `CaseTimelineEventRecord` | Chronological case history |
| `CaseReportVersion` | Saved analysis report revisions |
| `CaseFormDraftRecord` | Grievance form drafts |
| `CaseSavedArtifact` | Official documents and associated export information |

```mermaid
erDiagram
    GrievanceCase ||..o| CaseMemoryRecord : case_id
    GrievanceCase ||..o{ CaseStep : case_id
    GrievanceCase ||..o{ CaseReportVersion : case_id
    GrievanceCase ||..o{ CaseSavedArtifact : case_id
    CaseReportVersion o|..o{ CaseSavedArtifact : source_report_version_id

    GrievanceCase {
        int id PK
        string case_uuid UK
        string status
    }
    CaseMemoryRecord {
        int id PK
        int case_id FK, UK
    }
    CaseStep {
        int id PK
        int case_id FK
        string step_type
    }
    CaseReportVersion {
        int id PK
        int case_id FK
        int version_number
    }
    CaseSavedArtifact {
        int id PK
        int case_id FK
        int source_report_version_id FK
        string artifact_type
    }
```

### Global Assistant

| Model | Purpose |
|---|---|
| `GlobalAssistantConversation` | Conversation identity and history metadata |
| `GlobalAssistantMessage` | User and assistant messages |
| `GlobalAssistantAttachment` | Conversation-associated files |

The entity-relationship diagram shows selected case relationships rather than the complete database schema.

Case records and conversational history are maintained independently of the contractual knowledge base.

## Source Processing and Indexing

Source processing converts PDF documents into searchable passages.

Source processing commits the processing status before rebuilding the index. If the rebuild fails, the service rolls back index changes and records failure when the source identity and processing state still permit it.

[`source_processing_service.py`](../app/services/source_processing_service.py) verifies document content, extracts page text, creates chunks, and requests embeddings through the AI gateway.

A `SourceChunk` retains its association with the parent `SourceDocument`, along with page and passage information. This allows retrieved text to be traced back to its originating document.

Document hashes and processing metadata are stored alongside source records. Embedding metadata allows retrieval services to determine whether an indexed passage is compatible with the configured embedding model.

## Research Engine

The research engine retrieves documentary evidence from the National Agreement, Contract Interpretation Manual, Employee and Labor Relations Manual, and supervisor manuals.

Its primary responsibility is to identify relevant evidence for the matters raised in a question or investigation. The retrieval process accounts for both the subject of a dispute and the authority of the documents returned.

### Source Eligibility and Vector Search

Source eligibility is evaluated before passages are ranked.

[`source_eligibility.py`](../app/services/source_eligibility.py) defines predicates for document classification, organizational scope, current-document status, processing state, and embedding compatibility.

The pgvector backend receives a set of eligible chunk identifiers. It calculates cosine distance between the query embedding and the stored passage embeddings and returns ranked results.

Source classification and access scope are determined by the calling retrieval service rather than by the vector index itself.

Implementation: [`vector_search.py`](../app/services/vector_search.py)

### Analysis-Oriented Retrieval

Complex labor relations matters frequently involve more than one issue. A disciplinary dispute, for example, may require research into contractual protections, procedural compliance, and management responsibilities.

The research pipeline separates these issues so that evidence supporting one matter does not obscure missing evidence for another.

```mermaid
flowchart TD
    Input[Research question and case context] --> Plan[Issue discovery and query planning]
    Plan --> Retrieve[Issue-specific and global retrieval]
    DB[(PostgreSQL / pgvector)] --> Retrieve
    Retrieve --> Pool[Issue evidence pools]
    Pool --> Supplement[Conditional backfill, named provisions and cross-references]
    Supplement --> Evidence[Retrieved passages and coverage gaps]
    Evidence --> Rank[Authority ranking and reconciliation]
    Rank --> Report[Analysis and report construction]
    Report --> Validate[Citation validation]
    Validate --> Result[Structured analysis]
```

The diagram shows the analysis-oriented flow. Conversational research and direct source queries may use a subset of these services.

`KnowledgeRetrievalService.search_all()` coordinates issue-specific retrieval, candidate scoring, evidence pooling, and supplementary acquisition.

The service first retrieves candidates for individual issues. It also performs broader searches and assigns relevant candidates to the corresponding issue pools.

Additional acquisition paths address:

- Issues with empty evidence pools
- Missing source classifications
- Explicitly named contractual provisions
- References to related provisions
- Supplementary source-specific retrieval

These operations are subject to retrieval budgets. The returned research result includes evidence pools, coverage information, unresolved references, and retrieval execution metadata.

| Component | Responsibility |
|---|---|
| [`issue_discovery.py`](../app/services/issue_discovery.py) | Identifies research issues |
| [`issue_research_plan.py`](../app/services/issue_research_plan.py) | Constructs research queries |
| [`retrieval_acquisition.py`](../app/services/retrieval_acquisition.py) | Acquires candidate passages |
| [`retrieval_pool.py`](../app/services/retrieval_pool.py) | Scores and assigns candidates to issues |
| [`named_authority.py`](../app/services/named_authority.py) | Resolves named documentary provisions |
| [`issue_coverage.py`](../app/services/issue_coverage.py) | Assesses evidence coverage |
| [`knowledge_retrieval_service.py`](../app/services/knowledge_retrieval_service.py) | Coordinates research operations |

### Source-Specific Retrieval

[`RetrievalOrchestrator`](../app/services/retrieval/orchestrator.py) validates retrieval requests, determines the applicable source domains, and coordinates source-specific retrieval components.

Contractual and supervisory material are handled through dedicated retrieval components. The results are merged into a common retrieval response containing passages, source metadata, and execution outcomes.

This allows retrieval behavior to account for the characteristics of each source family while maintaining a common evidence interface.

### Authority Ranking

A relevant passage does not necessarily establish the contractual basis for a finding. A supervisor manual may describe a procedure that is material to a dispute, while the governing contractual requirement appears in the National Agreement.

LRIS evaluates these roles during authority classification and ranking.

[`authority_ranker.py`](../app/services/authority_ranker.py) and [`authority_ranking_policy.py`](../app/services/authority_ranking_policy.py) evaluate candidate authorities. [`authority_reconciliation.py`](../app/services/authority_reconciliation.py) reconciles selected authorities with the available evidence.

The resulting authorities and supporting passages provide the documentary basis for the analysis report.

### Citation Validation

Generated reports retain references to the passages used during research.

[`citation_validator.py`](../app/services/citation_validator.py) validates evidence identifiers, authority labels, and quotation containment. Saved authorities can also be checked against source eligibility and the current indexed material.

An existing source reference establishes provenance for a passage; it does not, by itself, establish that a generated conclusion is correct. Research coverage, unresolved issues, and evidence limitations remain relevant to the resulting analysis.

## AI Execution

Model requests and embedding generation are handled by [`AIModelGateway`](../app/services/ai_model_gateway.py).

The gateway provides a common interface for structured model responses, embedding requests, provider error handling, and retry behavior.

[`ai_execution.py`](../app/services/ai_execution.py) defines execution scopes with limits for provider attempts, elapsed execution time, tokens, and estimated inference cost.

Nested operations can inherit an existing execution budget. A research operation that performs several embedding requests and model calls can therefore consume a shared allowance instead of allocating an independent budget for every operation.

Supported generation workflows validate model output before accepting the result. Depending on the validation outcome and remaining budget, recovery may involve additional research or another generation attempt.

Provider failures and insufficient research evidence are represented separately. A failed model request does not establish that the knowledge base lacks relevant material.

[`ai_observability.py`](../app/services/ai_observability.py) provides structured execution instrumentation for model activity, timing, and operation outcomes.

## Conversational Architecture

### Global Assistant

The global assistant handles general labor relations research outside a case workspace.

[`global_chat_history_service.py`](../app/services/global_chat_history_service.py) manages conversation records, message history, attachments, and conversation state.

[`global_assistant_service.py`](../app/services/global_assistant_service.py) constructs the model context from the conversation and available supporting material. Research-backed responses use retrieved documentary passages.

A conversation can be converted into a case when the subject requires a formal investigation. [`case_conversion_service.py`](../app/services/case_conversion_service.py) coordinates the creation of the case and transfer of associated context.

### Case Conversations

`CaseInteractionService.submit_interaction()` handles interactions within an existing case.

Fact updates can be committed before follow-up generation. The conversational exchange and its memory-projection outcome are persisted separately.

The interaction service checks whether the case permits further investigation. Terminal cases must be reopened before accepting new interactions.

Submitted text, explicit fact updates, clarifications, and attachment references provide context for the interaction. Context-only updates and conversational requests follow the applicable processing path.

Ordinary conversation does not generate an official analysis report or grievance document.

Implementation:

- [`case_interaction_service.py`](../app/services/case_interaction_service.py)
- [`follow_up_chat_service.py`](../app/services/follow_up_chat_service.py)

## Case Memory

Case Memory stores the facts collected during an investigation and the context required by subsequent case operations.

When new information is provided, [`canonical_fact_service.py`](../app/services/canonical_fact_service.py) processes the incoming facts and updates the canonical case state.

Information extracted from conversation is handled differently from explicit steward corrections. Conflicting values can remain recorded as unresolved facts until the available information supports their reconciliation.

The service prepares incoming fact data before acquiring the memory record lock. The locked mutation updates the canonical memory state and projects known facts into the case record.

Subsequent research, conversational responses, and document generation use this maintained context.

### Domain Events and Projections

[`case_domain_event_service.py`](../app/services/case_domain_event_service.py) records consequential operations and applies associated Case Memory projections.

Event processing occurs within the application's database transaction environment.

Operations that require a completed projection use `publish_required()`. If the event cannot be processed successfully, the service raises an error rather than allowing the caller to treat the required memory update as complete.

Related implementation: [`case_memory_service.py`](../app/services/case_memory_service.py)

## Case Lifecycle

A case retains its identity from the initial investigation through grievance progression and resolution.

Step 1 and Step 2 proceedings are represented by progression records associated with the same case. Decisions and appeals are recorded against the relevant step.

### Grievance Progression

A Step 1 appeal advances the existing case to Step 2. A Step 2 appeal records the appeal without creating another active step.

### Case Status

A closed, settled, or archived case must reopen before transitioning to a different terminal status.

The lifecycle service coordinates case status, progression, memory, domain events, and timeline entries.

Closure, settlement, archival, and reopening are managed as case lifecycle operations.

Consequential state changes acquire a lock on the parent case record. This coordinates concurrent operations against the same case and its dependent records.

Implementation:

- [`case_lifecycle_service.py`](../app/services/case_lifecycle_service.py)
- [`case_outcome_command.py`](../app/services/case_outcome_command.py)
- [`case_repository.py`](../app/services/case_repository.py)

## Evidence Management

[`case_asset_service.py`](../app/services/case_asset_service.py) manages supporting documents and images associated with an investigation.

Asset records retain the file's content hash, media information, storage reference, and case association.

Supported document content can be extracted for conversational and analytical context. Compatible images can be supplied to multimodal inference operations.

Uploaded case evidence remains distinct from the contractual knowledge base. An employee statement, disciplinary notice, or supporting photograph provides information about the circumstances of a dispute; contractual and policy documents provide the authority against which those circumstances are evaluated.

## Document Generation

### Analysis Reports

The Generate Analysis Report operation builds an analysis from the available case facts, identified issues, research evidence, and applicable authorities.

[`case_analysis_preview.py`](../app/services/case_analysis_preview.py) constructs the review payload. The preview is stored in Case Memory and presented to the steward.

Generating or reviewing a preview does not allocate an official report version.

### Grievance Forms

[`grievance_generation_service.py`](../app/services/grievance_generation_service.py) assembles case information and resolves the applicable Step 1 or Step 2 form template.

Deterministic field mappings provide the initial form values. The generation service supplements eligible fields with model-generated proposals and validates the results against available case context.

The form editor allows these values to be reviewed and modified. PDF export applies the reviewed fields to the corresponding official form template when that template is available.

Implementation: [`grievance_pdf_export_service.py`](../app/services/grievance_pdf_export_service.py)

### Official Document Persistence

Official document versions are created when a save operation is confirmed.

Report persistence involves both the saved report version and its associated official artifact. These records retain their relationship to the case and applicable grievance step.

```mermaid
sequenceDiagram
    participant API as Case API
    participant Save as Artifact service
    participant DB as PostgreSQL
    participant PDF as Print service

    API->>Save: save_and_print_report()
    Save->>DB: Begin savepoint; look up idempotency key
    alt Existing operation
        Save->>Save: Validate replay payload
    else New operation
        Save->>DB: Begin nested savepoint; lock case
        Save->>Save: Resolve report version and create artifact
        Save->>DB: Flush version and artifact
        Note over Save,DB: Replay a competing operation if detected;<br/>roll back the inner savepoint on a uniqueness conflict.
    end
    opt PDF requested and preparation required
        Save->>PDF: Prepare report PDF
        PDF-->>Save: PDF status or rendering error
    end
    Note over Save,DB: Persist required events and projections<br/>for the applicable save or print path.
    Save->>DB: Complete savepoint and commit (API default)
    Save-->>API: Saved artifact and PDF status
```

The sequence illustrates analysis report persistence, including the new-operation and idempotent-replay paths. Unhandled validation, projection, or transaction failures prevent a successful completion response.

The save service requires an idempotency key for a confirmed operation.

For a new report save, version resolution and artifact creation occur within a database savepoint. The parent case row is locked before version allocation, serializing concurrent saves against the same case.

If a competing request encounters the idempotency uniqueness constraint, the contested savepoint can be rolled back and the existing operation examined. A payload digest distinguishes a valid replay from a conflicting request.

PDF preparation and document persistence have separate result states. A PDF rendering failure can be reported without discarding an otherwise successful document save.

Implementation:

- [`case_saved_artifact_service.py`](../app/services/case_saved_artifact_service.py)
- [`official_report_store.py`](../app/services/official_report_store.py)
- [`official_print_service.py`](../app/services/official_print_service.py)

## Transaction Management and File Storage

Relational persistence uses PostgreSQL constraints, SQLAlchemy transactions, row-level locking, and savepoints.

Case locks coordinate operations that allocate document versions or modify consequential workflow state. Database constraints provide additional enforcement of record relationships and uniqueness.

File storage operates outside the relational transaction. Rolling back a database transaction does not automatically remove a file written during that operation.

[`generated_asset_transactions.py`](../app/services/generated_asset_transactions.py) registers SQLAlchemy transaction handlers to track associated generated files and perform compensating cleanup when persistence fails.

The handlers distinguish savepoint completion from completion of the outer transaction. Releasing a savepoint does not establish that the associated database changes have been durably committed.

## Access Boundaries

The current HTTP boundary restricts network access to loopback connections and validates request host and origin information.

Source-management and retrieval endpoints distinguish read access from administrative operations. Global assistant history is associated with a server-derived session identifier.

These mechanisms do not provide production user authentication or comprehensive per-user case authorization. Those capabilities form part of the planned identity and security architecture.

## Testing

Testing is organized around service behavior, API contracts, database integrity, frontend interactions, and document workflows.

| Test Area | Coverage |
|---|---|
| Research | Source eligibility, retrieval, authority classification, evidence selection, and citation validation |
| AI execution | Provider failure handling, structured responses, and execution limits |
| Case services | Fact mutations, memory projections, progression, and lifecycle transitions |
| PostgreSQL | Concurrent writes, version allocation, uniqueness constraints, and transaction recovery |
| Document services | Form generation, save operations, PDF preparation, and artifact consistency |
| Frontend | Conversation interfaces, case navigation, document review, and server-state updates |

Backend tests use pytest. Frontend testing uses Vitest, Testing Library, and Playwright.

## Planned Architecture

The following describes the intended development direction. These components extend the existing architecture and are not presented as deployed functionality.

### Unified Assistant

The conversational architecture will support general research and case-specific investigation through a common assistant environment.

Persistent conversations, shared context management, and integrated case workspaces will provide continuity between research, evidence collection, and document preparation.

### Retrieval and Document Intelligence

The research engine will be extended through hybrid lexical and semantic retrieval, improved document processing, and graph-assisted evidence discovery.

Documentary relationships will support research across connected contractual provisions, interpretations, and policy requirements. Temporal applicability and source-version information will provide additional context for historical disputes.

Evaluation will measure retrieval relevance, authority selection, citation accuracy, contradiction handling, and the quality of generated analysis.

### Agent Orchestration

The planned investigation architecture introduces bounded orchestration over retrieval, evidence analysis, and other research services.

Typed tools will provide defined interfaces for research operations. Execution budgets, durable operation state, cancellation, and recovery will support investigations requiring multiple research steps.

Specialist agent configurations and GraphRAG techniques will be evaluated against representative labor relations research tasks.

### Identity and Security

Production access will require invitation-only identity provisioning, authentication, session management, and authorization at the case and resource levels.

The planned security architecture includes employee data protection, audit logging, encryption, secrets management, threat modeling, and controls governing the transfer of information to external AI providers.

### Cloud Infrastructure

AWS is the target infrastructure for production deployment.

```mermaid
flowchart TB
    User[Authorized NPMHU personnel] -->|HTTPS| Access[Ingress and identity]
    subgraph AWS[AWS - planned]
        subgraph VPC[Amazon VPC]
            ECS[Amazon ECS] --> RDS[(Amazon RDS / PostgreSQL)]
        end
        ECS --> S3[Amazon S3]
        ECR[Amazon ECR] -->|Container images| ECS
        ECS --> CW[CloudWatch]
    end
    Access --> ECS
    ECS -->|Model and embedding requests| OpenAI[OpenAI API]
```

The diagram represents the proposed logical deployment architecture. Detailed network topology, compute sizing, and deployment configuration are not represented.

Containerized workloads are planned for Amazon ECS, with Amazon RDS providing managed PostgreSQL and Amazon S3 providing object storage for documents and evidence.

Terraform will manage infrastructure provisioning. Network boundaries, infrastructure permissions, encryption, and secrets management will be incorporated into the deployment architecture.

### Engineering Operations

Continuous integration and deployment will extend the existing automated test infrastructure.

The planned engineering workflow includes dependency and container scanning, infrastructure validation, model and prompt versioning, continuous AI evaluation, and deployment verification.

OpenTelemetry and Amazon CloudWatch will support application tracing, operational metrics, error monitoring, and inference observability.

Production reliability work will include performance and concurrency testing, service-level objectives, backup restoration, disaster recovery, resource utilization, and operating cost analysis.
