"""Uniquely identify chunks and record embedding provenance.

Existing vectors retain NULL provenance. The migration never guesses a
historical embedding model. Duplicate existing chunks abort the upgrade.
"""
from alembic import op
import sqlalchemy as sa

revision = 'd004f1a2c3b4'
down_revision = '7202ba1d74cd'
branch_labels = None
depends_on = None

UNIQUE_NAME = 'uq_source_chunks_document_chunk_index'
INDEX_NAME = 'ix_source_chunks_source_document_id'


def upgrade():
    bind = op.get_bind()
    if bind.dialect.name != 'postgresql':
        raise RuntimeError('DB-04 migration requires PostgreSQL.')
    duplicate = bind.execute(sa.text(
        'SELECT source_document_id, chunk_index, COUNT(*) AS total '
        'FROM source_chunks GROUP BY source_document_id, chunk_index '
        'HAVING COUNT(*) > 1 LIMIT 1'
    )).first()
    if duplicate is not None:
        raise RuntimeError(
            'DB-04 refused duplicate existing chunks: '
            f'source_document_id={duplicate.source_document_id}, '
            f'chunk_index={duplicate.chunk_index}, count={duplicate.total}. '
            'Review records; no automatic deletion.'
        )
    op.add_column('source_chunks', sa.Column('embedding_model', sa.String(150), nullable=True))
    op.add_column('source_chunks', sa.Column('embedding_dimensions', sa.Integer(), nullable=True))
    op.create_unique_constraint(
        UNIQUE_NAME, 'source_chunks', ['source_document_id', 'chunk_index']
    )
    op.create_index(INDEX_NAME, 'source_chunks', ['source_document_id'])


def downgrade():
    op.drop_index(INDEX_NAME, table_name='source_chunks')
    op.drop_constraint(UNIQUE_NAME, 'source_chunks', type_='unique')
    op.drop_column('source_chunks', 'embedding_dimensions')
    op.drop_column('source_chunks', 'embedding_model')
