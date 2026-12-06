"""link inspections to a corrective-action issue

Revision ID: a8c1e4f2d956
Revises: e7f8g9h0i1j2
Create Date: 2026-09-11 10:00:00.000000

Adds a single nullable FK so a Manager-initiated corrective action for an
inspection finding can be represented as a real Issue (reusing the existing
Issue -> Action -> Action Officer workflow) instead of introducing a second,
parallel assignment system. No existing column is renamed, removed, or
altered; the existing Issue -> Action workflow is untouched.
"""
from alembic import op
import sqlalchemy as sa


revision = 'a8c1e4f2d956'
down_revision = 'e7f8g9h0i1j2'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('inspections', sa.Column('issue_id', sa.Integer(), nullable=True))
    op.create_foreign_key(
        'fk_inspections_issue_id', 'inspections', 'issues', ['issue_id'], ['id']
    )


def downgrade():
    op.drop_constraint('fk_inspections_issue_id', 'inspections', type_='foreignkey')
    op.drop_column('inspections', 'issue_id')
