"""geofencing + shifts

Revision ID: e2b6c4f8a917
Revises: d7a1b3c9f205
Create Date: 2026-09-09 09:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


revision = 'e2b6c4f8a917'
down_revision = 'd7a1b3c9f205'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('mines', sa.Column('geofence_radius_m', sa.Integer(), nullable=True))

    op.create_table(
        'shifts',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('mine_id', sa.Integer(), nullable=False),
        sa.Column('name', sa.String(length=40), nullable=False),
        sa.Column('start_time', sa.Time(), nullable=False),
        sa.Column('end_time', sa.Time(), nullable=False),
        sa.Column('grace_minutes', sa.Integer(), nullable=False),
        sa.Column('active', sa.Boolean(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['mine_id'], ['mines.id']),
        sa.PrimaryKeyConstraint('id'),
    )

    op.add_column('attendance', sa.Column('check_in_distance_m', sa.Float(), nullable=True))
    op.add_column('attendance', sa.Column('check_in_within_geofence', sa.Boolean(), nullable=True))
    op.add_column('attendance', sa.Column('shift_id', sa.Integer(), nullable=True))
    op.add_column('attendance', sa.Column('auto_marked', sa.Boolean(), nullable=True))
    op.create_foreign_key('fk_attendance_shift', 'attendance', 'shifts', ['shift_id'], ['id'])


def downgrade():
    op.drop_constraint('fk_attendance_shift', 'attendance', type_='foreignkey')
    op.drop_column('attendance', 'auto_marked')
    op.drop_column('attendance', 'shift_id')
    op.drop_column('attendance', 'check_in_within_geofence')
    op.drop_column('attendance', 'check_in_distance_m')
    op.drop_table('shifts')
    op.drop_column('mines', 'geofence_radius_m')
