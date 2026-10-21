"""
M2 · FastAPI 后端（RAG）
- 文档管理： POST/GET /api/documents，DELETE /api/documents/{id}
- 问答：     POST /api/chat/stream  先检索知识库，再基于片段生成回答，并回传来源
使用 OpenAI 兼容接口，可对接 OpenAI / DeepSeek / 通义 / Kimi / 本地 Ollama。
"""
import os
import json

from dotenv import load_dotenv

load_dotenv()  # 必须在导入 db/rag 前加载，保证环境变量就绪

from fastapi import FastAPI, UploadFile, File, HTTPException  # noqa: E402
from fastapi.middleware.cors import CORSMiddleware  # noqa: E402
from fastapi.responses import StreamingResponse  # noqa: E402
from pydantic import BaseModel  # noqa: E402
from openai import OpenAI  # noqa: E402

import rag  # noqa: E402
import rerank  # noqa: E402
from db import init_db  # noqa: E402

MODEL_NAME = os.getenv("MODEL_NAME", "qwen3.8-27b")
QWEN_ENABLE_THINKING = os.getenv("QWEN_ENABLE_THINKING", "false").lower() == "true"
TOP_K = int(os.getenv("TOP_K", "4"))
CANDIDATE_K = int(os.getenv("CANDIDATE_K", "20"))
CONDENSE_QUERY = os.getenv("CONDENSE_QUERY", "true").lower() == "true"
HISTORY_TURNS = int(os.getenv("HISTORY_TURNS", "6"))  # 传给模型的最近对话轮数上限

client = OpenAI(
    api_key=os.getenv("OPENAI_API_KEY", ""),
    base_url=os.getenv("OPENAI_BASE_URL", "https://dashscope.aliyuncs.com/compatible-mode/v1"),
)

app = FastAPI(title="AI Chat M2 · RAG")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
def _startup():
    init_db()


class Turn(BaseModel):
    role: str  # "user" | "assistant"
    content: str


class ChatRequest(BaseModel):
    message: str
    history: list[Turn] = []  # 之前的对话（不含本轮 message）


RAG_SYSTEM_PROMPT = """你是一个基于知识库的中文问答助手。
请**仅根据**下面提供的【参考资料】回答用户问题，回答简洁准确。
如果参考资料中没有相关信息，就直接说"根据现有资料我无法回答这个问题"，不要编造。"""


@app.get("/api/health")
def health():
    return {
        "status": "ok",
        "model": MODEL_NAME,
        "embedding_model": rag.EMBEDDING_MODEL,
        "embedding_dimensions": rag.EMBEDDING_DIM,
    }


# ---------- 文档管理 ----------
@app.post("/api/documents")
async def upload_document(file: UploadFile = File(...)):
    raw = await file.read()
    try:
        text = rag.parse_file(file.filename or "unnamed", raw)
        info = rag.add_document(file.filename or "unnamed", text)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=str(e))
    return info


@app.get("/api/documents")
def get_documents():
    return rag.list_documents()


@app.delete("/api/documents/{doc_id}")
def remove_document(doc_id: int):
    rag.delete_document(doc_id)
    return {"deleted": doc_id}


# ---------- RAG 问答 ----------
def build_prompt(question: str, contexts: list[dict]) -> str:
    blocks = []
    for i, c in enumerate(contexts, 1):
        blocks.append(f"[资料{i}·来自 {c['filename']}]\n{c['content']}")
    joined = "\n\n".join(blocks) if blocks else "（知识库为空）"
    return f"【参考资料】\n{joined}\n\n【用户问题】\n{question}"


def condense_query(question: str, history: list[Turn]) -> str:
    """多轮场景下，把带指代的追问改写成可独立检索的完整问题。
    例如历史聊到"RAG"，用户问"它的缺点是？"→ 改写为"RAG 的缺点是？"。
    """
    if not history or not CONDENSE_QUERY:
        return question
    convo = "\n".join(f"{t.role}: {t.content}" for t in history[-HISTORY_TURNS:])
    try:
        stream = client.chat.completions.create(
            model=MODEL_NAME,
            messages=[
                {
                    "role": "system",
                    "content": "根据对话历史，把用户最新问题改写成一个不依赖上下文、可独立用于检索的完整问题。只输出改写后的问题本身，不要解释。若问题本身已完整，原样输出。",
                },
                {"role": "user", "content": f"对话历史：\n{convo}\n\n最新问题：{question}"},
            ],
            temperature=0,
            stream=True,
            **({"extra_body": {"enable_thinking": False}} if MODEL_NAME == "qwen3.8-27b" else {}),
        )
        with stream:
            rewritten = "".join(
                chunk.choices[0].delta.content or "" for chunk in stream if chunk.choices
            ).strip()
        return rewritten or question
    except Exception:  # noqa: BLE001  改写失败就用原问题
        return question


@app.post("/api/chat/stream")
def chat_stream(req: ChatRequest):
    """多轮记忆 + 追问改写 + 召回重排，再流式生成回答。"""

    def event_generator():
        try:
            # 1) 追问改写：让检索用的 query 独立于上下文
            search_query = condense_query(req.message, req.history)

            # 2) 召回更多候选 -> 3) 重排精排取 Top-K
            candidates = rag.retrieve_candidates(search_query, CANDIDATE_K)
            contexts = rerank.rerank(search_query, candidates, TOP_K)

            sources = [
                {
                    "filename": c["filename"],
                    "score": round(c.get("rerank_score", c["score"]), 3),
                }
                for c in contexts
            ]
            meta = {"sources": sources}
            if search_query != req.message:
                meta["rewritten_query"] = search_query
            yield f"data: {json.dumps(meta, ensure_ascii=False)}\n\n"

            # 4) 组装消息：system + 最近历史 + 带参考资料的本轮问题
            messages = [{"role": "system", "content": RAG_SYSTEM_PROMPT}]
            for t in req.history[-HISTORY_TURNS:]:
                messages.append({"role": t.role, "content": t.content})
            messages.append({"role": "user", "content": build_prompt(req.message, contexts)})

            stream = client.chat.completions.create(
                model=MODEL_NAME, messages=messages, stream=True,
                **({"extra_body": {"enable_thinking": QWEN_ENABLE_THINKING}}
                   if MODEL_NAME == "qwen3.8-27b" else {}),
            )
            with stream:
                for chunk in stream:
                    if not chunk.choices:
                        continue
                    delta = chunk.choices[0].delta.content or ""
                    if delta:
                        yield f"data: {json.dumps({'delta': delta}, ensure_ascii=False)}\n\n"
            yield "data: [DONE]\n\n"
        except Exception as e:  # noqa: BLE001
            yield f"data: {json.dumps({'error': str(e)}, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)
