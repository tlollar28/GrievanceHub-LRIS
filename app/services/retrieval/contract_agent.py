"""Contract and contract-related evidence retriever."""

from sqlalchemy import and_, or_

from app.database.models import SourceDocument
from app.services.retrieval.base_agent import SqlVectorRetrievalAgent
from app.services.retrieval.models import AgentIdentity


CONTRACT_SOURCE_TYPES = frozenset(
    {
        "CIM",
        "CONTRACT",
        "ELM",
        "LMOU",
    }
)

CONTRACT_EVIDENCE_ROLES = {
    "CIM": "contract_interpretation",
    "CONTRACT": "contract_controlling",
    "ELM": "employment_labor_rule",
    "LMOU": "local_contract_provision",
}


class ContractAgent(SqlVectorRetrievalAgent):
    """Retrieve authoritative or contract-related evidence only.

    Pending rows are normally ineligible. The legacy contract-index exception
    requires a current contract-domain document with a source SHA and no
    processed SHA or processing error. SQL also enforces chunk embedding
    compatibility and nonempty text.
    """

    identity = AgentIdentity(
        name="ContractAgent",
        domain="contract",
        supported_source_types=CONTRACT_SOURCE_TYPES,
    )

    @property
    def default_evidence_role(self) -> str:
        return "contract_related_evidence"

    def evidence_role_for(self, source_type: str) -> str:
        return CONTRACT_EVIDENCE_ROLES.get(
            source_type,
            self.default_evidence_role,
        )

    def processing_predicate(self):
        from app.services.source_eligibility import processing_predicate
        return processing_predicate()
