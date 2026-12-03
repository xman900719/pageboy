"""P1 人工校考比较与私有教材标注。"""
from alembic import op
import sqlalchemy as sa

revision = "0024"
down_revision = "0023"
branch_labels = None
depends_on = None


def upgrade():
    tables = set(sa.inspect(op.get_bind()).get_table_names())
    if "school_item_comparisons" not in tables:
        op.create_table("school_item_comparisons",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("learner_id", sa.String(40), nullable=False, index=True),
            sa.Column("goal_id", sa.String(36), sa.ForeignKey("goals.id"), nullable=True),
            sa.Column("previous_item_id", sa.String(36), sa.ForeignKey("school_exam_items.id"), nullable=False),
            sa.Column("later_item_id", sa.String(36), sa.ForeignKey("school_exam_items.id"), nullable=False),
            sa.Column("basis", sa.JSON(), nullable=False),
            sa.Column("verdict", sa.String(24), nullable=False),
            sa.Column("source_snapshot", sa.JSON(), nullable=False),
            sa.Column("reviewed_by", sa.String(40), nullable=False),
            sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=False))
    if "textbook_annotations" not in tables:
        op.create_table("textbook_annotations",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("learner_id", sa.String(40), nullable=False, index=True),
            sa.Column("index_entry_id", sa.String(160), nullable=False),
            sa.Column("search_terms", sa.JSON(), nullable=False),
            sa.Column("confusion", sa.Text(), nullable=False),
            sa.Column("reminder", sa.Text(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint("learner_id", "index_entry_id", name="uq_textbook_annotation_owner_entry"))


def downgrade():
    op.drop_table("textbook_annotations")
    op.drop_table("school_item_comparisons")
