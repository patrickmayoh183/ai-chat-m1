"""Offline contract tests for the Qwen chat and embedding clients.

All API requests and database operations are mocked.  Importing this module
also disables dotenv loading, so the suite never loads local credentials.
"""

import importlib
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import MagicMock, patch

from openai.types import CreateEmbeddingResponse, Embedding
from openai.types.chat import ChatCompletionChunk


BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

with patch.dict(
    os.environ,
    {
        "SYSTEMROOT": os.environ.get("SYSTEMROOT", r"C:\Windows"),
        "OPENAI_API_KEY": "offline-test-key",
        "OPENAI_BASE_URL": "http://127.0.0.1:1/v1",
        "EMBEDDING_API_KEY": "offline-test-key",
        "EMBEDDING_BASE_URL": "http://127.0.0.1:1/v1",
        "MODEL_NAME": "qwen3.8-27b",
        "EMBEDDING_MODEL": "qwen3.7-text-embedding-flash",
        "EMBEDDING_DIM": "1024",
        "QWEN_ENABLE_THINKING": "false",
    },
    clear=True,
), patch("dotenv.load_dotenv", return_value=False):
    db = importlib.import_module("db")
    rag = importlib.import_module("rag")
    main = importlib.import_module("main")


def embedding_response(rows):
    return CreateEmbeddingResponse(
        data=[
            Embedding(index=index, embedding=vector, object="embedding")
            for index, vector in rows
        ],
        model="qwen3.7-text-embedding-flash",
        object="list",
        usage={"prompt_tokens": 0, "total_tokens": 0},
    )


def chat_chunk(content=None, *, no_choices=False, reasoning=None):
    delta = {"content": content}
    if reasoning is not None:
        delta["reasoning_content"] = reasoning
    return ChatCompletionChunk(
        id="offline-chunk",
        created=0,
        model="qwen3.8-27b",
        object="chat.completion.chunk",
        choices=[] if no_choices else [
            {"index": 0, "delta": delta, "finish_reason": None}
        ],
    )


def mock_stream(chunks):
    stream = MagicMock()
    stream.__enter__.return_value = stream
    stream.__exit__.return_value = False
    stream.__iter__.return_value = iter(chunks)
    return stream


class EmbeddingClientTests(unittest.TestCase):
    def setUp(self):
        self.config = patch.multiple(
            rag,
            EMBEDDING_MODEL="qwen3.7-text-embedding-flash",
            EMBEDDING_DIM=3,
            EMBED_BATCH=20,
        )
        self.config.start()
        self.addCleanup(self.config.stop)

    def test_batches_twenty_items_and_restores_response_index_order(self):
        texts = [f"document-{i}" for i in range(43)]

        def respond(**kwargs):
            batch = kwargs["input"]
            return embedding_response([
                (index, [float(text.rsplit("-", 1)[1]), 0.0, 1.0])
                for index, text in reversed(list(enumerate(batch)))
            ])

        with patch.object(rag.client.embeddings, "create", side_effect=respond) as create:
            result = rag.embed_texts(texts)

        self.assertEqual([len(call.kwargs["input"]) for call in create.call_args_list], [20, 20, 3])
        self.assertEqual([vector[0] for vector in result], list(range(43)))
        for call in create.call_args_list:
            self.assertEqual(call.kwargs["model"], "qwen3.7-text-embedding-flash")
            self.assertEqual(call.kwargs["encoding_format"], "float")

    def test_rejects_missing_or_duplicate_response_indices(self):
        invalid_rows = {
            "missing": [(0, [0.0, 0.0, 1.0])],
            "duplicate": [(0, [0.0, 0.0, 1.0]), (0, [1.0, 0.0, 0.0])],
            "out_of_range": [(0, [0.0, 0.0, 1.0]), (2, [1.0, 0.0, 0.0])],
        }
        for label, rows in invalid_rows.items():
            with self.subTest(label=label), patch.object(
                rag.client.embeddings, "create", return_value=embedding_response(rows)
            ):
                with self.assertRaisesRegex(ValueError, "index"):
                    rag.embed_texts(["first", "second"])

    def test_rejects_wrong_dimensions_and_nonfinite_values(self):
        invalid_vectors = {
            "short": [1.0, 2.0],
            "long": [1.0, 2.0, 3.0, 4.0],
            "nan": [1.0, float("nan"), 0.0],
            "infinity": [1.0, float("inf"), 0.0],
        }
        for label, vector in invalid_vectors.items():
            with self.subTest(label=label), patch.object(
                rag.client.embeddings, "create",
                return_value=embedding_response([(0, vector)]),
            ):
                with self.assertRaisesRegex(ValueError, "3.*有限"):
                    rag.embed_texts(["document"])

    def test_empty_input_does_not_call_embedding_service(self):
        with patch.object(rag.client.embeddings, "create") as create:
            self.assertEqual(rag.embed_texts([]), [])
        create.assert_not_called()


