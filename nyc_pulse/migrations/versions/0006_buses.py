"""buses: paths, trip numbers and stops from the timetable

Revision ID: 0006
Revises: 0005
Created: 2026-12-23
"""

from alembic import op
import sqlalchemy as sa


revision = '0006'
down_revision = '0005'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('bus_patterns',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('feed', sa.String(length=10), nullable=False),
    sa.Column('shape', sa.String(length=40), nullable=False),
    sa.Column('route', sa.String(length=10), nullable=False),
    sa.Column('direction', sa.Integer(), nullable=False),
    sa.Column('headsign', sa.String(length=120), nullable=False),
    sa.Column('meters', sa.Float(), nullable=False),
    sa.Column('coords', sa.Text(), nullable=False),
    sa.Column('stops', sa.Text(), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('bus_patterns', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_bus_patterns_feed'), ['feed'], unique=False)
        batch_op.create_index(batch_op.f('ix_bus_patterns_route'), ['route'], unique=False)

    op.create_table('bus_trips',
    sa.Column('trip_id', sa.String(length=80), nullable=False),
    sa.Column('pattern_id', sa.Integer(), nullable=False),
    sa.PrimaryKeyConstraint('trip_id')
    )
    with op.batch_alter_table('bus_trips', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_bus_trips_pattern_id'), ['pattern_id'], unique=False)

    op.create_table('bus_stops',
    sa.Column('stop_id', sa.String(length=12), nullable=False),
    sa.Column('name', sa.String(length=120), nullable=False),
    sa.Column('lat', sa.Float(), nullable=False),
    sa.Column('lon', sa.Float(), nullable=False),
    sa.Column('cell', sa.String(length=16), nullable=False),
    sa.Column('routes', sa.Text(), nullable=False),
    sa.PrimaryKeyConstraint('stop_id')
    )
    with op.batch_alter_table('bus_stops', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_bus_stops_cell'), ['cell'], unique=False)


def downgrade() -> None:
    with op.batch_alter_table('bus_stops', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_bus_stops_cell'))
    op.drop_table('bus_stops')
    with op.batch_alter_table('bus_trips', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_bus_trips_pattern_id'))
    op.drop_table('bus_trips')
    with op.batch_alter_table('bus_patterns', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_bus_patterns_route'))
        batch_op.drop_index(batch_op.f('ix_bus_patterns_feed'))
    op.drop_table('bus_patterns')
