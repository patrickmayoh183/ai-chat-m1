"""离线验证重建的一致性；不需要数据库、API Key 或第三方依赖。"""
from contextlib import contextmanager, redirect_stdout
import copy
import importlib.util
import io
from pathlib import Path
import sys
from types import ModuleType
import unittest
from unittest.mock import Mock, patch


def _load_script():
    fake_db = ModuleType("db")
    fake_db.EMBEDDING_MODEL = "qwen3.7-text-embedding-flash"
    fake_db.EMBEDDING_DIM = 1024
    fake_db.embedding_column_type = lambda conn: conn.column_type
    fake_db.ensure_embedding_config_table = lambda conn: setattr(conn, "config_table_ensured", True)
    fake_db.read_embedding_config = lambda conn: conn.config

    def write_config(conn):
        conn.config = (fake_db.EMBEDDING_MODEL, fake_db.EMBEDDING_DIM)

    fake_db.write_embedding_config = write_config
    fake_dotenv = ModuleType("dotenv")
    fake_dotenv.load_dotenv = lambda: None
    spec = importlib.util.spec_from_file_location(
        "_offline_rebuild_embeddings", Path(__file__).resolve().parents[1] / "rebuild_embeddings.py"
    )
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {"db": fake_db, "dotenv": fake_dotenv}):
        spec.loader.exec_module(module)
    return module


script = _load_script()


class Result:
    def __init__(self, rows=(), rowcount=-1):
        self.rows = list(rows)
        self.rowcount = rowcount

    def fetchone(self):
        return self.rows[0]

    def fetchall(self):
        return self.rows


class FakeConnection:
    """记录活动写入，并模拟提交失败时 PostgreSQL 的事务回滚。"""
    def __init__(self):
        self.chunks = {
            chunk_id: [chunk_id, 10, f"片段 {chunk_id}", [float(chunk_id)] * 1024]
            for chunk_id in range(1, 4)
        }
        self.documents = {10: "测试文档"}
        self.stage = {}
        self.config = ("text-embedding-v3", 1024)
        self.column_type = "vector(1024)"
        self.config_table_ensured = False
        self.active_updates = 0
        self.fail_final_commit = False
        self.sql = []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    @contextmanager
    def transaction(self):
        chunks_before = copy.deepcopy(self.chunks)
        config_before = self.config
        updates_before = self.active_updates
        try:
            yield
            if self.fail_final_commit and self.active_updates > updates_before:
                raise RuntimeError("模拟提交失败")
        except BaseException:
            self.chunks = chunks_before
            self.config = config_before
            raise

    def execute(self, sql, params=None):
        query = " ".join(sql.split())
        self.sql.append(query)
        if query == "SELECT COUNT(*) FROM documents":
            return Result([(len(self.documents),)])
        if query == "SELECT COUNT(*) FROM chunks":
            return Result([(len(self.chunks),)])
        if query.startswith("SELECT COUNT(*), COALESCE(MAX(id), 0)"):
            return Result([(len(self.chunks), max(self.chunks, default=0))])
        if query.startswith("CREATE TEMP TABLE"):
            self.stage = {}
            return Result()
        if query.startswith("SELECT id, document_id, content FROM chunks"):
            last_id, maximum_id, batch_size = params
            rows = [tuple(row[:3]) for chunk_id, row in sorted(self.chunks.items())
                    if last_id < chunk_id <= maximum_id]
            return Result(rows[:batch_size])
        if query.startswith("INSERT INTO pg_temp."):
            self.stage[params[0]] = copy.deepcopy(list(params))
            return Result(rowcount=1)
        if query.startswith("LOCK TABLE"):
            return Result()
        if query.startswith("SELECT EXISTS"):
            active = {key: value[:3] for key, value in self.chunks.items()}
            staged = {key: value[:3] for key, value in self.stage.items()}
            return Result([(active != staged,)])
        if query.startswith("UPDATE chunks AS c SET embedding"):
            self.active_updates += 1
            for chunk_id, row in self.stage.items():
                self.chunks[chunk_id][3] = copy.deepcopy(row[3])
            return Result(rowcount=len(self.stage))
        raise AssertionError(f"未预期的 SQL：{query}")


def vectors(texts):
    return [[float(100 + int(text.split()[-1]))] * 1024 for text in texts]


