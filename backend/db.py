"""
数据库层：pgvector 连接与建表。
- documents 表：文档元信息
- chunks 表：切分后的文本片段 + 向量
"""
from __future__ import annotations

import os

import psycopg
from pgvector.psycopg import register_vector

DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://postgres:postgres@localhost:5432/ragdb")
EMBEDDING_MODEL = os.getenv("EMBEDDING_MODEL", "qwen3.7-text-embedding-flash")
EMBEDDING_DIM = int(os.getenv("EMBEDDING_DIM", "1024"))


class EmbeddingConfigurationError(RuntimeError):
    """现有向量与当前模型配置不兼容，需要先重建。"""


def ensure_embedding_config_table(conn: psycopg.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS rag_embedding_config (
            id         SMALLINT PRIMARY KEY CHECK (id = 1),
            model      TEXT NOT NULL,
            dimensions INTEGER NOT NULL CHECK (dimensions > 0)
        )
        """
    )


def read_embedding_config(
    conn: psycopg.Connection, *, lock: bool = False
) -> tuple[str, int] | None:
    if conn.execute("SELECT to_regclass('rag_embedding_config')").fetchone()[0] is None:
        return None
    query = "SELECT model, dimensions FROM rag_embedding_config WHERE id = 1"
    if lock:
        query += " FOR SHARE"
    row = conn.execute(query).fetchone()
    return (row[0], row[1]) if row else None


def write_embedding_config(conn: psycopg.Connection) -> None:
    conn.execute(
        """
        INSERT INTO rag_embedding_config (id, model, dimensions)
        VALUES (1, %s, %s)
        ON CONFLICT (id) DO UPDATE
        SET model = EXCLUDED.model, dimensions = EXCLUDED.dimensions
        """,
        (EMBEDDING_MODEL, EMBEDDING_DIM),
    )


def embedding_column_type(conn: psycopg.Connection) -> str:
    row = conn.execute(
        """
        SELECT format_type(atttypid, atttypmod)
        FROM pg_attribute
        WHERE attrelid = 'chunks'::regclass
          AND attname = 'embedding' AND NOT attisdropped
        """
    ).fetchone()
    if not row:
        raise EmbeddingConfigurationError("chunks.embedding 字段不存在")
    return row[0]


def assert_embedding_compatible(
    conn: psycopg.Connection, *, initialize_empty: bool = False
) -> None:
    stored = read_embedding_config(conn, lock=True)
    if stored == (EMBEDDING_MODEL, EMBEDDING_DIM):
        return
    if initialize_empty and not conn.execute("SELECT EXISTS (SELECT 1 FROM chunks)").fetchone()[0]:
        write_embedding_config(conn)
        return
    previous = f"{stored[0]} / {stored[1]} 维" if stored else "未标记模型的旧版向量"
    raise EmbeddingConfigurationError(
        f"知识库使用 {previous}，当前配置为 {EMBEDDING_MODEL} / {EMBEDDING_DIM} 维。"
        "即使维度相同也不能混用不同模型的向量；请先停止 AI 服务，"
        "运行 python rebuild_embeddings.py 预览，再加 --apply 重建。"
    )


def get_conn() -> psycopg.Connection:
    """获取一个已注册 vector 类型的连接。调用方负责关闭。"""
    conn = psycopg.connect(DATABASE_URL, autocommit=True)
    register_vector(conn)
    return conn


def init_db() -> None:
    """启动时建扩展与表。向量维度由 EMBEDDING_DIM 决定。"""
    with psycopg.connect(DATABASE_URL, autocommit=True) as conn:
        conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
        register_vector(conn)
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS documents (
                id          SERIAL PRIMARY KEY,
                filename    TEXT NOT NULL,
                chunk_count INTEGER NOT NULL DEFAULT 0,
                created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
            )
            """
        )
        conn.execute(
            f"""
            CREATE TABLE IF NOT EXISTS chunks (
                id          SERIAL PRIMARY KEY,
                document_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
                content     TEXT NOT NULL,
                embedding   vector({EMBEDDING_DIM})
            )
            """
        )
        actual_type = embedding_column_type(conn)
        if actual_type != f"vector({EMBEDDING_DIM})":
            raise EmbeddingConfigurationError(
                f"chunks.embedding 是 {actual_type}，配置要求 vector({EMBEDDING_DIM})。"
                "请保留已有维度，或单独规划维度迁移；启动不会自动删除或改写数据。"
            )
        ensure_embedding_config_table(conn)
        with conn.transaction():
            conn.execute("LOCK TABLE rag_embedding_config IN SHARE ROW EXCLUSIVE MODE")
            assert_embedding_compatible(conn, initialize_empty=True)
        # 近似最近邻索引：用 HNSW（无需训练、空表即可建、默认召回好）。
        # 之前用 ivfflat + lists=100 在小语料 + 默认 probes=1 时召回偏低，故改为 HNSW。
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS chunks_embedding_idx
            ON chunks USING hnsw (embedding vector_cosine_ops)
            """
        )
