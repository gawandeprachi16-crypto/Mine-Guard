"""contractor <-> workforce/compliance integration

Revision ID: d7a1b3c9f205
Revises: c5f2a9d1e864
Create Date: 2026-09-08 09:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


revision = 'd7a1b3c9f205'
down_revision = 'c5f2a9d1e864'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('users', sa.Column('contractor_id', sa.Integer(), nullable=True))
    op.create_foreign_key('fk_users_contractor', 'users', 'contractors', ['contractor_id'], ['id'])

    op.add_column('issues', sa.Column('contractor_id', sa.Integer(), nullable=True))
    op.create_foreign_key('fk_issues_contractor', 'issues', 'contractors', ['contractor_id'], ['id'])

    op.create_table(
        'contractor_documents',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('contractor_id', sa.Integer(), nullable=False),
        sa.Column('doc_type', sa.String(length=80), nullable=False),
        sa.Column('file_path', sa.String(length=300), nullable=False),
        sa.Column('expiry_date', sa.Date(), nullable=True),
        sa.Column('uploaded_by', sa.Integer(), nullable=False),
        sa.Column('uploaded_at', sa.DateTime(), nullable=True),
        sa.Column('expiry_notified', sa.Boolean(), nullable=True),
        sa.ForeignKeyConstraint(['contractor_id'], ['contractors.id']),
        sa.ForeignKeyConstraint(['uploaded_by'], ['users.id']),
        sa.PrimaryKeyConstraint('id'),
    )


def downgrade():
    op.drop_table('contractor_documents')
    op.drop_constraint('fk_issues_contractor', 'issues', type_='foreignkey')
    op.drop_column('issues', 'contractor_id')
    op.drop_constraint('fk_users_contractor', 'users', type_='foreignkey')
    op.drop_column('users', 'contractor_id')
