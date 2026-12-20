"""Allow reranked retrieval_mode in search_runs check constraint.

Revision ID: 0011_search_reranked_mode
Revises: 0010_talent_graph
Create Date: 2026-12-21 01:10:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0011_search_reranked_mode"
down_revision: str | None = "0010_talent_graph"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.drop_constraint("ck_search_runs_mode_valid", "search_runs", type_="check")
        op.create_check_constraint(
            "ck_search_runs_mode_valid",
            "search_runs",
            "retrieval_mode IN ('lexical', 'semantic', 'hybrid', 'reranked')",
        )
    else:
        with op.batch_alter_table("search_runs") as batch_op:
            batch_op.drop_constraint("ck_search_runs_mode_valid", type_="check")
            batch_op.create_check_constraint(
                "ck_search_runs_mode_valid",
                "retrieval_mode IN ('lexical', 'semantic', 'hybrid', 'reranked')",
            )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.drop_constraint("ck_search_runs_mode_valid", "search_runs", type_="check")
        op.create_check_constraint(
            "ck_search_runs_mode_valid",
            "search_runs",
            "retrieval_mode IN ('lexical', 'semantic', 'hybrid')",
        )
    else:
        with op.batch_alter_table("search_runs") as batch_op:
            batch_op.drop_constraint("ck_search_runs_mode_valid", type_="check")
            batch_op.create_check_constraint(
                "ck_search_runs_mode_valid",
                "retrieval_mode IN ('lexical', 'semantic', 'hybrid')",
            )
