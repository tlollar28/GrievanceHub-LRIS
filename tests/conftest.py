import json
from pathlib import Path
from types import SimpleNamespace

import pytest


FIXTURES_DIR = Path(__file__).parent / "fixtures"


class MockSourceDocument:
    def __init__(self, name="NPMHU CIM v6", source_type="CIM"):
        self.name = name
        self.source_type = source_type


class MockSourceChunk:
    def __init__(self, text, chunk_index=0, page_number=1, source_type="CIM"):
        self.text = text
        self.chunk_index = chunk_index
        self.page_number = page_number
        self.source_document_id = 1
        self.source_document = MockSourceDocument(source_type=source_type)
        self.retrieval_metadata = {}


@pytest.fixture
def load_fixture():
    def _load(relative_path: str) -> dict:
        path = FIXTURES_DIR / relative_path
        return json.loads(path.read_text(encoding="utf-8"))

    return _load


@pytest.fixture
def annual_leave_fixture(load_fixture):
    return load_fixture("analysis/annual_leave_cancellation_analysis.json")


@pytest.fixture
def schedule_change_fixture(load_fixture):
    return load_fixture("analysis/schedule_change_analysis.json")


@pytest.fixture
def mock_chunk_factory():
    def _factory(text, chunk_index=0, page_number=1, source_type="CIM"):
        return MockSourceChunk(
            text=text,
            chunk_index=chunk_index,
            page_number=page_number,
            source_type=source_type,
        )

    return _factory


@pytest.fixture(autouse=True)
def _reset_ai_gateway_after_test():
    yield
    from app.services.ai_model_gateway import reset_ai_gateway

    reset_ai_gateway()

def pytest_configure(config):
    """Restrict PostgreSQL targets; set a test OpenAI key unless live networking is approved."""
    import os

    import db_isolation

    raw_url = os.environ.get("TEST_DATABASE_URL")
    expected = None
    if raw_url is not None:
        try:
            expected = db_isolation.validate_test_database_url(raw_url)
        except ValueError as exc:
            raise pytest.UsageError(str(exc)) from exc
        # Set before test modules import the application's session engine.
        os.environ["DATABASE_URL"] = raw_url

    # Without TEST_DATABASE_URL every PostgreSQL connection is refused, so a
    # developer's .env DATABASE_URL can never be reached from a test run.
    db_isolation.install_sqlalchemy_guard(expected)
    db_isolation.install_psycopg_guard(expected)

    if os.environ.get("GH_TEST_ALLOW_LIVE_NETWORK") != "1":
        # Settings load .env without overriding the process environment, so a
        # real provider key from .env never reaches code under test.
        os.environ["OPENAI_API_KEY"] = db_isolation.TEST_OPENAI_API_KEY

@pytest.fixture(scope="session")
def migrated_postgres_engine():
    """Use an independently pinned, already provisioned database at the sole head."""
    import os

    from alembic.config import Config
    from alembic.script import ScriptDirectory
    from sqlalchemy import event, text
    from sqlalchemy.exc import DBAPIError

    import db_isolation
    from app.database.session import get_engine

    raw_url = os.environ.get("TEST_DATABASE_URL")
    if not raw_url:
        pytest.skip("TEST_DATABASE_URL is required for PostgreSQL tests.")

    expected, pin = db_isolation.approved_postgres_target(raw_url)
    engine = get_engine()
    if engine.url != expected:
        raise db_isolation.DatabaseIsolationError("Application engine differs from TEST_DATABASE_URL.")

    root = Path(__file__).resolve().parent.parent

    # Loading alembic.ini reconfigures process-wide logging and can
    # remove pytest's log-capture handlers. Configure Alembic directly.
    config = Config()
    config.set_main_option("script_location", str(root / "alembic"))
    heads = ScriptDirectory.from_config(config).get_heads()

    def verify(dbapi_connection, _record):
        db_isolation.verify_connection_identity(dbapi_connection, expected, pin)

    event.listen(engine, "connect", verify)
    engine.dispose()  # discard connections created before the identity listener
    try:
        with engine.connect() as connection:
            if connection.scalar(text("select current_schema()")) != "public":
                raise db_isolation.DatabaseIsolationError("Expected public as the active schema.")
            try:
                revisions = connection.scalars(text("select version_num from public.alembic_version")).all()
            except DBAPIError as exc:
                raise db_isolation.DatabaseIsolationError("Cannot read public.alembic_version.") from exc
            if len(heads) != 1 or revisions != heads:
                raise db_isolation.DatabaseIsolationError(f"Expected Alembic heads {heads}, found {revisions}.")
        yield engine
    finally:
        event.remove(engine, "connect", verify)


