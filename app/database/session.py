from threading import Lock

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from app.settings import Settings, get_settings


class Base(DeclarativeBase):
    pass


def create_db_engine(settings: Settings | None = None):
    """Construct a SQLAlchemy engine from already-initialized Settings."""

    settings = settings or get_settings()
    kwargs: dict = {"pool_pre_ping": settings.db_pool_pre_ping}
    if settings.is_postgresql:
        kwargs.update(
            pool_size=settings.db_pool_size,
            max_overflow=settings.db_max_overflow,
            pool_timeout=settings.db_pool_timeout,
            pool_recycle=settings.db_pool_recycle,
        )
    return create_engine(settings.database_url, **kwargs)


_engine_lock = Lock()
_engine: Engine | None = None


def get_engine() -> Engine:
    """Return the real application engine, constructing it on first use."""
    global _engine

    if _engine is None:
        with _engine_lock:
            if _engine is None:
                _engine = create_db_engine()

    return _engine


class _LazySessionMaker(sessionmaker):
    """Keep SessionLocal() compatible without constructing an eager engine."""

    def __call__(self, **local_kw):
        if "bind" not in local_kw and self.kw.get("bind") is None:
            local_kw["bind"] = get_engine()

        return super().__call__(**local_kw)


SessionLocal = _LazySessionMaker(
    autoflush=False,
    autocommit=False,
)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