class ChatClientTests(unittest.TestCase):
    def setUp(self):
        self.config = patch.multiple(
            main, MODEL_NAME="qwen3.8-27b", QWEN_ENABLE_THINKING=False,
            CONDENSE_QUERY=True,
        )
        self.config.start()
        self.addCleanup(self.config.stop)
        self.history = [main.Turn(role="user", content="什么是 RAG？")]

    def test_condense_streams_only_content_and_disables_thinking(self):
        stream = mock_stream([
            chat_chunk(no_choices=True),
            chat_chunk(reasoning="private reasoning"),
            chat_chunk(" RAG 的"),
            chat_chunk("局限是什么？ "),
        ])
        with patch.object(main.client.chat.completions, "create", return_value=stream) as create:
            result = main.condense_query("它的局限呢？", self.history)

        self.assertEqual(result, "RAG 的局限是什么？")
        self.assertEqual(create.call_args.kwargs["model"], "qwen3.8-27b")
        self.assertTrue(create.call_args.kwargs["stream"])
        self.assertEqual(create.call_args.kwargs["extra_body"], {"enable_thinking": False})
        self.assertEqual(create.call_args.kwargs["temperature"], 0)
        stream.__exit__.assert_called_once()

    def test_condense_falls_back_on_request_or_stream_error(self):
        original = "它的局限呢？"
        with patch.object(
            main.client.chat.completions, "create", side_effect=RuntimeError("offline failure")
        ):
            self.assertEqual(main.condense_query(original, self.history), original)

        def broken_chunks():
            yield chat_chunk("partial rewrite")
            raise RuntimeError("stream interrupted")

        stream = mock_stream(broken_chunks())
        with patch.object(main.client.chat.completions, "create", return_value=stream):
            self.assertEqual(main.condense_query(original, self.history), original)
        stream.__exit__.assert_called_once()

    def test_condense_falls_back_when_stream_has_no_answer(self):
        stream = mock_stream([
            chat_chunk(no_choices=True), chat_chunk(reasoning="reasoning only"),
        ])
        with patch.object(main.client.chat.completions, "create", return_value=stream):
            self.assertEqual(main.condense_query("它的局限呢？", self.history), "它的局限呢？")

    def test_no_history_skips_condense_call(self):
        with patch.object(main.client.chat.completions, "create") as create:
            self.assertEqual(main.condense_query("什么是 RAG？", []), "什么是 RAG？")
        create.assert_not_called()

    def test_sse_ignores_empty_choices_and_reasoning_then_completes(self):
        context = {"filename": "guide.md", "content": "RAG 结合检索与生成。", "score": 0.81234}
        stream = mock_stream([
            chat_chunk(no_choices=True),
            chat_chunk(reasoning="private reasoning"),
            chat_chunk("RAG 结合"),
            chat_chunk("检索与生成。"),
            chat_chunk(no_choices=True),
        ])
        with patch.object(rag, "retrieve_candidates", return_value=[context]), patch.object(
            main.rerank, "rerank", return_value=[context]
        ), patch.object(main.client.chat.completions, "create", return_value=stream) as create, patch.object(
            main, "StreamingResponse"
        ) as response_factory:
            main.chat_stream(main.ChatRequest(message="什么是 RAG？"))
            # Consume the business generator directly; ASGI thread-pool scheduling
            # is unrelated to provider chunk handling and is not needed offline.
            events = list(response_factory.call_args.args[0])

        self.assertEqual(response_factory.call_args.kwargs["media_type"], "text/event-stream")
        self.assertEqual(events[-1], "data: [DONE]\n\n")
        payloads = [json.loads(event.removeprefix("data: ").strip()) for event in events[:-1]]
        self.assertEqual(payloads[0], {"sources": [{"filename": "guide.md", "score": 0.812}]})
        self.assertEqual(payloads[1:], [{"delta": "RAG 结合"}, {"delta": "检索与生成。"}])
        self.assertEqual(create.call_args.kwargs["model"], "qwen3.8-27b")
        self.assertEqual(create.call_args.kwargs["extra_body"], {"enable_thinking": False})
        self.assertTrue(create.call_args.kwargs["stream"])
        stream.__exit__.assert_called_once()


