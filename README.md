# GrievanceHub – LRIS

**Labor Relations Intelligence System**

GrievanceHub is an AI-assisted labor relations case management platform developed for authorized National Postal Mail Handlers Union (NPMHU) personnel. It supports contractual and workplace policy research, employee rights, case investigations, evidence management, and grievance proceedings.

LRIS brings together a domain-specific AI research engine and a case management system. Research can be conducted independently or as part of an investigation, with case findings, supporting evidence, correspondence, and grievance documents maintained throughout the life of a case.

## Features

### AI Research

- Contractual research and workplace policy interpretation
- Issue identification and research query decomposition
- Source-specific retrieval and contractual authority ranking
- Named-provision and cross-reference retrieval
- Evidence coverage assessment and citation validation

### Case Management

- Global AI assistant and case-specific conversations
- Persistent case history and structured Case Memory
- Document and image attachments
- Step 1 and Step 2 grievance progression
- Outcome and appeal tracking
- Settlement, closure, archival, and reopening

### Document Generation

- Issue-based analysis reports with supporting authorities and findings
- Official grievance form generation and field editing
- PDF rendering and export
- Document versioning and official case records

## Knowledge Base

The research engine uses retrieval-augmented generation (RAG) against contractual and policy documents specific to postal labor relations.

| Source | Subject Matter |
|---|---|
| National Agreement | Contractual provisions, employee rights, and negotiated obligations |
| Contract Interpretation Manual (CIM) | Interpretation and application of contractual provisions |
| Employee and Labor Relations Manual (ELM) | Employment policies, procedures, and requirements |
| USPS Supervisor Manuals | Supervisory responsibilities and administrative procedures |

LRIS indexes source documents in PostgreSQL using pgvector. The research engine identifies the issues raised in a question or investigation and retrieves passages relevant to each issue. Additional searches can resolve named articles, related provisions, and gaps in the available evidence.

Retrieved passages are ranked according to their relevance and documentary authority. Source references and quotations are validated against the retrieved material before use in supported analysis workflows.

## Case Workspace

An investigation may begin with a question, a description of an incident, or supporting documents. Conversation material collected through the global assistant can be transferred into a case.

As an investigation develops, Case Memory maintains known facts, corrections, unresolved information, and references to case evidence. The AI uses this information when answering follow-up questions or generating an analysis.

Analysis reports and grievance forms are generated on request. Reports are presented for review, and grievance fields can be edited before saving. Official document versions are created through an explicit save operation and retained in the case history.

## Technical Architecture

The platform uses a React frontend and a Python/FastAPI backend with PostgreSQL as its persistence layer.

Backend services handle research, AI inference, case operations, and document generation. Model and embedding requests pass through a central gateway that manages provider execution, resource limits, and instrumentation.

Case records and official documents are protected by relational constraints, transaction boundaries, case-level locking, and idempotent save operations. File operations associated with database writes include transaction-aware cleanup.

See [Architecture](docs/ARCHITECTURE.md) for component relationships, data models, and execution flows.

## Technology Stack

| Area | Technologies |
|---|---|
| Frontend | React, TypeScript, Vite |
| Routing and server state | React Router, TanStack Query |
| Backend | Python, FastAPI, Pydantic |
| Database | PostgreSQL, pgvector |
| Database access | SQLAlchemy, psycopg |
| Schema migrations | Alembic |
| AI | OpenAI API |
| Document processing | pypdf, Pillow |
| Document rendering | Jinja2, WeasyPrint |
| Testing | pytest, Vitest, Testing Library, Playwright |
| Containerization | Docker, Docker Compose |

## Testing

Backend testing covers service behavior, API contracts, retrieval, citation validation, case workflows, and document generation.

PostgreSQL integration tests exercise concurrent writes, version allocation, database constraints, and transaction recovery. Frontend testing covers user interactions, navigation, document workflows, and server-state synchronization.

Development and testing use synthetic case data and fictional employee information.

## Development Status

LRIS is under active development. The core case management platform, research engine, conversational services, and document workflows are implemented. Production identity management, cloud infrastructure, and operational controls are planned.

### Platform Foundation

| Milestone | Status |
|---|---|
| Case interaction contracts | Implemented |
| Case conversations and analysis | Implemented |
| Evidence and asset management | Implemented |
| Case Memory and lifecycle management | Implemented |
| Official forms and contractual knowledge base | Implemented |
| Interactive steward workspace | Implemented |
| Retrieval modernization and AI evaluation | Ongoing |
| Engineering reliability and data integrity | Ongoing |

### Roadmap

| Milestone | Scope |
|---|---|
| Unified Assistant | Shared conversational context, multiple conversations, integrated case workspaces, and persistent investigation history |
| AI Evaluation | Retrieval benchmarks, response evaluation, model and prompt regression testing, automated verification, and execution tracing |
| Retrieval and Document Intelligence | Hybrid search, graph-assisted retrieval, document extraction, evidence provenance, temporal applicability, and contradiction reasoning |
| Agentic AI | Bounded investigation workflows, typed tools, context engineering, durable execution, cancellation, and specialist agent evaluation |
| Security and Data Governance | Invitation-only identity management, authentication, case-level authorization, employee data protection, auditing, and threat modeling |
| Cloud Infrastructure | AWS container workloads, managed PostgreSQL, object storage, private networking, and Terraform |
| DevSecOps and LLMOps | CI/CD, security scanning, software supply chain controls, continuous AI evaluation, and production observability |
| Production Operations | Performance testing, service-level objectives, capacity planning, backup and recovery, cost management, and production deployment |

### Planned Infrastructure

| Service | Intended Use |
|---|---|
| Amazon ECS | Container orchestration |
| Amazon ECR | Container image registry |
| Amazon RDS | Managed PostgreSQL and pgvector |
| Amazon S3 | Document and evidence storage |
| Amazon VPC | Network infrastructure |
| AWS IAM | Infrastructure and workload permissions |
| AWS KMS | Encryption key management |
| AWS Secrets Manager | Credential management |
| Amazon CloudWatch | Logs, metrics, and operational monitoring |
| Terraform | Infrastructure as code |
| GitHub Actions | Build, test, and deployment automation |
| OpenTelemetry | Application and AI execution telemetry |

The target environment is a restricted-access, cloud-hosted platform for authorized NPMHU personnel.

---

Copyright © 2026 Tristan Lollar. All rights reserved.
