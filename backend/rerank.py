"""
重排序（Rerank）：召回 -> 重排 -> 取 Top-K。
向量召回追求"广"，重排追求"准"。三种策略，用 RERANK_PROVIDER 切换：
- none    ：不重排，直接取向量分 Top-K（基线）
- keyword ：向量分 + 关键词重合度 的混合重排（零配置，默认）
- api     ：调用外部 rerank 模型（Jina / DashScope gte-rerank 等，最准）
"""
import os
import re

import httpx

RERANK_PROVIDER = os.getenv("RERANK_PROVIDER", "keyword").lower()
VECTOR_WEIGHT = float(os.getenv("RERANK_VECTOR_WEIGHT", "0.5"))  # keyword 策略里向量分权重

# 外部 rerank API（api 策略用）
RERANK_API_URL = os.getenv("RERANK_API_URL", "https://api.jina.ai/v1/rerank")
RERANK_API_KEY = os.getenv("RERANK_API_KEY", "")
RERANK_MODEL = os.getenv("RERANK_MODEL", "jina-reranker-v2-base-multilingual")


def rerank(query: str, candidates: list[dict], top_k: int) -> list[dict]:
    """candidates 需含 content 与 score(向量相似度)。返回重排后的 Top-K。"""
    if not candidates:
        return []
    if RERANK_PROVIDER == "none":
        return candidates[:top_k]
    if RERANK_PROVIDER == "api":
        try:
            return _api_rerank(query, candidates, top_k)
        except Exception:  # noqa: BLE001  API 失败则回退关键词重排
            return _keyword_rerank(query, candidates, top_k)
    return _keyword_rerank(query, candidates, top_k)


# ---------- keyword 混合重排 ----------
def _tokenize(text: str) -> set[str]:
    """轻量分词：英文数字按词，中文按相邻二字组(bigram)。"""
    text = text.lower()
    tokens = set(re.findall(r"[a-z0-9]+", text))
    zh = re.findall(r"[一-鿿]", text)
    tokens.update("".join(pair) for pair in zip(zh, zh[1:]))  # 二字组
    return tokens


def _minmax(values: list[float]) -> list[float]:
    lo, hi = min(values), max(values)
    if hi - lo < 1e-9:
        return [1.0 for _ in values]
    return [(v - lo) / (hi - lo) for v in values]


def _keyword_rerank(query: str, candidates: list[dict], top_k: int) -> list[dict]:
    q_tokens = _tokenize(query)
    vec_scores = _minmax([c["score"] for c in candidates])
    kw_raw = []
    for c in candidates:
        c_tokens = _tokenize(c["content"])
        overlap = len(q_tokens & c_tokens) / (len(q_tokens) or 1)
        kw_raw.append(overlap)
    kw_scores = _minmax(kw_raw)

    ranked = []
    for c, v, k in zip(candidates, vec_scores, kw_scores):
        hybrid = VECTOR_WEIGHT * v + (1 - VECTOR_WEIGHT) * k
        ranked.append({**c, "rerank_score": round(hybrid, 4)})
    ranked.sort(key=lambda x: x["rerank_score"], reverse=True)
    return ranked[:top_k]


# ---------- 外部 rerank API（Jina 兼容格式） ----------
def _api_rerank(query: str, candidates: list[dict], top_k: int) -> list[dict]:
    resp = httpx.post(
        RERANK_API_URL,
        headers={"Authorization": f"Bearer {RERANK_API_KEY}"},
        json={
            "model": RERANK_MODEL,
            "query": query,
            "documents": [c["content"] for c in candidates],
            "top_n": top_k,
        },
        timeout=30,
    )
    resp.raise_for_status()
    results = resp.json()["results"]  # [{index, relevance_score}, ...]
    out = []
    for r in results:
        c = candidates[r["index"]]
        out.append({**c, "rerank_score": round(float(r["relevance_score"]), 4)})
    return out[:top_k]
