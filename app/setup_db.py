from pathlib import Path

from sqlalchemy.orm import Session
from sqlalchemy.schema import CreateSchema

from app import accounts, checkout, genie  # noqa: F401  # Register ORM models before creating tables.
from app.catalogue import seed_catalogue
from app.db import Base, engine

DATA_DIR = Path(__file__).resolve().parents[1] / "twiggy_genie_v1"


def initialize_database() -> None:
    from app.migrate import upgrade_eggetarian

    upgrade_eggetarian(engine)
    with engine.begin() as connection:
        schema = engine.get_execution_options().get("schema_translate_map", {}).get(None)
        if schema:
            connection.execute(CreateSchema(schema, if_not_exists=True))
        Base.metadata.create_all(connection)
        with Session(connection) as db:
            seed_catalogue(db, DATA_DIR)
            db.flush()


if __name__ == "__main__":
    initialize_database()
