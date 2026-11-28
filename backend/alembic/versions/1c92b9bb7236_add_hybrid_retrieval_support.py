"""add hybrid retrieval support

Revision ID: 1c92b9bb7236
Revises: 371ee40c8752
Create Date: 2026-11-27 20:51:15.155787

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = '1c92b9bb7236'
down_revision: Union[str, Sequence[str], None] = '371ee40c8752'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    # 1. 加载 zhparser 扩展
    op.execute("CREATE EXTENSION IF NOT EXISTS zhparser")

    # 2. 创建自定义文本搜索配置 chinese_zh
    op.execute(
        "CREATE TEXT SEARCH CONFIGURATION chinese_zh (PARSER = zhparser)"
    )
    # 告诉 PostgreSQL 只把名词(n)、动词(v)、形容词(a)、习用语(i)、叹词(e)、习惯用语(l)拿来建索引
    op.execute(
        "ALTER TEXT SEARCH CONFIGURATION chinese_zh "
        "ADD MAPPING FOR n,v,a,i,e,l WITH simple"
    )

    # 3. 给 document_chunks 表添加 tsvector 列（由 DB 自动维护）
    op.execute(
        "ALTER TABLE document_chunks "
        "ADD COLUMN content_tsv tsvector "
        "GENERATED ALWAYS AS (to_tsvector('chinese_zh', content)) STORED"
    )

    # 4. 创建 GIN 索引加速全文检索
    op.execute(
        "CREATE INDEX ix_document_chunks_content_tsv "
        "ON document_chunks USING GIN (content_tsv)"
    )

    # 5. 添加 retrieval_meta 列用于混合检索元数据
    op.add_column(
        "answer_citations",
        sa.Column("retrieval_meta", postgresql.JSONB(), nullable=True),
    )


def downgrade() -> None:
    """Downgrade schema."""
    # 逆序回滚，保证能回滚干净
    op.drop_column("answer_citations", "retrieval_meta")
    op.execute("DROP INDEX IF EXISTS ix_document_chunks_content_tsv")
    op.execute("ALTER TABLE document_chunks DROP COLUMN IF EXISTS content_tsv")
    op.execute("DROP TEXT SEARCH CONFIGURATION IF EXISTS chinese_zh")
    op.execute("DROP EXTENSION IF EXISTS zhparser")
