"""用现有分块原文重建向量；默认只读检查，--apply 才调用模型并提交。

运行前请停止 FastAPI，保留当前数据库备份，并在环境变量中设置目标模型。
本脚本仅支持现有 vector(1024) 列，不修改维度、文档或分块原文。
"""
import argparse
import importlib
import math
import sys
from uuid import uuid4

from dotenv import load_dotenv

load_dotenv()

# 必须在 load_dotenv() 之后导入，以读取部署环境中的目标模型配置。
import db  # noqa: E402


REQUIRED_DIMENSIONS = 1024


def _check_dimensions(conn) -> None:
    if db.EMBEDDING_DIM != REQUIRED_DIMENSIONS:
        raise ValueError("本次重建仅支持 EMBEDDING_DIM=1024，不会自动转换向量维度")
    actual_type = db.embedding_column_type(conn)
    if actual_type != "vector(1024)":
        raise ValueError(
            f"chunks.embedding 实际类型为 {actual_type!r}，需要 vector(1024)；"
            "未修改数据库，请单独规划维度迁移"
        )


def inspect_database(conn) -> dict:
    """纯只读预览；既不建配置表，也不导入 rag 或调用 Embedding。"""
    _check_dimensions(conn)
    documents = conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
    chunks = conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
    return {
        "documents": documents,
        "chunks": chunks,
        "current_config": db.read_embedding_config(conn),
        "target_model": db.EMBEDDING_MODEL,
        "target_dimensions": db.EMBEDDING_DIM,
    }


def _validate_vectors(vectors, expected_count: int) -> None:
    if len(vectors) != expected_count:
        raise ValueError(f"Embedding 返回数量不符：预期 {expected_count}，实际 {len(vectors)}")
    for index, vector in enumerate(vectors):
        if len(vector) != REQUIRED_DIMENSIONS:
            raise ValueError(f"第 {index + 1} 个向量维度不符，需要 1024 维")
        try:
            finite = all(math.isfinite(value) for value in vector)
        except (TypeError, ValueError) as exc:
            raise ValueError("Embedding 向量包含非数值数据") from exc
        if not finite:
            raise ValueError("Embedding 向量包含 NaN 或无穷值")


def rebuild_embeddings(conn, embed_batch, batch_size: int = 20, report=print) -> int:
    """先生成连接私有的临时向量，再原子替换全部活动向量及模型记录。

    conn 应使用 autocommit=True。模型请求在事务外执行，ECS 内存中只保留
    一批文本和向量；临时数据保存在 PostgreSQL，连接关闭后自动清理。
    """
    if batch_size <= 0:
        raise ValueError("batch_size 必须大于 0")
    _check_dimensions(conn)
    db.ensure_embedding_config_table(conn)
    original_config = db.read_embedding_config(conn)
    total, maximum_id = conn.execute(
        "SELECT COUNT(*), COALESCE(MAX(id), 0) FROM chunks"
    ).fetchone()

    # 名称仅由内部 UUID 构成，不插入用户输入，也不覆盖现有业务表。
    stage = f'pg_temp."embedding_rebuild_{uuid4().hex}"'
    conn.execute(
        f"""
        CREATE TEMP TABLE {stage} (
            id INTEGER PRIMARY KEY,
            document_id INTEGER NOT NULL,
            content TEXT NOT NULL,
            embedding vector(1024) NOT NULL
        ) ON COMMIT PRESERVE ROWS
        """
    )

    processed = 0
    last_id = 0
    while True:
        rows = conn.execute(
            """
            SELECT id, document_id, content FROM chunks
            WHERE id > %s AND id <= %s ORDER BY id LIMIT %s
            """,
            (last_id, maximum_id, batch_size),
        ).fetchall()
        if not rows:
            break

        vectors = embed_batch([row[2] for row in rows])
        _validate_vectors(vectors, len(rows))
        with conn.transaction():
            for (chunk_id, document_id, content), vector in zip(rows, vectors):
                conn.execute(
                    f"INSERT INTO {stage} (id, document_id, content, embedding) "
                    "VALUES (%s, %s, %s, %s)",
                    (chunk_id, document_id, content, vector),
                )
        processed += len(rows)
        last_id = rows[-1][0]
        report(f"已生成 {processed}/{total} 个片段向量，尚未替换活动数据")

    with conn.transaction():
        # 与运行时先校验模型记录、再写文档的锁顺序一致，避免迁移与上传死锁。
        conn.execute("LOCK TABLE rag_embedding_config IN EXCLUSIVE MODE")
        # 阻止最终校验到提交之间发生上传、删除或原文修改；普通查询仍可读取。
        conn.execute("LOCK TABLE documents, chunks IN SHARE ROW EXCLUSIVE MODE")
        _check_dimensions(conn)
        if db.read_embedding_config(conn) != original_config:
            raise RuntimeError("重建期间模型配置已变化，取消提交；活动向量保持原样")
        changed = conn.execute(
            f"""
            SELECT EXISTS (
                SELECT 1 FROM chunks AS c
                FULL OUTER JOIN {stage} AS s ON c.id = s.id
                WHERE c.id IS NULL OR s.id IS NULL
                   OR c.document_id IS DISTINCT FROM s.document_id
                   OR c.content IS DISTINCT FROM s.content
            )
            """
        ).fetchone()[0]
        if changed:
            raise RuntimeError("重建期间文档分块发生增删改，取消提交；请停止文档写入后重试")
        result = conn.execute(
            f"""
            UPDATE chunks AS c SET embedding = s.embedding
            FROM {stage} AS s WHERE c.id = s.id
            """
        )
        if result.rowcount != processed:
            raise RuntimeError("向量更新数量不符，取消提交")
        db.write_embedding_config(conn)

    report(f"重建完成：已原子替换 {processed} 个向量，模型为 {db.EMBEDDING_MODEL}")
    return processed


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="调用模型并原子替换向量（会消耗模型额度）")
    parser.add_argument("--batch-size", type=int, default=20, help="每批读取片段数，默认 20")
    args = parser.parse_args(argv)
    if args.batch_size <= 0:
        parser.error("--batch-size 必须大于 0")

    try:
        with db.get_conn() as conn:
            info = inspect_database(conn)
            current = info["current_config"]
            print(f"目标模型：{info['target_model']}，维度：{info['target_dimensions']}")
            print(f"当前模型记录：{current if current else '未登记（已有向量不可直接认定属于新模型）'}")
            print(f"文档：{info['documents']}，分块：{info['chunks']}")
            if not args.apply:
                print("只读检查完成：未调用模型、未修改数据库。执行重建需显式添加 --apply。")
                return 0

            # 干运行不会初始化模型客户端，也不要求可用 API Key。
            embed_batch = importlib.import_module("rag").embed_texts
            rebuild_embeddings(conn, embed_batch, args.batch_size)
        return 0
    except Exception as exc:
        print(f"向量重建失败：{exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
