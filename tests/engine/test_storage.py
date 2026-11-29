"""Storage abstraction tests (PLAN M2-8): local and fsspec memory:// paths.

The fsspec cases use the ``memory://`` scheme so the S3 code path is covered
without credentials; they skip when the optional ``s3`` extra is not
installed (``uv sync --extra s3``).
"""

from __future__ import annotations

import pytest

from common.exporters.storage import Storage

# -- local filesystem (always runs) -----------------------------------------


def test_local_round_trip(tmp_path):
    store = Storage(str(tmp_path))
    store.write_text("a/b/c.txt", "hello")
    assert store.exists("a/b/c.txt")
    assert store.read_text("a/b/c.txt") == "hello"
    assert store.list_dir("a/b") == ["a/b/c.txt"]
    store.write_text("a/b/c.txt", "world")
    assert store.read_text("a/b/c.txt") == "world"
    store.remove("a/b/c.txt")
    assert not store.exists("a/b/c.txt")


def test_local_append_creates_then_extends(tmp_path):
    store = Storage(str(tmp_path))
    store.append_text("log.ndjson", "one\n")
    store.append_text("log.ndjson", "two\n")
    assert store.read_text("log.ndjson") == "one\ntwo\n"


def test_local_path_join(tmp_path):
    store = Storage(str(tmp_path))
    assert store.path("x/y.txt") == str(tmp_path / "x" / "y.txt")


def test_local_path_raises_for_remote():
    pytest.importorskip("fsspec", reason="optional s3 extra not installed")
    store = Storage("memory://x")
    with pytest.raises(ValueError):
        store.local_path("a.txt")


# -- fsspec memory:// (the S3 code path; needs the optional extra) -------------


def _memory_store(prefix: str) -> Storage:
    pytest.importorskip("fsspec", reason="optional s3 extra not installed")
    return Storage(f"memory://{prefix}")


def test_memory_scheme_round_trip():
    store = _memory_store("shd-test")
    store.write_text("a/b/c.txt", "hello")
    assert store.exists("a/b/c.txt")
    assert store.read_text("a/b/c.txt") == "hello"
    assert store.list_dir("a/b") == ["a/b/c.txt"]
    store.remove("a/b/c.txt")
    assert not store.exists("a/b/c.txt")


def test_memory_append():
    store = _memory_store("shd-test2")
    store.append_text("log.ndjson", "one\n")
    store.append_text("log.ndjson", "two\n")
    assert store.read_text("log.ndjson") == "one\ntwo\n"


def test_memory_write_bytes_atomic_semantics():
    store = _memory_store("shd-test3")
    store.write_bytes("bin.parquet", b"\x00\x01")
    assert store.read_bytes("bin.parquet") == b"\x00\x01"


def test_remote_root_needs_fsspec(monkeypatch):
    import builtins

    real_import = builtins.__import__

    def no_fsspec(name, *args, **kwargs):
        if name == "fsspec":
            raise ImportError("no fsspec")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", no_fsspec)
    with pytest.raises(RuntimeError, match="optional fsspec extra"):
        Storage("s3://bucket/prefix")
