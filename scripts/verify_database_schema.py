"""Compare the configured database with the current ORM schema without changing it."""

from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext

from app import models  # noqa: F401 - register every model in Base.metadata
from app.database import Base, engine


def find_schema_differences() -> list[object]:
    with engine.connect() as connection:
        context = MigrationContext.configure(
            connection,
            opts={"compare_type": True, "compare_server_default": True},
        )
        return list(compare_metadata(context, Base.metadata))


def main() -> int:
    differences = find_schema_differences()
    if not differences:
        print("Database schema matches the current Athena ORM metadata.")
        return 0

    print("Database schema does not match the current Athena ORM metadata:")
    for difference in differences:
        print(f"- {difference!r}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
