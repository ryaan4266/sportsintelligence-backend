import pytest
from sqlalchemy.orm import Session

from app.models import Team
from scripts.seed_sports_data import (
    DemoSeedConflictError,
    ensure_demo_seed_safe,
    upsert_teams,
)


def test_demo_seed_refuses_database_with_provider_records(
    db_session: Session,
) -> None:
    with pytest.raises(DemoSeedConflictError, match="provider-backed"):
        ensure_demo_seed_safe(db_session)


def test_demo_team_upsert_never_overwrites_provider_phoenix(
    db_session: Session,
) -> None:
    phoenix = Team(
        name="Suns",
        city="Phoenix",
        abbreviation="PHX",
        conference="Western",
        division="Pacific",
        provider="test-provider",
        external_id="23",
    )
    db_session.add(phoenix)
    db_session.commit()

    with pytest.raises(DemoSeedConflictError, match="PHX"):
        upsert_teams(db_session)

    db_session.rollback()
    db_session.refresh(phoenix)
    assert (phoenix.city, phoenix.name, phoenix.provider, phoenix.external_id) == (
        "Phoenix",
        "Suns",
        "test-provider",
        "23",
    )
