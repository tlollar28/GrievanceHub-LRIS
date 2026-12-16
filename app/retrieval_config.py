"""Retrieval, ranking, and report relevance policy.

Runtime retrieval limits and embedding timeouts/retries are defined in Settings.
Compatibility names are resolved lazily to avoid initializing settings on import.
"""

from app.settings import get_settings


MIN_EMBEDDING_SIMILARITY = 0.62
MIN_COMBINED_RETRIEVAL_SCORE = 0.30
EMBEDDING_FALLBACK_THRESHOLD = 0.68
MAX_CHUNKS_TO_RANKER = 50
MIN_CHUNKS_PER_ISSUE = 2
MAX_CHUNKS_PER_ISSUE = 12


MAX_AUTHORITIES_TO_RANKER = 15
MAX_DISTINCT_REPORT_AUTHORITIES = 5
MIN_AUTHORITIES_PER_DECOMPOSED_ISSUE = 1

MIN_AUTHORITY_RELEVANCE_SCORE = 65
MIN_KEY_AUTHORITY_RELEVANCE_SCORE = 75
MIN_MANAGEMENT_LIMITING_RELEVANCE_SCORE = 50

MIN_KEYWORD_OVERLAP_FOR_SUPPORTING = 0.15
MIN_KEYWORD_OVERLAP_FOR_MANAGEMENT = 0.08
MIN_KEYWORD_OVERLAP_RECLASSIFY_BACKGROUND = 0.10

EMBEDDING_SCORE_WEIGHT = 0.60
KEYWORD_SCORE_WEIGHT = 0.40

DIRECTION_CONTRADICTION_PENALTY = 0.25
SUBSTANTIVE_RULE_BONUS = 0.08
PROCEDURAL_ONLY_PENALTY = 0.12

SOURCE_TYPE_WEIGHTS = {
    "CONTRACT": 18,
    "CIM": 16,
    "ELM": 14,
    "LMOU": 14,
    "SUPERVISOR_MANUAL": 8,
    "ARBITRATION": 6,
}

# Hierarchy ranks used only for deterministic ordering among already-admitted
# candidates. These are not similarity thresholds.
SOURCE_CONTROL_RANK = {
    "CONTRACT": 50,
    "CIM": 40,
    "ELM": 30,
    "LMOU": 30,
    "SUPERVISOR_MANUAL": 10,
    "ARBITRATION": 8,
}

BOILERPLATE_PENALTY = 50.0
DEFAULT_SOURCE_WEIGHT = 8.0

TOPIC_MISMATCH_PENALTY_THRESHOLD = 0.75

REPORT_BRAND = "GrievanceHub"
REPORT_TITLE = "GrievanceHub Analysis Report"

RESEARCH_DRAFT_NOTICE = (
    "This GrievanceHub analysis is a research draft, not legal advice. "
    "Verify all citations, facts, and procedural steps before filing or "
    "presenting a grievance."
)


# Compatibility names resolved from Settings at attribute access.
_RUNTIME_FIELDS = {
    'LEGACY_MAX_BACKFILL_QUERIES': ('retrieval', 'legacy_max_backfill_queries'),
    'LEGACY_MAX_DECOMPOSED_ISSUES': ('retrieval', 'legacy_max_decomposed_issues'),
    'LEGACY_MAX_GLOBAL_EXPANDED_QUERIES': ('retrieval', 'legacy_max_global_expanded_queries'),
    'LEGACY_MAX_LIMIT_PER_SOURCE': ('retrieval', 'legacy_max_limit_per_source'),
    'LEGACY_MAX_PROVIDER_CALLS': ('retrieval', 'legacy_max_provider_calls'),
    'LEGACY_MAX_QUERIES_PER_ISSUE': ('retrieval', 'legacy_max_queries_per_issue'),
    'LEGACY_MAX_TOTAL_CANDIDATE_CHUNKS': ('retrieval', 'legacy_max_total_candidate_chunks'),
    'LEGACY_MAX_TOTAL_EMBEDDING_CALLS': ('retrieval', 'legacy_max_total_embedding_calls'),
    'RETRIEVAL_DEFAULT_CANDIDATE_LIMIT': ('retrieval', 'default_candidate_limit'),
    'RETRIEVAL_DEFAULT_PER_AGENT_RESULT_LIMIT': ('retrieval', 'default_per_agent_result_limit'),
    'RETRIEVAL_DEFAULT_PER_SOURCE_RESULT_LIMIT': ('retrieval', 'default_per_source_result_limit'),
    'RETRIEVAL_DEFAULT_TOTAL_RESULT_LIMIT': ('retrieval', 'default_total_result_limit'),
    'RETRIEVAL_EMBEDDING_MAX_RETRIES': ('settings', 'embedding_max_retries'),
    'RETRIEVAL_EMBEDDING_TIMEOUT_SECONDS': ('settings', 'embedding_timeout_seconds'),
    'RETRIEVAL_ENABLED_AGENTS': ('retrieval', 'enabled_agents'),
    'RETRIEVAL_MAX_CANDIDATE_LIMIT': ('retrieval', 'max_candidate_limit'),
    'RETRIEVAL_MAX_CHUNK_TEXT_CHARS': ('retrieval', 'max_chunk_text_chars'),
    'RETRIEVAL_MAX_PER_AGENT_RESULT_LIMIT': ('retrieval', 'max_per_agent_result_limit'),
    'RETRIEVAL_MAX_PER_SOURCE_RESULT_LIMIT': ('retrieval', 'max_per_source_result_limit'),
    'RETRIEVAL_MAX_QUERY_CHARS': ('retrieval', 'max_query_chars'),
    'RETRIEVAL_MAX_RESPONSE_TEXT_CHARS': ('retrieval', 'max_response_text_chars'),
    'RETRIEVAL_MAX_SOURCE_DOMAINS': ('retrieval', 'max_source_domains'),
    'RETRIEVAL_MAX_SOURCE_FILTERS': ('retrieval', 'max_source_filters'),
    'RETRIEVAL_MAX_TOTAL_RESULT_LIMIT': ('retrieval', 'max_total_result_limit'),
    'RETRIEVAL_MIN_CANDIDATE_SIMILARITY': ('retrieval', 'min_candidate_similarity'),
}


def __getattr__(name: str):
    """Resolve legacy named configuration access at runtime."""
    field = _RUNTIME_FIELDS.get(name)
    if field is None:
        raise AttributeError(name)

    owner, attribute = field
    settings = get_settings()
    source = settings.retrieval if owner == "retrieval" else settings
    return getattr(source, attribute)
