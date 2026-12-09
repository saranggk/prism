"""Store bounded research-agent runs and their validated drafts."""

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE research_runs (
            id UUID PRIMARY KEY,
            question TEXT NOT NULL CHECK (length(btrim(question)) BETWEEN 1 AND 500),
            video_ids UUID[] NOT NULL CHECK (cardinality(video_ids) BETWEEN 1 AND 20),
            status TEXT NOT NULL DEFAULT 'queued' CHECK (status IN (
                'queued', 'running', 'completed', 'insufficient_evidence', 'failed', 'cancelled'
            )),
            cancel_requested BOOLEAN NOT NULL DEFAULT false,
            model TEXT NOT NULL,
            steps JSONB NOT NULL DEFAULT '[]'::jsonb,
            summary TEXT,
            items JSONB NOT NULL DEFAULT '[]'::jsonb,
            usage JSONB NOT NULL DEFAULT '{}'::jsonb,
            error TEXT,
            collection_id UUID REFERENCES collections(id) ON DELETE SET NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            started_at TIMESTAMPTZ,
            finished_at TIMESTAMPTZ
        )
    """)
    op.execute("CREATE INDEX research_runs_recent_idx ON research_runs (created_at DESC)")


def downgrade() -> None:
    op.execute("DROP TABLE research_runs")
