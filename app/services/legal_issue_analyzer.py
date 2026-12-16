from app.services.dispute_frame import normalize_dispute_frame
from app.services.issue_research_plan import ISSUE_LIST_FIELDS, build_search_queries

from app.services.ai_model_gateway import StructuredOutputError, get_ai_gateway


class LegalIssueAnalyzer:
    """
    Breaks a steward's question into neutral research issues before retrieval.

    This service does not decide the grievance, invent contract provisions,
    or recommend a final remedy. It only creates broad, concept-based search
    queries for the sources GrievanceHub currently supports.
    """

    ALLOWED_SOURCE_TYPES = {
        "CONTRACT",
        "ELM",
        "CIM",
        "LMOU",
        "SUPERVISOR_MANUAL",
    }

    ISSUE_LIST_FIELDS = ISSUE_LIST_FIELDS
    # Preserve the established public callable; planning has no provider dependency.
    build_search_queries = staticmethod(build_search_queries)

    @staticmethod
    def invalidate_cache():
        """No-op retained for scripts that previously cleared the unsafe cache."""
        return


    @staticmethod
    def _empty_analysis(question: str) -> dict:
        return {
            "primary_issue": question,
            "issue_categories": [],
            "legal_issues": [],
            "facts_needed": [],
            "possible_sources": [
                "CONTRACT",
                "ELM",
                "CIM",
                "LMOU",
            ],
            "remedial_issues": [],
            "timeline_issues": [],
            "information_rights_issues": [],
            "local_agreement_issues": [],
            "management_duty_issues": [],
            "dispute_frame": {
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
            },
        }

    @staticmethod
    def _normalize_string_list(value) -> list[str]:
        if not isinstance(value, list):
            return []

        normalized = []
        seen = set()

        for item in value:
            cleaned = str(item or "").strip()
            lowered = cleaned.lower()

            if cleaned and lowered not in seen:
                normalized.append(cleaned)
                seen.add(lowered)

        return normalized


    @staticmethod
    def _normalize_issue_list(value, field_name: str = "issue") -> list[dict]:
        if not isinstance(value, list):
            return []

        normalized = []

        for index, item in enumerate(value):
            if not isinstance(item, dict):
                continue

            issue = str(item.get("issue") or "").strip()
            why_it_matters = str(
                item.get("why_it_matters") or ""
            ).strip()

            issue_id = str(item.get("issue_id") or "").strip()
            if not issue_id:
                issue_id = f"{field_name}_{index + 1}"

            raw_queries = item.get("search_queries", [])

            if not isinstance(raw_queries, list):
                raw_queries = []

            search_queries = []
            seen_queries = set()

            for query in raw_queries:
                cleaned = str(query or "").strip()
                lowered = cleaned.lower()

                if cleaned and lowered not in seen_queries:
                    search_queries.append(cleaned)
                    seen_queries.add(lowered)

            legal_synonyms = LegalIssueAnalyzer._normalize_string_list(
                item.get("legal_synonyms", [])
            )

            if issue:
                normalized.append(
                    {
                        "issue_id": issue_id,
                        "issue": issue,
                        "why_it_matters": why_it_matters,
                        "search_queries": search_queries,
                        "legal_synonyms": legal_synonyms,
                    }
                )

        return normalized

    @staticmethod
    def _normalize_sources(value) -> list[str]:
        if not isinstance(value, list):
            return [
                "CONTRACT",
                "ELM",
                "CIM",
                "LMOU",
            ]

        normalized = []

        for item in value:
            source_type = str(item or "").strip().upper()

            if (
                source_type in LegalIssueAnalyzer.ALLOWED_SOURCE_TYPES
                and source_type not in normalized
            ):
                normalized.append(source_type)

        if normalized:
            return normalized

        return [
            "CONTRACT",
            "ELM",
            "CIM",
            "LMOU",
        ]

    @staticmethod
    def _normalize_analysis(
        question: str,
        analysis: dict,
    ) -> dict:
        normalized = LegalIssueAnalyzer._empty_analysis(
            question
        )

        primary_issue = str(
            analysis.get("primary_issue") or question
        ).strip()

        normalized["primary_issue"] = (
            primary_issue if primary_issue else question
        )

        normalized["issue_categories"] = (
            LegalIssueAnalyzer._normalize_string_list(
                analysis.get("issue_categories", [])
            )
        )

        normalized["facts_needed"] = (
            LegalIssueAnalyzer._normalize_string_list(
                analysis.get("facts_needed", [])
            )
        )

        normalized["possible_sources"] = (
            LegalIssueAnalyzer._normalize_sources(
                analysis.get("possible_sources", [])
            )
        )

        normalized["dispute_frame"] = (
            normalize_dispute_frame(
                analysis.get("dispute_frame", {})
            )
        )

        from app.services.issue_discovery import (
            named_provision_numbers,
            sanitize_research_queries,
        )
        from app.services.named_authority import extract_named_provisions

        allowed_numbers = named_provision_numbers(extract_named_provisions(question))
        for field in LegalIssueAnalyzer.ISSUE_LIST_FIELDS:
            normalized[field] = (
                LegalIssueAnalyzer._normalize_issue_list(
                    analysis.get(field, []),
                    field_name=field,
                )
            )
            for item in normalized[field]:
                item["search_queries"] = sanitize_research_queries(
                    item.get("search_queries") or [],
                    allowed_numbers,
                )

        return normalized

    @staticmethod
    def analyze(
        question: str,
        known_facts=None,
        *,
        gateway=None,
    ) -> dict:
        from app.services.case_facts import CanonicalCaseFacts

        cleaned_question = str(question or "").strip()
        fact_bag = CanonicalCaseFacts.from_any(known_facts)
        normalized_facts = fact_bag.to_label_list()

        if not cleaned_question:
            empty = LegalIssueAnalyzer._empty_analysis("")
            if normalized_facts:
                empty["known_facts"] = normalized_facts
            return empty

        fallback = LegalIssueAnalyzer._empty_analysis(
            cleaned_question
        )

        known_facts_block = ""
        if normalized_facts:
            known_facts_block = (
                "\nKnown facts supplied by the steward (treat as stated, "
                "not verified contract language):\n"
                + "\n".join(f"- {fact}" for fact in normalized_facts)
            )

        messages = [
            {
                "role": "system",
                "content": (
                    "You are a USPS/NPMHU grievance research issue analyzer. "
                    "Your only job is to identify the issues that should be researched "
                    "before an answer is written. Do not decide whether the grievance "
                    "will succeed. Do not decide who is correct. Do not state that a "
                    "contractual right, violation, obligation, deadline, or remedy "
                    "definitely exists before sources are retrieved. Do not invent facts, "
                    "article numbers, section numbers, manual provisions, cases, source "
                    "names, or remedies. Phrase why_it_matters neutrally as something "
                    "that should be verified. Search queries must be concept-based. "
                    "The only source labels allowed are CONTRACT, ELM, CIM, LMOU, "
                    "and SUPERVISOR_MANUAL. SUPERVISOR_MANUAL is management-duty "
                    "guidance, not National Agreement language. Do not mention MRS, "
                    "JCAM, Step 4 settlements, arbitration cases, union bylaws, or "
                    "any other unavailable source. Return valid JSON only."
                ),
            },
            {
                "role": "user",
                "content": f"""
Question:
{cleaned_question}
{known_facts_block}

Return JSON exactly in this structure:

{{
  "primary_issue": "Neutral description of the main issue",
  "issue_categories": [
    "discipline",
    "overtime"
  ],
  "dispute_frame": {{
    "summary": "Neutral one-sentence dispute frame",
    "management_actions": [
      "Neutral management action described in the question"
    ],
    "employee_actions": [
      "Neutral employee action described in the question"
    ],
    "union_concerns": [
      "Neutral union concern to verify"
    ],
    "information_sought": [
      "Records or information the steward may need"
    ],
    "actor": "management",
    "action": "Neutral action described in the question",
    "object": "",
    "direction": "",
    "installation": "",
    "employee_status": ""
  }},
  "legal_issues": [
    {{
      "issue_id": "legal_1",
      "issue": "Neutral issue to research",
      "why_it_matters": "What must be verified and why it could matter",
      "search_queries": [
        "concept-based search phrase",
        "related contractual concept"
      ],
      "legal_synonyms": [
        "alternate neutral phrase"
      ]
    }}
  ],
  "facts_needed": [
    "Specific missing fact needed for a reliable answer"
  ],
  "possible_sources": [
    "CONTRACT",
    "ELM",
    "CIM",
    "LMOU",
    "SUPERVISOR_MANUAL"
  ],
  "remedial_issues": [
    {{
      "issue_id": "remedy_1",
      "issue": "Possible remedy issue to research",
      "why_it_matters": "Why this possible remedy requires source support",
      "search_queries": [
        "make whole remedy",
        "reimbursement documented loss"
      ],
      "legal_synonyms": []
    }}
  ],
  "timeline_issues": [
    {{
      "issue_id": "timeline_1",
      "issue": "Possible deadline or timing issue",
      "why_it_matters": "Which deadline must be verified",
      "search_queries": [
        "grievance filing time limit",
        "response deadline grievance"
      ],
      "legal_synonyms": []
    }}
  ],
  "information_rights_issues": [
    {{
      "issue_id": "information_1",
      "issue": "Possible information or records issue",
      "why_it_matters": "Why access to records may matter",
      "search_queries": [
        "union information request",
        "personnel file access"
      ],
      "legal_synonyms": []
    }}
  ],
  "local_agreement_issues": [
    {{
      "issue_id": "local_1",
      "issue": "Possible LMOU or local practice issue",
      "why_it_matters": "Why local language may need review",
      "search_queries": [
        "LMOU annual leave procedure",
        "local leave selection procedure"
      ],
      "legal_synonyms": []
    }}
  ],
  "management_duty_issues": [
    {{
      "issue_id": "management_duty_1",
      "issue": "Possible management procedure or supervisory-duty issue",
      "why_it_matters": "Why management's required procedures should be verified",
      "search_queries": [
        "supervisor investigation documentation",
        "management grievance handling procedures"
      ],
      "legal_synonyms": []
    }}
  ]
}}

Rules:
- Identify all reasonably related research issues from the facts, even when
  the steward did not name an article or section.
- Keep independent issues separate. A limitation on one issue, including
  employment-status or grievability limits, does not end research into other
  independent issues such as information rights, overtime, leave, safety,
  seniority, or management procedures.
- Include employee rights, union rights, management obligations,
  procedures, information rights, remedies, timelines, LMOU issues, and
  management-duty issues only when reasonably connected to the question.
- Emit information_rights_issues whenever the facts mention a union
  information request or unanswered records request.
- Emit management_duty_issues when the facts implicate investigation,
  documentation, grievance handling, information handling, safety duties,
  or other supervisory procedures. Those issues research SUPERVISOR_MANUAL
  as management-duty guidance, not as contract language. Do not emit
  management_duty_issues merely because an unrelated word appears.
- Do NOT emit timeline_issues unless the question raises filing deadlines,
  grievance timeliness, notice periods, or when the Union or employee
  first learned of the issue.
- Separate facts stated by the user from facts still needing confirmation.
- Do not say a rule applies until retrieved authority supports it.
- Do not say management violated anything.
- Do not say an employee is entitled to a remedy.
- Do not guess article or section numbers.
- Search queries must be concept-based legal/contractual phrases. Do not
  inject Article or section numbers unless the steward explicitly named that
  provision.
- If the steward explicitly named an article or section, include a research
  issue for that provision using the named number in search_queries, without
  asserting that it applies.
- Preserve stated employment status, including probationary or newly converted
  status, in dispute_frame.employee_status when supplied.
- Keep each search query short and useful for semantic retrieval.
- Do not include unsupported accusations such as bad faith or unfair labor
  practices unless the user's stated facts specifically raise that issue.
- Return JSON only.
""",
            },
        ]
        resolved_gateway = gateway or get_ai_gateway()
        try:
            parsed = resolved_gateway.complete_json(
                messages=messages,
                temperature=0,
            )
        except StructuredOutputError:
            parsed = fallback

        if not isinstance(parsed, dict):
            parsed = fallback

        normalized = LegalIssueAnalyzer._normalize_analysis(
            cleaned_question,
            parsed,
        )
        from app.services.issue_discovery import discover_issues, merge_into_analysis

        normalized = merge_into_analysis(
            normalized,
            discover_issues(cleaned_question, fact_bag),
        )
        if fact_bag.to_dict():
            normalized["known_facts"] = fact_bag.to_label_list()
            normalized["known_facts_structured"] = fact_bag.to_dict()
            employee_status = fact_bag.get("employment_status")
            if employee_status:
                frame = normalized.get("dispute_frame") or {}
                if not frame.get("employee_status"):
                    frame["employee_status"] = employee_status
                    normalized["dispute_frame"] = frame

        return normalized
