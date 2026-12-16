from app.services.citation_validator import CitationValidator


def test_ungrounded_quotes_fail_validation(mock_chunk_factory):
    chunk = mock_chunk_factory(
        "Employees who have annual leave approved are entitled to such annual leave."
    )

    ranked_authorities = [
        {
            "document_name": "NPMHU CIM v6",
            "document_type": "CIM",
            "page": 137,
            "chunk_index": 242,
            "chunk": chunk,
        }
    ]

    report = {
        "key_contract_violations": [
            {
                "direct_quote": "This quote does not exist in the source.",
                "citation": {
                    "document_name": "NPMHU CIM v6",
                    "page": 137,
                    "chunk": 242,
                },
            }
        ],
        "union_supporting_authority": [],
        "management_limiting_authority": [],
    }

    evidence_items = [
        {
            "direct_quote": "Also not in the source at all.",
            "document_name": "NPMHU CIM v6",
            "page": 137,
            "chunk": 242,
        }
    ]

    validated = CitationValidator.validate_report(
        report=report,
        evidence_items=evidence_items,
        ranked_authorities=ranked_authorities,
    )

    assert validated["citation_validation"]["status"] == "Needs Review"
    assert len(validated["citation_validation"]["notes"]) >= 1


def test_grounded_quotes_pass_validation(mock_chunk_factory):
    chunk = mock_chunk_factory(
        "Employees who have annual leave approved are entitled to such annual leave."
    )

    ranked_authorities = [
        {
            "document_name": "NPMHU CIM v6",
            "document_type": "CIM",
            "page": 137,
            "chunk_index": 242,
            "chunk": chunk,
        }
    ]

    quote = "annual leave approved are entitled to such annual leave"

    report = {
        "key_contract_violations": [
            {
                "direct_quote": quote,
                "citation": {
                    "document_name": "NPMHU CIM v6",
                    "page": 137,
                    "chunk": 242,
                },
            }
        ],
        "union_supporting_authority": [],
        "management_limiting_authority": [],
    }

    evidence_items = [
        {
            "direct_quote": quote,
            "document_name": "NPMHU CIM v6",
            "page": 137,
            "chunk": 242,
        }
    ]

    validated = CitationValidator.validate_report(
        report=report,
        evidence_items=evidence_items,
        ranked_authorities=ranked_authorities,
    )

    assert validated["citation_validation"]["status"] == "Passed"


def test_missing_evidence_source_fails_closed():
    report = {"key_contract_violations": []}
    evidence = [{
        "document_name": "Nonexistent authority",
        "page": 9,
        "chunk": 2,
        "direct_quote": "A quote from an absent source.",
    }]

    validation = CitationValidator.validate_report(
        report, evidence, ranked_authorities=[]
    )["citation_validation"]

    assert validation["status"] == "Needs Review"
    assert "citation_unknown_source" in validation["failure_classes"]


def test_missing_report_source_fails_even_with_valid_evidence(mock_chunk_factory):
    text = "An employee is entitled to approved annual leave."
    authority = {
        "document_name": "Contract A", "page": 3, "chunk_index": 7,
        "chunk": mock_chunk_factory(text),
    }
    evidence = [{
        "document_name": "Contract A", "page": 3, "chunk": 7,
        "direct_quote": "approved annual leave",
    }]
    report = {"key_contract_violations": [{
        "direct_quote": "approved annual leave",
        "citation": {"document_name": "Invented contract", "page": 3, "chunk": 7},
    }]}

    validation = CitationValidator.validate_report(
        report, evidence, ranked_authorities=[authority]
    )["citation_validation"]

    assert validation["status"] == "Needs Review"
    assert "citation_unknown_source" in validation["failure_classes"]


def test_citation_must_match_all_provided_identity_fields(mock_chunk_factory):
    text = "Management must furnish relevant documents upon request."
    chunk = mock_chunk_factory(text)
    chunk.id = 72
    authority = {
        "document_name": "Contract A", "page": 3, "chunk_index": 7,
        "source_id": "contract-2026",
        "source_document_id": 11, "source_chunk_id": 72, "chunk": chunk,
    }
    base = {
        "document_name": "Contract A", "page": 3, "chunk": 7,
        "source_id": "contract-2026",
        "source_document_id": 11, "source_chunk_id": 72,
        "direct_quote": "furnish relevant documents",
    }

    for changed in (
        {"document_name": "Contract B"},
        {"page": 4},
        {"chunk": 8},
        {"source_id": "unrelated-source"},
        {"source_document_id": 12},
        {"source_chunk_id": 73},
    ):
        evidence = [{**base, **changed}]
        validation = CitationValidator.validate_report(
            {"key_contract_violations": []}, evidence, [authority]
        )["citation_validation"]
        assert validation["status"] == "Needs Review", changed
        assert "citation_unknown_source" in validation["failure_classes"]

    valid = CitationValidator.validate_report(
        {"key_contract_violations": []}, [base], [authority]
    )["citation_validation"]
    assert valid["status"] == "Passed"


def test_long_quote_with_valid_prefix_and_forged_suffix_is_rejected(mock_chunk_factory):
    text = "Employees who have annual leave approved are entitled to such annual leave."
    authority = {
        "document_name": "Contract A", "page": 3, "chunk_index": 7,
        "chunk": mock_chunk_factory(text),
    }
    fabricated_quote = text + " The contract guarantees a cash bonus."
    assert len(fabricated_quote) > 40

    validation = CitationValidator.validate_report(
        {"key_contract_violations": []},
        [{"document_name": "Contract A", "page": 3, "chunk": 7,
          "direct_quote": fabricated_quote}],
        [authority],
    )["citation_validation"]

    assert validation["status"] == "Needs Review"
    assert "citation_quote_mismatch" in validation["failure_classes"]


def test_missing_report_authority_quote_fails_closed(mock_chunk_factory):
    authority = {
        "document_name": "Contract A", "page": 3, "chunk_index": 7,
        "chunk": mock_chunk_factory("Relevant contract language"),
    }
    report = {"union_supporting_authority": [{
        "direct_quote": "",
        "citation": {"document_name": "Contract A", "page": 3, "chunk": 7},
    }]}
    evidence = [{
        "document_name": "Contract A", "page": 3, "chunk": 7,
        "direct_quote": "Relevant contract language",
    }]
    validation = CitationValidator.validate_report(report, evidence, [authority])[
        "citation_validation"
    ]

    assert validation["status"] == "Needs Review"
    assert "citation_missing" in validation["failure_classes"]
