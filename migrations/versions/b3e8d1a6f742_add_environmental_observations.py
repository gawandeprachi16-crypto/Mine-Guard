"""add environmental_observations table

Revision ID: b3e8d1a6f742
Revises: a1c4f7e9d203
Create Date: 2026-09-06 11:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


revision = 'b3e8d1a6f742'
down_revision = 'a1c4f7e9d203'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'environmental_observations',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('code', sa.String(length=20), nullable=False),
        sa.Column('mine_id', sa.Integer(), nullable=False),
        sa.Column('location_id', sa.Integer(), nullable=True),
        sa.Column('recorded_by', sa.Integer(), nullable=False),
        sa.Column('category', sa.String(length=40), nullable=False),
        sa.Column('parameter', sa.String(length=60), nullable=True),
        sa.Column('value', sa.Float(), nullable=True),
        sa.Column('unit', sa.String(length=20), nullable=True),
        sa.Column('notes', sa.Text(), nullable=True),
        sa.Column('evidence_path', sa.String(length=255), nullable=True),
        sa.Column('latitude', sa.Float(), nullable=True),
        sa.Column('longitude', sa.Float(), nullable=True),
        sa.Column('captured_at', sa.DateTime(), nullable=True),
        sa.Column('within_limits', sa.Boolean(), nullable=True),
        sa.Column('assessed_by', sa.Integer(), nullable=True),
        sa.Column('compliance_requirement_id', sa.Integer(), nullable=True),
        sa.Column('inspection_id', sa.Integer(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['mine_id'], ['mines.id']),
        sa.ForeignKeyConstraint(['location_id'], ['locations.id']),
        sa.ForeignKeyConstraint(['recorded_by'], ['users.id']),
        sa.ForeignKeyConstraint(['assessed_by'], ['users.id']),
        sa.ForeignKeyConstraint(['compliance_requirement_id'], ['compliance_requirements.id']),
        sa.ForeignKeyConstraint(['inspection_id'], ['inspections.id']),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('code'),
    )


def downgrade():
    op.drop_table('environmental_observations')
