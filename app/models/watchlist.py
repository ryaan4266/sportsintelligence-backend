from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


class NCAAWatchlistEntry(Base):
    """One canonical NCAA athlete saved by one authenticated user."""

    __tablename__ = "ncaa_watchlist_entries"
    __table_args__ = (
        UniqueConstraint(
            "owner_user_id",
            "athlete_id",
            name="uq_ncaa_watchlist_entries_owner_athlete",
        ),
        Index(
            "ix_ncaa_watchlist_entries_owner_created",
            "owner_user_id",
            "created_at",
            "id",
        ),
        Index("ix_ncaa_watchlist_entries_athlete", "athlete_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    owner_user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    athlete_id: Mapped[int] = mapped_column(
        ForeignKey("ncaa_athletes.id"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    owner: Mapped["User"] = relationship()
    athlete: Mapped["NCAAAthlete"] = relationship()
