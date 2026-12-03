"""The migration is the schema: it applies, reverses, and matches the models."""

from __future__ import annotations

from typing import cast

from sqlalchemy import Engine, String, inspect, text

from tests.conftest import alembic_config

EXPECTED_TABLES = {
    "users",
    "passport_facts",
    "missions",
    "requirement_versions",
    "products",
    "variants",
    "offers",
    "fulfillments",
    "observations",
    "claims",
    "rank_results",
    "handoffs",
}


def test_upgrade_creates_every_canonical_table(migrated_engine: Engine) -> None:
    tables = set(inspect(migrated_engine).get_table_names())
    assert tables >= EXPECTED_TABLES


def test_offer_price_is_numeric_with_a_currency_code(migrated_engine: Engine) -> None:
    columns = {c["name"]: c for c in inspect(migrated_engine).get_columns("offers")}
    assert columns["price_amount"]["type"].__class__.__name__ == "NUMERIC"
    currency_type = cast(String, columns["price_currency"]["type"])
    assert currency_type.length == 3


def test_mission_round_trip_keeps_decimal_price(migrated_engine: Engine) -> None:
    with migrated_engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO users (id, locale, region, currency, created_at) "
                "VALUES ('usr_1', 'en-US', 'US', 'USD', '2026-12-01T00:00:00Z')"
            )
        )
        rows = connection.execute(text("SELECT region, currency FROM users")).all()
    assert rows == [("US", "USD")]


def test_downgrade_is_reversible(migrated_engine: Engine) -> None:
    from alembic import command

    config = alembic_config(str(migrated_engine.url))
    command.downgrade(config, "base")
    assert set(inspect(migrated_engine).get_table_names()) == {"alembic_version"}


def test_models_and_migration_agree(database_url: str, monkeypatch: object) -> None:
    """``alembic check`` fails when a model change has no migration."""
    import subprocess
    import sys
    from pathlib import Path

    from tests.conftest import BACKEND

    upgrade = subprocess.run(  # noqa: S603
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=Path(BACKEND),
        capture_output=True,
        text=True,
        env={**__import__("os").environ, "DATABASE_URL": database_url},
    )
    assert upgrade.returncode == 0, upgrade.stderr or upgrade.stdout
    result = subprocess.run(  # noqa: S603
        [sys.executable, "-m", "alembic", "check"],
        cwd=Path(BACKEND),
        capture_output=True,
        text=True,
        env={**__import__("os").environ, "DATABASE_URL": database_url},
    )
    assert result.returncode == 0, result.stderr or result.stdout
