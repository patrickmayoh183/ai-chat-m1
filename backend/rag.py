"""
RAG 核心：解析 → 切分 → Embedding → 入库 → 检索。
"""
import io
import math
import os

from openai import OpenAI
from pypdf import PdfReader

from db import EMBEDDING_DIM, EMBEDDING_MODEL, assert_embedding_compatible, get_conn

# Embedding 客户端：默认复用对话的 OPENAI_* 配置；
# 若单独设置 EMBEDDING_API_KEY / EMBEDDING_BASE_URL，则 Embedding 走独立服务商。
# （用于「DeepSeek 做对话 + 通义 DashScope 做 Embedding」这类混搭，
#   因为 DeepSeek 没有 Embedding 接口。）
client = OpenAI(
    api_key=os.getenv("EMBEDDING_API_KEY") or os.getenv("OPENAI_API_KEY", ""),
    base_url=os.getenv("EMBEDDING_BASE_URL") or os.getenv(
        "OPENAI_BASE_URL", "https://dashscope.aliyuncs.com/compatible-mode/v1"
    ),
)

CHUNK_SIZE = int(os.getenv("CHUNK_SIZE", "500"))
CHUNK_OVERLAP = int(os.getenv("CHUNK_OVERLAP", "80"))
TOP_K = int(os.getenv("TOP_K", "4"))
# 重排前先向量召回更多候选，交给 rerank 精排
CANDIDATE_K = int(os.getenv("CANDIDATE_K", "20"))


# ---------- 1. 解析 ----------
def parse_file(filename: str, raw: bytes) -> str:
    """把上传的文件读成纯文本。支持 PDF / Markdown / TXT。"""
    name = filename.lower()
    if name.endswith(".pdf"):
        reader = PdfReader(io.BytesIO(raw))
        return "\n".join(page.extract_text() or "" for page in reader.pages)
    # md / txt / 其它按 UTF-8 文本处理
    return raw.decode("utf-8", errors="ignore")


# ---------- 2. 切分 ----------
def chunk_text(text: str, size: int = CHUNK_SIZE, overlap: int = CHUNK_OVERLAP) -> list[str]:
    """按字符长度滑动窗口切分，带重叠以保留上下文。"""
    text = text.strip()
    if not text:
        return []
    chunks: list[str] = []
    start = 0
    n = len(text)
    while start < n:
        end = start + size
        chunk = text[start:end].strip()
        if chunk:
            chunks.append(chunk)
        if end >= n:
            break
        start = end - overlap  # 回退 overlap 个字符
    return chunks


# ---------- 3. Embedding ----------
# qwen3.7-text-embedding-flash 每次最多 20 条；旧版 v3 保守使用 10 条。
EMBED_BATCH = int(os.getenv(
    "EMBED_BATCH", "20" if EMBEDDING_MODEL == "qwen3.7-text-embedding-flash" else "10"
))
if EMBED_BATCH < 1 or (EMBEDDING_MODEL == "qwen3.7-text-embedding-flash" and EMBED_BATCH > 20):
    raise ValueError("EMBED_BATCH 必须为正整数；qwen3.7-text-embedding-flash 最大为 20")


def embed_texts(texts: list[str]) -> list[list[float]]:
    """批量向量化，按 EMBED_BATCH 分批以适配服务商上限。"""
    out: list[list[float]] = []
    for i in range(0, len(texts), EMBED_BATCH):
        batch = texts[i:i + EMBED_BATCH]
        resp = client.embeddings.create(
            model=EMBEDDING_MODEL, input=batch, encoding_format="float"
        )
        ordered = sorted(resp.data, key=lambda item: item.index)
        if [item.index for item in ordered] != list(range(len(batch))):
            raise ValueError("Embedding 返回条数或 index 不匹配，已取消入库")
        for item in ordered:
            vector = item.embedding
            try:
                valid = len(vector) == EMBEDDING_DIM and all(math.isfinite(value) for value in vector)
            except (TypeError, ValueError):
                valid = False
            if not valid:
                raise ValueError(f"Embedding 必须返回 {EMBEDDING_DIM} 维的有限数值向量")
            out.append(vector)
    return out


def embed_query(text: str) -> list[float]:
    return embed_texts([text])[0]


# ---------- 4. 入库 ----------
def add_document(filename: str, text: str) -> dict:
    """解析后的文本切分、向量化并写入数据库，返回文档信息。"""
    chunks = chunk_text(text)
    if not chunks:
        raise ValueError("文档内容为空或无法提取文本")

    # 先检查模型身份，避免旧库尚未迁移时产生无用的向量调用。
    with get_conn() as conn:
        assert_embedding_compatible(conn)
    embeddings = embed_texts(chunks)

    with get_conn() as conn:
        with conn.transaction():
            assert_embedding_compatible(conn)
            doc_id = conn.execute(
                "INSERT INTO documents (filename, chunk_count) VALUES (%s, %s) RETURNING id",
                (filename, len(chunks)),
            ).fetchone()[0]

            with conn.cursor() as cur:
                for content, emb in zip(chunks, embeddings):
                    cur.execute(
                        "INSERT INTO chunks (document_id, content, embedding) VALUES (%s, %s, %s)",
                        (doc_id, content, emb),
                    )

    return {"id": doc_id, "filename": filename, "chunk_count": len(chunks)}


# ---------- 5. 检索 ----------
def retrieve(query: str, k: int = TOP_K) -> list[dict]:
    """向量检索 Top-K 相关片段。用余弦距离(<=>)排序。"""
    return retrieve_candidates(query, k)


def retrieve_candidates(query: str, k: int = CANDIDATE_K) -> list[dict]:
    """向量召回 Top-k 候选（k 通常较大，供重排精排使用）。"""
    with get_conn() as conn:
        assert_embedding_compatible(conn)
    q_emb = embed_query(query)
    with get_conn() as conn:
        with conn.transaction():
            assert_embedding_compatible(conn)
            rows = conn.execute(
                """
                SELECT c.content, d.filename, 1 - (c.embedding <=> %s::vector) AS score
                FROM chunks c
                JOIN documents d ON d.id = c.document_id
                ORDER BY c.embedding <=> %s::vector
                LIMIT %s
                """,
                (q_emb, q_emb, k),
            ).fetchall()
    return [{"content": r[0], "filename": r[1], "score": float(r[2])} for r in rows]


# ---------- 文档管理 ----------
def list_documents() -> list[dict]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT id, filename, chunk_count, created_at FROM documents ORDER BY id DESC"
        ).fetchall()
    return [
        {"id": r[0], "filename": r[1], "chunk_count": r[2], "created_at": r[3].isoformat()}
        for r in rows
    ]


def delete_document(doc_id: int) -> None:
    with get_conn() as conn:
        conn.execute("DELETE FROM documents WHERE id = %s", (doc_id,))