class RebuildEmbeddingsTests(unittest.TestCase):
    def setUp(self):
        self.conn = FakeConnection()

    def rebuild(self, embed=vectors, batch_size=2):
        return script.rebuild_embeddings(self.conn, embed, batch_size, report=lambda _: None)

    def test_batch_failure_never_updates_active_vectors_or_config(self):
        original = copy.deepcopy(self.conn.chunks)
        calls = 0

        def fail_second_batch(texts):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise RuntimeError("模拟 Embedding API 失败")
            return vectors(texts)

        with self.assertRaisesRegex(RuntimeError, "API 失败"):
            self.rebuild(fail_second_batch)
        self.assertEqual(self.conn.chunks, original)
        self.assertEqual(self.conn.config, ("text-embedding-v3", 1024))
        self.assertEqual(self.conn.active_updates, 0)
        self.assertEqual(len(self.conn.stage), 2)

    def test_concurrent_content_document_id_insert_and_delete_reject_commit(self):
        mutations = {
            "content": lambda conn: conn.chunks[1].__setitem__(2, "修改后的原文"),
            "document_id": lambda conn: conn.chunks[1].__setitem__(1, 11),
            "insert": lambda conn: conn.chunks.__setitem__(4, [4, 10, "新片段", [4.0] * 1024]),
            "delete": lambda conn: conn.chunks.pop(1),
        }
        for name, mutate in mutations.items():
            with self.subTest(name=name):
                self.conn = FakeConnection()
                calls = 0

                def concurrent_change(texts):
                    nonlocal calls
                    calls += 1
                    if calls == 2:
                        mutate(self.conn)
                    return vectors(texts)

                with self.assertRaisesRegex(RuntimeError, "分块发生增删改"):
                    self.rebuild(concurrent_change)
                self.assertEqual(self.conn.active_updates, 0)
                self.assertEqual(self.conn.config, ("text-embedding-v3", 1024))

    def test_commit_failure_rolls_back_vectors_and_model_record(self):
        original = copy.deepcopy(self.conn.chunks)
        self.conn.fail_final_commit = True
        with self.assertRaisesRegex(RuntimeError, "模拟提交失败"):
            self.rebuild()
        self.assertEqual(self.conn.chunks, original)
        self.assertEqual(self.conn.config, ("text-embedding-v3", 1024))

    def test_success_preserves_ids_document_ids_and_original_text(self):
        original = {key: row[:3] for key, row in self.conn.chunks.items()}
        self.assertEqual(self.rebuild(), 3)
        self.assertEqual({key: row[:3] for key, row in self.conn.chunks.items()}, original)
        self.assertEqual(self.conn.chunks[1][3], [101.0] * 1024)
        self.assertEqual(self.conn.config, ("qwen3.7-text-embedding-flash", 1024))
        self.assertEqual(self.conn.active_updates, 1)
        self.assertEqual(
            [sql for sql in self.conn.sql if sql.startswith("LOCK TABLE")],
            [
                "LOCK TABLE rag_embedding_config IN EXCLUSIVE MODE",
                "LOCK TABLE documents, chunks IN SHARE ROW EXCLUSIVE MODE",
            ],
        )

    def test_changed_model_record_rejects_commit(self):
        def change_config(texts):
            self.conn.config = ("another-model", 1024)
            return vectors(texts)

        with self.assertRaisesRegex(RuntimeError, "模型配置已变化"):
            self.rebuild(change_config)
        self.assertEqual(self.conn.active_updates, 0)

    def test_invalid_embedding_results_never_update_active_vectors(self):
        invalid_results = {
            "missing": lambda texts: [],
            "dimension": lambda texts: [[1.0] * 1536 for _ in texts],
            "nan": lambda texts: [[float("nan")] * 1024 for _ in texts],
            "non_numeric": lambda texts: [["invalid"] * 1024 for _ in texts],
        }
        for name, embed in invalid_results.items():
            with self.subTest(name=name):
                self.conn = FakeConnection()
                with self.assertRaises(ValueError):
                    self.rebuild(embed)
                self.assertEqual(self.conn.active_updates, 0)

    def test_different_actual_dimension_fails_before_embedding(self):
        self.conn.column_type = "vector(1536)"
        embed = Mock()
        with self.assertRaisesRegex(ValueError, "实际类型"):
            self.rebuild(embed)
        embed.assert_not_called()
        self.assertFalse(self.conn.config_table_ensured)

    def test_dry_run_does_not_import_rag_or_write_database(self):
        with patch.object(script.db, "get_conn", return_value=self.conn, create=True), \
                patch.object(script.importlib, "import_module") as load_rag, \
                redirect_stdout(io.StringIO()):
            self.assertEqual(script.main([]), 0)
        load_rag.assert_not_called()
        self.assertFalse(self.conn.config_table_ensured)
        self.assertTrue(all(sql.startswith("SELECT") for sql in self.conn.sql))


if __name__ == "__main__":
    unittest.main()
