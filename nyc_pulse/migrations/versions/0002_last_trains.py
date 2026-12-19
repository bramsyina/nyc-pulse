"""last_trains: when each line last reached each platform

Revision ID: 0002
Revises: 0001
Created: 2026-12-19 18:26:46.336193
"""

from alembic import op
import sqlalchemy as sa


revision = '0002'
down_revision = '0001'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('last_trains',
    sa.Column('line', sa.String(length=10), nullable=False),
    sa.Column('stop_id', sa.String(length=10), nullable=False),
    sa.Column('direction', sa.String(length=1), nullable=False),
    sa.Column('arrived_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('line', 'stop_id')
    )
    with op.batch_alter_table('last_trains', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_last_trains_arrived_at'), ['arrived_at'], unique=False)



def downgrade() -> None:
    with op.batch_alter_table('last_trains', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_last_trains_arrived_at'))

    op.drop_table('last_trains')
