"""
数据库层：pgvector 连接与建表。
- documents 表：文档元信息
- chunks 表：切分后的文本片段 + 向量
"""
import os

import psycopg
from pgvector.psycopg import register_vector

DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://postgres:postgres@localhost:5432/ragdb")
EMBEDDING_DIM = int(os.getenv("EMBEDDING_DIM", "1536"))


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
        # 近似最近邻索引：用 HNSW（无需训练、空表即可建、默认召回好）。
        # 之前用 ivfflat + lists=100 在小语料 + 默认 probes=1 时召回偏低，故改为 HNSW。
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS chunks_embedding_idx
            ON chunks USING hnsw (embedding vector_cosine_ops)
            """
        )
