import test_commerce
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session
from sqlalchemy.schema import CreateTable
from test_commerce import create_user

from app import accounts, catalogue, db
from app.migrate import upgrade_eggetarian

client = test_commerce.client


def test_eggetarian_search_add_preview_and_egg_allergy(client):
    owner, _ = create_user(client, diet="eggetarian", default_budget=2000)
    dishes = client.get("/api/dishes?limit=100", headers=owner).json()
    assert dishes and all(d["veg_type"] in {"veg", "egg"} for d in dishes)
    egg = next(d for d in dishes if d["veg_type"] == "egg")
    with Session(db.engine) as session:
        meat = session.scalar(select(catalogue.Dish).where(catalogue.Dish.veg_type == "nonveg"))
        meat_id = meat.id
    assert (
        client.put(f"/api/cart/items/{meat_id}", headers=owner, json={"quantity": 1}).status_code
        == 409
    )
    assert (
        client.put(f"/api/cart/items/{egg['id']}", headers=owner, json={"quantity": 1}).status_code
        == 200
    )
    assert client.post("/api/orders/preview", headers=owner, json={}).status_code == 200
    # Changing the profile revalidates a cart at checkout.
    profile = client.get("/api/profile", headers=owner).json()
    payload = {
        k: profile[k]
        for k in ("city", "address", "lat", "lng", "diet", "allergens", "default_budget")
    }
    payload["allergens"] = ["egg"]
    assert client.put("/api/profile", headers=owner, json=payload).status_code == 200
    assert client.post("/api/orders/preview", headers=owner, json={}).status_code == 409
    assert all(
        d["veg_type"] == "veg" for d in client.get("/api/dishes?limit=100", headers=owner).json()
    )


def test_diet_migration_preserves_existing_users_and_sessions(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    ddl = str(CreateTable(accounts.User.__table__).compile(engine)).replace(
        "'jain', 'eggetarian'", "'jain'"
    )
    with engine.begin() as connection:
        connection.exec_driver_sql(ddl)
        db.Base.metadata.create_all(connection)
        connection.execute(
            text(
                "INSERT INTO users (id,email,password_hash,diet,allergens,profile_revision) "
                "VALUES ('old','old@example.com','test','veg','[]',0)"
            )
        )
        connection.execute(
            text(
                "INSERT INTO auth_sessions (token_hash,user_id,expires_at) "
                "VALUES ('test','old',9999999999)"
            )
        )
    upgrade_eggetarian(engine)
    upgrade_eggetarian(engine)
    with engine.begin() as connection:
        connection.execute(text("UPDATE users SET diet='eggetarian' WHERE id='old'"))
        assert connection.execute(text("SELECT user_id FROM auth_sessions")).scalar_one() == "old"
        assert not connection.exec_driver_sql("PRAGMA foreign_key_check").fetchall()
    engine.dispose()
