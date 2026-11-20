"""Tests for database models and schema creation."""

from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from autotrader.core.database import Base
from autotrader.core.models import (
    Scanner,
    TradeAction,
)


def test_schema_creation_and_basic_crud() -> None:
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)

    with Session(bind=engine) as session:
        scanner = Scanner(
            name="Test Breakout",
            action=TradeAction.BUY,
            exchange="NSE",
            symbol_field="symbol",
            identity_fields=["trigger_time"],
            secret_digest="test_digest",
            enabled=True,
        )
        session.add(scanner)
        session.commit()

        retrieved = session.query(Scanner).filter_by(name="Test Breakout").first()
        assert retrieved is not None
        assert retrieved.action == TradeAction.BUY
        assert retrieved.exchange == "NSE"