class EmbeddingIdentityTests(unittest.TestCase):
    def setUp(self):
        self.config = patch.multiple(
            db, EMBEDDING_MODEL="qwen3.7-text-embedding-flash", EMBEDDING_DIM=1024,
        )
        self.config.start()
        self.addCleanup(self.config.stop)

    def test_unmarked_nonempty_legacy_database_is_rejected(self):
        conn = MagicMock()
        conn.execute.return_value.fetchone.return_value = (True,)
        with patch.object(db, "read_embedding_config", return_value=None), patch.object(
            db, "write_embedding_config"
        ) as write:
            with self.assertRaisesRegex(db.EmbeddingConfigurationError, "未标记模型"):
                db.assert_embedding_compatible(conn, initialize_empty=True)
        write.assert_not_called()

    def test_different_model_is_rejected_even_with_same_dimensions(self):
        conn = MagicMock()
        with patch.object(db, "read_embedding_config", return_value=("text-embedding-v3", 1024)), patch.object(
            db, "write_embedding_config"
        ) as write:
            with self.assertRaisesRegex(db.EmbeddingConfigurationError, "不能混用"):
                db.assert_embedding_compatible(conn)
        write.assert_not_called()

    def test_matching_model_and_dimensions_are_accepted(self):
        conn = MagicMock()
        with patch.object(
            db, "read_embedding_config", return_value=("qwen3.7-text-embedding-flash", 1024)
        ) as read, patch.object(db, "write_embedding_config") as write:
            db.assert_embedding_compatible(conn)
        read.assert_called_once_with(conn, lock=True)
        conn.execute.assert_not_called()
        write.assert_not_called()

    def test_dimension_mismatch_is_rejected(self):
        with patch.object(
            db, "read_embedding_config", return_value=("qwen3.7-text-embedding-flash", 512)
        ):
            with self.assertRaises(db.EmbeddingConfigurationError):
                db.assert_embedding_compatible(MagicMock())

    def test_new_empty_database_can_initialize_model_identity(self):
        conn = MagicMock()
        conn.execute.return_value.fetchone.return_value = (False,)
        with patch.object(db, "read_embedding_config", return_value=None), patch.object(
            db, "write_embedding_config"
        ) as write:
            db.assert_embedding_compatible(conn, initialize_empty=True)
        write.assert_called_once_with(conn)


class DocumentWriteTests(unittest.TestCase):
    def test_incompatible_database_is_rejected_before_paid_embedding_call(self):
        conn = MagicMock()
        conn.__enter__.return_value = conn
        with patch.object(rag, "get_conn", return_value=conn), patch.object(
            rag, "assert_embedding_compatible", side_effect=db.EmbeddingConfigurationError("rebuild required")
        ), patch.object(rag, "embed_texts") as embed:
            with self.assertRaises(db.EmbeddingConfigurationError):
                rag.add_document("guide.md", "some text")
        embed.assert_not_called()
        conn.execute.assert_not_called()

    def test_failed_chunk_insert_exits_explicit_transaction_with_error(self):
        conn = MagicMock()
        conn.__enter__.return_value = conn
        conn.execute.return_value.fetchone.return_value = (7,)
        transaction = conn.transaction.return_value
        transaction.__exit__.return_value = False
        cursor = conn.cursor.return_value.__enter__.return_value
        failure = RuntimeError("second chunk failed")
        cursor.execute.side_effect = [None, failure]
        with patch.object(rag, "get_conn", return_value=conn), patch.object(
            rag, "assert_embedding_compatible"
        ), patch.object(rag, "chunk_text", return_value=["first", "second"]), patch.object(
            rag, "embed_texts", return_value=[[1.0, 0.0], [0.0, 1.0]]
        ):
            with self.assertRaisesRegex(RuntimeError, "second chunk failed"):
                rag.add_document("guide.md", "some text")

        conn.transaction.assert_called_once_with()
        transaction.__enter__.assert_called_once()
        exception_type, exception, _ = transaction.__exit__.call_args.args
        self.assertIs(exception_type, RuntimeError)
        self.assertIs(exception, failure)


if __name__ == "__main__":
    unittest.main()
