"""Arbitration evidence retriever.

Persuasive support only. Never controlling. Never creates contractual rights.
"""

from sqlalchemy import and_, or_

from app.database.models import SourceDocument
from app.services.retrieval.base_agent import SqlVectorRetrievalAgent
from app.services.retrieval.models import AgentIdentity


class ArbitrationAgent(SqlVectorRetrievalAgent):
    """Retrieve persuasive arbitration support from completed ARBITRATION sources.

    An empty or unindexed arbitration corpus is a safe no-eligible-sources
    outcome. This agent never fabricates decisions.
    """

    identity = AgentIdentity(
        name="ArbitrationAgent",
        domain="arbitration",
        supported_source_types=frozenset({"ARBITRATION"}),
    )

    @property
    def default_evidence_role(self) -> str:
        return "persuasive_arbitration_support"

    def processing_predicate(self):
        from app.services.source_eligibility import processing_predicate
        return processing_predicate()
