from collections.abc import Generator
from datetime import datetime, timezone
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_db
from app.main import app
from app.models import Player, Team


@pytest.fixture()
def db_session() -> Generator[Session, None, None]:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    Base.metadata.create_all(bind=engine)

    with TestingSessionLocal() as session:
        seed_test_data(session)
        yield session

    Base.metadata.drop_all(bind=engine)


@pytest.fixture()
def client(db_session: Session) -> Generator[TestClient, None, None]:
    def override_get_db() -> Generator[Session, None, None]:
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


def seed_test_data(session: Session) -> None:
    home_team = Team(
        name="Comets",
        city="Brooklyn",
        abbreviation="BKC",
        conference="Eastern",
        division="Atlantic",
        roster_verified_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )
    away_team = Team(
        name="Summit",
        city="Denver",
        abbreviation="DNS",
        conference="Western",
        division="Northwest",
        roster_verified_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )
    session.add_all([home_team, away_team])
    session.flush()

    home_player = Player(
        provider="fixture-provider",
        external_id="player-1",
        team_id=home_team.id,
        first_name="Miles",
        last_name="Carter",
        position="PG",
        jersey_number=3,
        activity_status="verified_active",
    )
    away_player = Player(
        provider="fixture-provider",
        external_id="player-2",
        team_id=away_team.id,
        first_name="Mateo",
        last_name="Rivera",
        position="PG",
        jersey_number=10,
        activity_status="verified_active",
    )
    session.add_all([home_player, away_player])
    session.flush()

    session.commit()
