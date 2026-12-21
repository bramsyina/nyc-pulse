"""bikes and weather: stations, status, snapshots, hourly, source data

Revision ID: 0004
Revises: 0003
Created: 2026-12-21
"""

from alembic import op
import sqlalchemy as sa


revision = '0004'
down_revision = '0003'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('bike_hourly',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('station_id', sa.String(length=64), nullable=False),
    sa.Column('hour_start', sa.DateTime(timezone=True), nullable=False),
    sa.Column('hour_of_week', sa.Integer(), nullable=False),
    sa.Column('samples', sa.Integer(), nullable=False),
    sa.Column('bikes_sum', sa.Integer(), nullable=False),
    sa.Column('min_bikes', sa.Integer(), nullable=False),
    sa.Column('empty_samples', sa.Integer(), nullable=False),
    sa.Column('full_samples', sa.Integer(), nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('station_id', 'hour_start')
    )
    with op.batch_alter_table('bike_hourly', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_bike_hourly_hour_start'), ['hour_start'], unique=False)
        batch_op.create_index('ix_bike_hourly_station_how', ['station_id', 'hour_of_week'], unique=False)

    op.create_table('bike_snapshots',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('station_id', sa.String(length=64), nullable=False),
    sa.Column('at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('bikes', sa.Integer(), nullable=False),
    sa.Column('ebikes', sa.Integer(), nullable=False),
    sa.Column('docks', sa.Integer(), nullable=False),
    sa.Column('in_service', sa.Boolean(), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('bike_snapshots', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_bike_snapshots_at'), ['at'], unique=False)
        batch_op.create_index('ix_bike_snapshots_station_at', ['station_id', 'at'], unique=False)

    op.create_table('bike_stations',
    sa.Column('station_id', sa.String(length=64), nullable=False),
    sa.Column('name', sa.String(length=200), nullable=False),
    sa.Column('lat', sa.Float(), nullable=False),
    sa.Column('lon', sa.Float(), nullable=False),
    sa.Column('capacity', sa.Integer(), nullable=False),
    sa.Column('region', sa.String(length=40), nullable=False),
    sa.Column('area', sa.String(length=20), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('station_id')
    )
    with op.batch_alter_table('bike_stations', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_bike_stations_area'), ['area'], unique=False)

    op.create_table('bike_status',
    sa.Column('station_id', sa.String(length=64), nullable=False),
    sa.Column('bikes', sa.Integer(), nullable=False),
    sa.Column('ebikes', sa.Integer(), nullable=False),
    sa.Column('docks', sa.Integer(), nullable=False),
    sa.Column('in_service', sa.Boolean(), nullable=False),
    sa.Column('reported_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('fetched_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('station_id')
    )
    op.create_table('source_data',
    sa.Column('name', sa.String(length=40), nullable=False),
    sa.Column('data_time', sa.DateTime(timezone=True), nullable=True),
    sa.Column('fetched_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('etag', sa.String(length=200), nullable=True),
    sa.Column('last_modified', sa.String(length=100), nullable=True),
    sa.Column('body', sa.Text(), nullable=True),
    sa.PrimaryKeyConstraint('name')
    )


def downgrade() -> None:
    op.drop_table('source_data')
    op.drop_table('bike_status')
    with op.batch_alter_table('bike_stations', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_bike_stations_area'))

    op.drop_table('bike_stations')
    with op.batch_alter_table('bike_snapshots', schema=None) as batch_op:
        batch_op.drop_index('ix_bike_snapshots_station_at')
        batch_op.drop_index(batch_op.f('ix_bike_snapshots_at'))

    op.drop_table('bike_snapshots')
    with op.batch_alter_table('bike_hourly', schema=None) as batch_op:
        batch_op.drop_index('ix_bike_hourly_station_how')
        batch_op.drop_index(batch_op.f('ix_bike_hourly_hour_start'))

    op.drop_table('bike_hourly')
