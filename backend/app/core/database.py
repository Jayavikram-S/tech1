"""SQLAlchemy database engine, session lifecycle, and connectivity validation."""

from collections.abc import Generator
from contextlib import contextmanager
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from fastapi import Request
from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.core.logging import get_logger

logger = get_logger("nexus.database")

_engine_cache: dict[str, Engine] = {}
_session_factory_cache: dict[str, sessionmaker[Session]] = {}


def mask_database_url(url: str) -> str:
    """Return a database URL with password credentials masked for safe logging."""
    if not url:
        return "<unconfigured>"
    try:
        parsed = urlsplit(url)
        if parsed.password:
            netloc = f"{parsed.username or ''}:***@{parsed.hostname or ''}"
            if parsed.port:
                netloc = f"{netloc}:{parsed.port}"
            return urlunsplit((parsed.scheme, netloc, parsed.path, parsed.query, parsed.fragment))
    except ValueError:
        return "<invalid-url>"
    return url


def create_db_engine(database_url: str | None = None, *, settings: Settings | None = None) -> Engine:
    """Create a configured SQLAlchemy Engine for PostgreSQL (or SQLite in tests)."""
    cfg = settings or get_settings()
    url = (database_url if database_url is not None else cfg.DATABASE_URL).strip()
    if not url:
        raise ValueError("DATABASE_URL is not configured.")

    kwargs: dict[str, Any] = {
        "echo": cfg.DB_ECHO,
        "future": True,
        "pool_pre_ping": True,
    }

    if url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}
    else:
        kwargs["pool_size"] = cfg.DB_POOL_SIZE
        kwargs["max_overflow"] = cfg.DB_MAX_OVERFLOW
        kwargs["connect_args"] = {"connect_timeout": cfg.DB_CONNECT_TIMEOUT}

    engine = create_engine(url, **kwargs)
    if url.startswith("sqlite"):
        @event.listens_for(engine, "connect")
        def _enable_sqlite_foreign_keys(dbapi_connection: Any, _connection_record: Any) -> None:
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

    return engine


def get_engine(database_url: str | None = None) -> Engine:
    """Return a cached SQLAlchemy Engine for the active or specified database URL."""
    cfg = get_settings()
    url = (database_url if database_url is not None else cfg.DATABASE_URL).strip()
    if url not in _engine_cache:
        _engine_cache[url] = create_db_engine(url, settings=cfg)
        logger.info("Initialized SQLAlchemy engine for %s", mask_database_url(url))
    return _engine_cache[url]


def get_session_factory(database_url: str | None = None) -> sessionmaker[Session]:
    """Return a cached sessionmaker bound to the active or specified Engine."""
    cfg = get_settings()
    url = (database_url if database_url is not None else cfg.DATABASE_URL).strip()
    if url not in _session_factory_cache:
        engine = get_engine(url)
        _session_factory_cache[url] = sessionmaker(
            bind=engine,
            autocommit=False,
            autoflush=False,
            expire_on_commit=False,
            class_=Session,
        )
    return _session_factory_cache[url]


def clear_database_caches() -> None:
    """Dispose cached engines and clear session factories (useful in tests)."""
    for engine in _engine_cache.values():
        engine.dispose()
    _engine_cache.clear()
    _session_factory_cache.clear()


def get_db(request: Request) -> Generator[Session, None, None]:
    """FastAPI dependency yielding a transactional database session per request."""
    app_settings = getattr(request.app.state, "settings", None)
    db_url = app_settings.DATABASE_URL if app_settings is not None else None
    session_factory = get_session_factory(db_url)
    db = session_factory()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


@contextmanager
def session_scope(database_url: str | None = None) -> Generator[Session, None, None]:
    """Context manager providing a transactional database session."""
    session_factory = get_session_factory(database_url)
    session = session_factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def validate_database_connection(
    engine: Engine | None = None,
    *,
    database_url: str | None = None,
) -> tuple[bool, str | None]:
    """Validate database connectivity with a lightweight SELECT 1 probe."""
    try:
        target_engine = engine or get_engine(database_url)
        with target_engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return True, None
    except (SQLAlchemyError, ValueError) as exc:
        logger.warning("Database connectivity check failed: %s", exc)
        return False, str(exc)
