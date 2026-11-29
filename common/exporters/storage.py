"""Storage abstraction (PLAN M2-8, D-7): local filesystem or fsspec.

Local paths are the required mode. Any root URL with a scheme (``s3://``,
``memory://``, ...) goes through fsspec when the optional extra is installed.
All writes are atomic on the local filesystem (tmp + ``os.replace``) so a
crash never leaves a half-written data file.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import BinaryIO, TextIO
from urllib.parse import urlparse


class Storage:
    """A root-anchored file store with atomic writes."""

    def __init__(self, root: str) -> None:
        self.root = root.rstrip("/") if root else ""
        self.scheme = urlparse(root).scheme if "://" in root else ""
        if self.scheme and self.scheme != "file":
            try:
                import fsspec
            except ImportError as exc:  # pragma: no cover - extra not installed
                raise RuntimeError(
                    f"root {root!r} needs the optional fsspec extra: uv sync --extra s3"
                ) from exc
            self._fs = fsspec.filesystem(self.scheme)
        else:
            self._fs = None
            if self.scheme == "file":
                self.root = urlparse(root).path.rstrip("/")

    # -- path joining ------------------------------------------------------

    def path(self, rel: str) -> str:
        if self._fs is not None:
            return f"{self.root}/{rel.lstrip('/')}" if self.root else rel.lstrip("/")
        return str(Path(self.root) / rel.lstrip("/")) if self.root else rel.lstrip("/")

    def local_path(self, rel: str) -> Path:
        """A ``Path`` for local storage; raises for remote roots."""
        if self._fs is not None:
            raise ValueError("remote storage has no local path")
        return Path(self.path(rel))

    # -- primitives ---------------------------------------------------------

    def mkdirs(self, rel_dir: str) -> None:
        if self._fs is not None:
            self._fs.makedirs(self.path(rel_dir), exist_ok=True)
        else:
            Path(self.path(rel_dir)).mkdir(parents=True, exist_ok=True)

    def exists(self, rel: str) -> bool:
        if self._fs is not None:
            return self._fs.exists(self.path(rel))
        return Path(self.path(rel)).exists()

    def list_dir(self, rel_dir: str) -> list[str]:
        """Store-relative POSIX paths of the directory's direct children."""
        if self._fs is not None:
            import posixpath
            from urllib.parse import urlparse

            base = self.path(rel_dir)
            names: list[str] = []
            for entry in self._fs.ls(base):
                name = entry.get("name") if isinstance(entry, dict) else entry
                names.append(str(name))
            root = self.root if self.root else ""
            # fsspec reports paths without the scheme; the host part appears
            # both as netloc here and as a leading "/"-segment there.
            parsed = urlparse(root)
            variants = {root, parsed.path, f"/{parsed.netloc}" if parsed.netloc else ""}
            variants.discard("")
            out = []
            for name in names:
                rel = name
                for variant in sorted(variants, key=len, reverse=True):
                    if variant and name.startswith(variant + "/"):
                        rel = name[len(variant) :].lstrip("/")
                        break
                out.append(posixpath.normpath(rel))
            return sorted(out)
        p = Path(self.path(rel_dir))
        if not p.exists():
            return []
        base = Path(self.root) if self.root else Path(".")
        return sorted(str(child.relative_to(base)).replace("\\", "/") for child in p.iterdir())

    def write_bytes(self, rel: str, payload: bytes) -> None:
        """Write atomically (local) or best-effort (fsspec)."""
        if self._fs is not None:
            self._fs.pipe_file(self.path(rel), payload)
            return
        target = Path(self.path(rel))
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + ".tmp")
        tmp.write_bytes(payload)
        os.replace(tmp, target)

    def write_text(self, rel: str, text: str) -> None:
        self.write_bytes(rel, text.encode("utf-8"))

    def append_text(self, rel: str, text: str) -> None:
        """Append-only write (batch log); atomicity is per-append on local."""
        if self._fs is not None:
            with self._fs.open(self.path(rel), "a") as fh:  # type: ignore[union-attr]
                fh.write(text)
            return
        target = Path(self.path(rel))
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + ".tmp")
        tmp.write_text(text)
        if target.exists():
            with target.open("a") as dst, tmp.open("r") as src:
                shutil.copyfileobj(src, dst)
            tmp.unlink()
        else:
            os.replace(tmp, target)

    def read_bytes(self, rel: str) -> bytes:
        if self._fs is not None:
            return self._fs.cat_file(self.path(rel))  # type: ignore[union-attr]
        return Path(self.path(rel)).read_bytes()

    def read_text(self, rel: str) -> str:
        return self.read_bytes(rel).decode("utf-8")

    def read_json(self, rel: str) -> dict:
        import json

        return json.loads(self.read_text(rel))  # type: ignore[no-any-return]

    def open_binary(self, rel: str, mode: str = "rb") -> BinaryIO:
        if self._fs is not None:
            return self._fs.open(self.path(rel), mode)  # type: ignore[no-any-return,union-attr]
        path = Path(self.path(rel))
        if "w" in mode or "a" in mode:
            path.parent.mkdir(parents=True, exist_ok=True)
        return path.open(mode)

    def open_text(self, rel: str, mode: str = "r") -> TextIO:
        return self.open_binary(rel, mode if "b" not in mode else mode.replace("b", ""))

    def remove(self, rel: str) -> None:
        if self._fs is not None:
            self._fs.rm_file(self.path(rel))
        else:
            Path(self.path(rel)).unlink(missing_ok=True)

    def remove_tree(self, rel_dir: str) -> None:
        if self._fs is not None:
            self._fs.rm(self.path(rel_dir), recursive=True)
        else:
            shutil.rmtree(Path(self.path(rel_dir)), ignore_errors=True)
