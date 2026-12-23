"""corridors: our own speeds per hour, and new official months

Revision ID: 0007
Revises: 0006
Created: 2026-12-23
"""

from alembic import op
import sqlalchemy as sa


revision = '0007'
down_revision = '0006'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('corridor_speeds',
    sa.Column('corridor', sa.Integer(), autoincrement=False, nullable=False),
    sa.Column('hour_start', sa.DateTime(timezone=True), nullable=False),
    sa.Column('meters', sa.Float(), nullable=False),
    sa.Column('seconds', sa.Float(), nullable=False),
    sa.Column('steps', sa.Integer(), nullable=False),
    sa.PrimaryKeyConstraint('corridor', 'hour_start')
    )
    with op.batch_alter_table('corridor_speeds', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_corridor_speeds_hour_start'), ['hour_start'], unique=False)

    op.create_table('corridor_months',
    sa.Column('corridor', sa.Integer(), autoincrement=False, nullable=False),
    sa.Column('month', sa.String(length=7), nullable=False),
    sa.Column('before', sa.Float(), nullable=False),
    sa.Column('now', sa.Float(), nullable=False),
    sa.Column('trips_before', sa.Integer(), nullable=False),
    sa.Column('trips_now', sa.Integer(), nullable=False),
    sa.PrimaryKeyConstraint('corridor', 'month')
    )


def downgrade() -> None:
    op.drop_table('corridor_months')
    with op.batch_alter_table('corridor_speeds', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_corridor_speeds_hour_start'))
    op.drop_table('corridor_speeds')
