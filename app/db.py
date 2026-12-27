import os
from collections.abc import Iterator
from pathlib import Path

from sqlalchemy import create_engine, event, select, update
from sqlalchemy.engine import make_url
from sqlalchemy.orm import DeclarativeBase, Session
from sqlalchemy.pool import NullPool


class Base(DeclarativeBase):
    pass


def _build_engine():
    configured_url = os.environ.get("DATABASE_URL")
    on_vercel = os.environ.get("VERCEL") == "1"
    if configured_url:
        # Hosted connection strings often omit the SQLAlchemy driver name.
        url = make_url(configured_url)
        if url.drivername in {"postgres", "postgresql"}:
            url = url.set(drivername="postgresql+psycopg")
    else:
        if on_vercel:
            raise RuntimeError(
                "Set DATABASE_URL for the Vercel environment before deploying Twiggy."
            )
        data_dir = Path.cwd() / ".data"
        data_dir.mkdir(exist_ok=True)
        url = make_url(f"sqlite:///{(data_dir / 'twiggy.db').as_posix()}")

    sqlite = url.get_backend_name() == "sqlite"
    transaction_pooler = (
        url.get_backend_name() == "postgresql"
        and (url.host or "").endswith(".pooler.supabase.com")
        and url.port == 6543
    )
    if sqlite:
        options = {"check_same_thread": False, "timeout": 10}
    elif transaction_pooler:
        # Supavisor assigns a server connection for each transaction.
        options = {"prepare_threshold": None}
    else:
        options = {}
    pool_options = {"poolclass": NullPool} if on_vercel and not sqlite else {"pool_pre_ping": True}
    engine = create_engine(url, connect_args=options, **pool_options)
    if url.get_backend_name() == "postgresql":
        schema = os.environ.get("TWIGGY_DB_SCHEMA") or ("twiggy" if on_vercel else None)
        if schema:
            engine.update_execution_options(schema_translate_map={None: schema})

    if sqlite:

        @event.listens_for(engine, "connect")
        def enable_sqlite_foreign_keys(connection, _record):
            connection.execute("PRAGMA foreign_keys=ON")

    return engine


engine = _build_engine()


def get_db() -> Iterator[Session]:
    with Session(engine, expire_on_commit=False) as session:
        yield session


def lock_user(db: Session, user_id: str) -> None:
    # Checkout and profile writers take this lock before reading mutable state.
    # SQLite serializes database writes; Postgres locks only the account row.
    from app.accounts import User

    if db.bind.dialect.name == "sqlite":
        statement = update(User).where(User.id == user_id).values(id=User.id)
    else:
        statement = select(User.id).where(User.id == user_id).with_for_update()
    db.execute(statement)
