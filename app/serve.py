import os
from pathlib import Path

import uvicorn


def configure_runtime() -> None:
    if not os.environ.get("DATABASE_URL"):
        data_dir = Path(os.environ.get("RAILWAY_VOLUME_MOUNT_PATH") or ".data").resolve()
        data_dir.mkdir(parents=True, exist_ok=True)
        os.environ["DATABASE_URL"] = f"sqlite:///{(data_dir / 'twiggy.db').as_posix()}"

    public_domain = os.environ.get("RAILWAY_PUBLIC_DOMAIN")
    if public_domain:
        for key, value in (
            ("MCP_ALLOWED_HOSTS", public_domain),
            ("MCP_ALLOWED_ORIGINS", f"https://{public_domain}"),
        ):
            allowed = os.environ.get(key)
            os.environ[key] = f"{allowed},{value}" if allowed else value


def main() -> None:
    # Configure the database and public origin before importing the application.
    configure_runtime()
    from app.setup_db import initialize_database

    initialize_database()
    uvicorn.run("app.main:app", host="0.0.0.0", port=int(os.environ.get("PORT", "8000")))


if __name__ == "__main__":
    main()
