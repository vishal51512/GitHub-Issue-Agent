"""Personal provider credentials."""

import sqlalchemy as sa
from alembic import op

revision = "62ba15323ace"
down_revision = "4fb06ba596e1"


def upgrade():
    op.create_table(
        "ai_settings",
        sa.Column(
            "uid",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("purpose", sa.String(), primary_key=True),
        sa.Column("provider", sa.String(), nullable=False),
        sa.Column("model", sa.String(), nullable=False),
        sa.Column("credential", sa.LargeBinary(), nullable=False),
    )


def downgrade():
    op.drop_table("ai_settings")