@pytest.fixture
def postgres_transaction_session(migrated_postgres_engine):
    """Keep test commits inside an outer transaction that is rolled back."""
    from sqlalchemy.orm import Session

    connection = migrated_postgres_engine.connect()
    outer_transaction = connection.begin()

    session = Session(
        bind=connection,
        autoflush=False,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )

    try:
        yield session
    finally:
        try:
            session.close()
        finally:
            try:
                if outer_transaction.is_active:
                    outer_transaction.rollback()
            finally:
                connection.close()

def _weasyprint_native_error() -> str | None:
    try:
        import weasyprint  # noqa: F401  (loads Pango/GTK through cffi)
    except (ImportError, OSError) as exc:
        return f"{type(exc).__name__}: {exc}"
    return None


def pytest_collection_modifyitems(config, items):
    """Require explicit approval before tests can enable external networking."""
    import os
    import pytest

    import db_isolation

    approved = os.environ.get("GH_TEST_ALLOW_LIVE_NETWORK") == "1"

    # The migration round trip rewrites the shared test schema: it runs only when
    # explicitly authorized, as the sole selection, and never under parallel workers.
    roundtrip_items = [item for item in items if item.get_closest_marker("migration_roundtrip")]
    if roundtrip_items:
        if os.environ.get(db_isolation.MIGRATION_ROUNDTRIP_OPT_IN_ENV) != "1":
            for item in roundtrip_items:
                item.add_marker(pytest.mark.skip(
                    reason=f"Migration round trip requires {db_isolation.MIGRATION_ROUNDTRIP_OPT_IN_ENV}=1"
                ))
        elif len(roundtrip_items) != len(items) or os.environ.get("PYTEST_XDIST_WORKER"):
            raise pytest.UsageError(
                "The migration round trip must run alone and serially; "
                "select only tests/test_migration_round_trip.py."
            )

    # Report missing PDF native libraries as an explicit environment skip rather
    # than as product failures; where the libraries load, these tests run.
    pdf_items = [item for item in items if item.get_closest_marker("pdf_native")]
    if pdf_items:
        pdf_error = _weasyprint_native_error()
        if pdf_error is not None:
            for item in pdf_items:
                item.add_marker(pytest.mark.skip(
                    reason=f"WeasyPrint native libraries unavailable: {pdf_error}"
                ))

    for item in items:
        is_live = item.get_closest_marker("live") is not None

        if not is_live:
            if (
                item.get_closest_marker("enable_socket") is not None
                or item.get_closest_marker("allow_hosts") is not None
                or "socket_enabled" in item.fixturenames
            ):
                raise pytest.UsageError(
                    f"{item.nodeid}: network exception requires the live marker"
                )
            continue

        if approved:
            item.add_marker(pytest.mark.enable_socket)
        else:
            item.add_marker(pytest.mark.skip(
                reason="Live networking requires GH_TEST_ALLOW_LIVE_NETWORK=1"
            ))


@pytest.fixture
def synthetic_report_pdf():
    from io import BytesIO
    from pypdf import PdfWriter

    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    stream = BytesIO()
    writer.write(stream)
    return stream.getvalue()
