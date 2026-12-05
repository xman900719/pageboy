"""P2 version-bound content, short leases, drafts and step self-assessment."""
from alembic import op
import sqlalchemy as sa
revision = '0025'
down_revision = '0024'
branch_labels = None
depends_on = None

FIELDS = {
    'question_versions': [('p2_content', sa.JSON()), ('p2_reviews', sa.JSON())],
    'practice_sessions': [('p2_specialty', sa.String(32)), ('p2_stage', sa.String(20)),
                          ('p2_predecessor_id', sa.String(36)), ('p2_state', sa.JSON()), ('p2_revision', sa.Integer())],
    'practice_session_items': [('p2_budget_seconds', sa.Integer()), ('p2_draft', sa.JSON())],
    'self_assessments': [('p2_step_scores', sa.JSON()), ('p2_rubric_hash', sa.String(64))],
}

def upgrade():
    # 0001 historically uses current metadata on fresh databases, so add only missing columns.
    for table, fields in FIELDS.items():
        existing = {c['name'] for c in sa.inspect(op.get_bind()).get_columns(table)}
        for name, kind in fields:
            if name not in existing:
                op.add_column(table, sa.Column(name, kind, nullable=True))

def downgrade():
    for table, fields in reversed(list(FIELDS.items())):
        with op.batch_alter_table(table) as batch:
            for name, _ in reversed(fields):
                batch.drop_column(name)
