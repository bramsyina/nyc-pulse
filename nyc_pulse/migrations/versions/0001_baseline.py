"""baseline: the tables of Week 2a

Revision ID: 0001
Revises: 
Created: 2026-12-19 18:25:21.682120
"""

from alembic import op
import sqlalchemy as sa


revision = '0001'
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('fetch_runs',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('feed_id', sa.String(length=20), nullable=False),
    sa.Column('fetched_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('feed_timestamp', sa.DateTime(timezone=True), nullable=True),
    sa.Column('ok', sa.Boolean(), nullable=False),
    sa.Column('error', sa.Text(), nullable=True),
    sa.Column('trip_count', sa.Integer(), nullable=False),
    sa.Column('arrival_count', sa.Integer(), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('fetch_runs', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_fetch_runs_feed_id'), ['feed_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_fetch_runs_fetched_at'), ['fetched_at'], unique=False)

    op.create_table('headways',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('trip_uid', sa.String(length=80), nullable=False),
    sa.Column('stop_id', sa.String(length=10), nullable=False),
    sa.Column('station_id', sa.String(length=10), nullable=False),
    sa.Column('line', sa.String(length=10), nullable=False),
    sa.Column('direction', sa.String(length=1), nullable=True),
    sa.Column('arrived_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('gap_seconds', sa.Integer(), nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('trip_uid', 'stop_id')
    )
    with op.batch_alter_table('headways', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_headways_arrived_at'), ['arrived_at'], unique=False)
        batch_op.create_index('ix_headways_line_arrived', ['line', 'arrived_at'], unique=False)

    op.create_table('hourly_gaps',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('line', sa.String(length=10), nullable=False),
    sa.Column('direction', sa.String(length=1), nullable=False),
    sa.Column('hour_start', sa.DateTime(timezone=True), nullable=False),
    sa.Column('hour_of_week', sa.Integer(), nullable=False),
    sa.Column('train_count', sa.Integer(), nullable=False),
    sa.Column('median_gap_seconds', sa.Float(), nullable=False),
    sa.Column('p90_gap_seconds', sa.Float(), nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('line', 'direction', 'hour_start')
    )
    with op.batch_alter_table('hourly_gaps', schema=None) as batch_op:
        batch_op.create_index('ix_hourly_gaps_line_how', ['line', 'hour_of_week'], unique=False)

    op.create_table('scheduled_gaps',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('line', sa.String(length=10), nullable=False),
    sa.Column('direction', sa.String(length=1), nullable=False),
    sa.Column('hour_of_week', sa.Integer(), nullable=False),
    sa.Column('gap_seconds', sa.Float(), nullable=False),
    sa.Column('trains', sa.Integer(), nullable=False),
    sa.Column('feed_version', sa.String(length=100), nullable=False),
    sa.Column('computed_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('line', 'direction', 'hour_of_week')
    )
    op.create_table('alerts',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('trip_uid', sa.String(length=80), nullable=False),
    sa.Column('line', sa.String(length=10), nullable=False),
    sa.Column('text', sa.String(length=200), nullable=False),
    sa.Column('first_seen_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('last_seen_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('last_seen_run_id', sa.Integer(), nullable=False),
    sa.ForeignKeyConstraint(['last_seen_run_id'], ['fetch_runs.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('trip_uid', 'text')
    )
    with op.batch_alter_table('alerts', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_alerts_last_seen_run_id'), ['last_seen_run_id'], unique=False)

    op.create_table('service_alerts',
    sa.Column('id', sa.String(length=100), nullable=False),
    sa.Column('alert_type', sa.String(length=80), nullable=False),
    sa.Column('title', sa.Text(), nullable=False),
    sa.Column('description', sa.Text(), nullable=True),
    sa.Column('period_text', sa.Text(), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('first_seen_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('last_seen_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('last_seen_run_id', sa.Integer(), nullable=False),
    sa.ForeignKeyConstraint(['last_seen_run_id'], ['fetch_runs.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('service_alerts', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_service_alerts_last_seen_at'), ['last_seen_at'], unique=False)
        batch_op.create_index(batch_op.f('ix_service_alerts_last_seen_run_id'), ['last_seen_run_id'], unique=False)

    op.create_table('trips',
    sa.Column('uid', sa.String(length=80), nullable=False),
    sa.Column('feed_id', sa.String(length=20), nullable=False),
    sa.Column('trip_id', sa.String(length=60), nullable=False),
    sa.Column('train_id', sa.String(length=40), nullable=True),
    sa.Column('route_id', sa.String(length=10), nullable=False),
    sa.Column('line', sa.String(length=10), nullable=False),
    sa.Column('direction', sa.String(length=1), nullable=True),
    sa.Column('headsign', sa.Text(), nullable=True),
    sa.Column('final_station_id', sa.String(length=10), nullable=True),
    sa.Column('start_date', sa.String(length=8), nullable=False),
    sa.Column('underway', sa.Boolean(), nullable=False),
    sa.Column('assigned', sa.Boolean(), nullable=False),
    sa.Column('first_seen_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('last_seen_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('last_seen_run_id', sa.Integer(), nullable=False),
    sa.ForeignKeyConstraint(['last_seen_run_id'], ['fetch_runs.id'], ),
    sa.PrimaryKeyConstraint('uid')
    )
    with op.batch_alter_table('trips', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_trips_last_seen_at'), ['last_seen_at'], unique=False)
        batch_op.create_index(batch_op.f('ix_trips_last_seen_run_id'), ['last_seen_run_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_trips_line'), ['line'], unique=False)

    op.create_table('service_alert_lines',
    sa.Column('alert_id', sa.String(length=100), nullable=False),
    sa.Column('line', sa.String(length=10), nullable=False),
    sa.ForeignKeyConstraint(['alert_id'], ['service_alerts.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('alert_id', 'line')
    )
    op.create_table('service_alert_periods',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('alert_id', sa.String(length=100), nullable=False),
    sa.Column('starts_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('ends_at', sa.DateTime(timezone=True), nullable=True),
    sa.ForeignKeyConstraint(['alert_id'], ['service_alerts.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('service_alert_periods', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_service_alert_periods_alert_id'), ['alert_id'], unique=False)

    op.create_table('stop_arrivals',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('trip_uid', sa.String(length=80), nullable=False),
    sa.Column('stop_id', sa.String(length=10), nullable=False),
    sa.Column('station_id', sa.String(length=10), nullable=False),
    sa.Column('line', sa.String(length=10), nullable=False),
    sa.Column('direction', sa.String(length=1), nullable=True),
    sa.Column('arrival_time', sa.DateTime(timezone=True), nullable=False),
    sa.Column('first_seen_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('last_seen_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('last_seen_run_id', sa.Integer(), nullable=False),
    sa.ForeignKeyConstraint(['last_seen_run_id'], ['fetch_runs.id'], ),
    sa.ForeignKeyConstraint(['trip_uid'], ['trips.uid'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('trip_uid', 'stop_id')
    )
    with op.batch_alter_table('stop_arrivals', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_stop_arrivals_arrival_time'), ['arrival_time'], unique=False)
        batch_op.create_index(batch_op.f('ix_stop_arrivals_last_seen_at'), ['last_seen_at'], unique=False)
        batch_op.create_index(batch_op.f('ix_stop_arrivals_last_seen_run_id'), ['last_seen_run_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_stop_arrivals_station_id'), ['station_id'], unique=False)



def downgrade() -> None:
    with op.batch_alter_table('stop_arrivals', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_stop_arrivals_station_id'))
        batch_op.drop_index(batch_op.f('ix_stop_arrivals_last_seen_run_id'))
        batch_op.drop_index(batch_op.f('ix_stop_arrivals_last_seen_at'))
        batch_op.drop_index(batch_op.f('ix_stop_arrivals_arrival_time'))

    op.drop_table('stop_arrivals')
    with op.batch_alter_table('service_alert_periods', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_service_alert_periods_alert_id'))

    op.drop_table('service_alert_periods')
    op.drop_table('service_alert_lines')
    with op.batch_alter_table('trips', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_trips_line'))
        batch_op.drop_index(batch_op.f('ix_trips_last_seen_run_id'))
        batch_op.drop_index(batch_op.f('ix_trips_last_seen_at'))

    op.drop_table('trips')
    with op.batch_alter_table('service_alerts', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_service_alerts_last_seen_run_id'))
        batch_op.drop_index(batch_op.f('ix_service_alerts_last_seen_at'))

    op.drop_table('service_alerts')
    with op.batch_alter_table('alerts', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_alerts_last_seen_run_id'))

    op.drop_table('alerts')
    op.drop_table('scheduled_gaps')
    with op.batch_alter_table('hourly_gaps', schema=None) as batch_op:
        batch_op.drop_index('ix_hourly_gaps_line_how')

    op.drop_table('hourly_gaps')
    with op.batch_alter_table('headways', schema=None) as batch_op:
        batch_op.drop_index('ix_headways_line_arrived')
        batch_op.drop_index(batch_op.f('ix_headways_arrived_at'))

    op.drop_table('headways')
    with op.batch_alter_table('fetch_runs', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_fetch_runs_fetched_at'))
        batch_op.drop_index(batch_op.f('ix_fetch_runs_feed_id'))

    op.drop_table('fetch_runs')
