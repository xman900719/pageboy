"""校考失分题新增正确答案字段（0026）。"""

from alembic import op
import sqlalchemy as sa

revision = "0026"
down_revision = "0025"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "school_exam_items" not in set(inspector.get_table_names()):
        return
    existing = {c["name"] for c in inspector.get_columns("school_exam_items")}
    if "correct_answer_text" not in existing:
        with op.batch_alter_table("school_exam_items") as b:
            b.add_column(sa.Column("correct_answer_text", sa.Text(), nullable=True))


def downgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "school_exam_items" not in set(inspector.get_table_names()):
        return
    existing = {c["name"] for c in inspector.get_columns("school_exam_items")}
    if "correct_answer_text" in existing:
        with op.batch_alter_table("school_exam_items") as b:
            b.drop_column("correct_answer_text")
