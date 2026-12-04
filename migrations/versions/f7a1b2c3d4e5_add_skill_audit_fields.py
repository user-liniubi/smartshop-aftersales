"""add skill execution metadata to invocation audit

Revision ID: f7a1b2c3d4e5
Revises: d4f5a6b7c8e9
Create Date: 2026-11-29
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f7a1b2c3d4e5"
down_revision: str | None = "d4f5a6b7c8e9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "tool_invocations",
        sa.Column("skill_version", sa.String(length=20), nullable=True),
    )
    op.add_column(
        "tool_invocations",
        sa.Column("risk_level", sa.String(length=32), nullable=True),
    )
    op.add_column(
        "tool_invocations",
        sa.Column(
            "requires_confirmation",
            sa.Boolean(),
            server_default=sa.text("0"),
            nullable=False,
        ),
    )
    op.add_column(
        "tool_invocations",
        sa.Column("grounded", sa.Boolean(), nullable=True),
    )
    op.add_column(
        "tool_invocations",
        sa.Column(
            "citation_count",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("tool_invocations", "citation_count")
    op.drop_column("tool_invocations", "grounded")
    op.drop_column("tool_invocations", "requires_confirmation")
    op.drop_column("tool_invocations", "risk_level")
    op.drop_column("tool_invocations", "skill_version")
