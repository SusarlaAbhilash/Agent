"""Persist built-in backtest signal and fill prices/timestamps.

Revision ID: f607a1b2c3d4
Revises: 1eab7afac8e9
Create Date: 2026-12-12
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "f607a1b2c3d4"
down_revision = "1eab7afac8e9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("backtest_results", sa.Column("entry_signal_timestamp", sa.String(length=40), nullable=True))
    op.add_column("backtest_results", sa.Column("entry_signal_price", sa.Float(), nullable=True))
    op.add_column("backtest_results", sa.Column("exit_signal_timestamp", sa.String(length=40), nullable=True))
    op.add_column("backtest_results", sa.Column("exit_signal_price", sa.Float(), nullable=True))


def downgrade() -> None:
    op.drop_column("backtest_results", "exit_signal_price")
    op.drop_column("backtest_results", "exit_signal_timestamp")
    op.drop_column("backtest_results", "entry_signal_price")
    op.drop_column("backtest_results", "entry_signal_timestamp")
