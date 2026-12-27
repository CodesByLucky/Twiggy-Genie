"""Expand the persisted diet constraint without changing accounts or their data."""

from sqlalchemy import MetaData, inspect
from sqlalchemy.schema import CreateTable

from app.accounts import User
from app.db import engine


def upgrade_eggetarian(target=engine):
    schema = target.get_execution_options().get("schema_translate_map", {}).get(None)
    with target.connect() as connection:
        inspector = inspect(connection)
        if not inspector.has_table("users", schema=schema):
            return
        constraints = inspector.get_check_constraints("users", schema=schema)
        diet = next((c for c in constraints if c["name"] == "ck_users_diet"), None)
        if diet and "eggetarian" in diet["sqltext"]:
            return
        connection.rollback()
        if target.dialect.name == "postgresql":
            quote = connection.dialect.identifier_preparer.quote
            table = f"{quote(schema)}.users" if schema else "users"
            with connection.begin():
                connection.exec_driver_sql(f"ALTER TABLE {table} DROP CONSTRAINT ck_users_diet")
                connection.exec_driver_sql(
                    f"ALTER TABLE {table} ADD CONSTRAINT ck_users_diet "
                    "CHECK (diet IN ('veg', 'nonveg', 'jain', 'eggetarian'))"
                )
        elif target.dialect.name == "sqlite":
            # SQLite requires a table rebuild to replace a CHECK constraint.
            # Child tables keep their references to the original users table name.
            connection.exec_driver_sql("PRAGMA foreign_keys=OFF")
            connection.commit()
            try:
                connection.exec_driver_sql("BEGIN IMMEDIATE")
                replacement = User.__table__.to_metadata(MetaData(), name="users_eggetarian")
                connection.execute(CreateTable(replacement))
                columns = ", ".join(
                    connection.dialect.identifier_preparer.quote(c.name)
                    for c in User.__table__.columns
                )
                connection.exec_driver_sql(
                    f"INSERT INTO users_eggetarian ({columns}) SELECT {columns} FROM users"
                )
                connection.exec_driver_sql("DROP TABLE users")
                connection.exec_driver_sql("ALTER TABLE users_eggetarian RENAME TO users")
                if connection.exec_driver_sql("PRAGMA foreign_key_check").fetchall():
                    raise RuntimeError("Diet migration found invalid foreign keys")
                connection.commit()
            except Exception:
                connection.rollback()
                raise
            finally:
                connection.exec_driver_sql("PRAGMA foreign_keys=ON")
                connection.commit()
        else:
            raise RuntimeError("Diet migration supports PostgreSQL and SQLite")


if __name__ == "__main__":
    upgrade_eggetarian()
    print("Diet constraint is current.")
