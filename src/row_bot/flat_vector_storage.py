"""The vector files of memory and document search: written, read within bounds, and searched, with numpy alone.

The format is a flat FAISS index, as every Row-Bot since the first wrote it, so older files and older versions keep
working. FAISS itself is not used: on a Mac its own OpenMP library next to torch's ended the process. Metadata,
fingerprints, publication and file ownership remain with the document and knowledge owners.
"""
from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import struct
from typing import BinaryIO, Literal

import numpy as np
from numpy.typing import NDArray

MAX_VECTOR_BYTES = 256 * 1024 * 1024
MAX_VECTOR_DIMENSION = 65536
MAX_VECTOR_COUNT = 1_000_000
_HEADER = struct.Struct("<4siqqq?iq")
Metric = Literal["l2", "inner_product"]
_KINDS: dict[Metric, tuple[bytes, int]] = {"l2": (b"IxF2", 1), "inner_product": (b"IxFI", 0)}
_UNUSED = 1 << 20  # FAISS writes this into the header's two unused fields.
_DISTANCE_ROWS = 2048


@dataclass(frozen=True)
class FlatVectors:
    dimension: int
    count: int
    metric: Metric
    vectors: NDArray[np.float32]


def decode_flat_vectors(
    data: bytes,
    *,
    expected_dimension: int | None = None,
    expected_count: int | None = None,
    expected_metric: Metric | None = None,
) -> FlatVectors:
    """Return a read-only numeric view; never invoke native deserialization.

    Invalid bytes raise ValueError. Non-bytes input raises TypeError. The
    returned view retains the immutable bytes, including for empty indexes.
    """
    if type(data) is not bytes:
        raise TypeError("Flat vector input must be immutable bytes")
    if len(data) > MAX_VECTOR_BYTES:
        raise ValueError("Vector file exceeds the safe read budget; rebuild required")
    if expected_dimension is not None and (
        type(expected_dimension) is not int
        or not 0 < expected_dimension <= MAX_VECTOR_DIMENSION
    ):
        raise ValueError("Invalid expected vector dimension")
    if expected_count is not None and (
        type(expected_count) is not int
        or not 0 <= expected_count <= MAX_VECTOR_COUNT
    ):
        raise ValueError("Invalid expected vector count")
    if expected_metric is not None and (
        type(expected_metric) is not str
        or expected_metric not in {"l2", "inner_product"}
    ):
        raise ValueError("Invalid expected vector metric")
    if len(data) < _HEADER.size:
        raise ValueError("Incomplete vector index; rebuild required")
    magic, dimension, total, _unused_a, _unused_b, trained, metric_code, size = _HEADER.unpack_from(data)
    metric = next((name for name, kind in _KINDS.items() if kind == (magic, metric_code)), None)
    if metric is None or not trained:
        raise ValueError("Unsupported vector index; rebuild required")
    if not 0 < dimension <= MAX_VECTOR_DIMENSION or not 0 <= total <= MAX_VECTOR_COUNT:
        raise ValueError("Invalid vector shape; rebuild required")
    if expected_dimension is not None and dimension != expected_dimension:
        raise ValueError("Vector dimension and embedding fingerprint disagree")
    if expected_count is not None and total != expected_count:
        raise ValueError("Vector count and segment manifest disagree")
    if expected_metric is not None and metric != expected_metric:
        raise ValueError("Vector metric and embedding fingerprint disagree")
    if size != dimension * total or len(data) != _HEADER.size + size * 4:
        raise ValueError("Vector shape and file size disagree; rebuild required")
    vectors = np.frombuffer(data, dtype="<f4", offset=_HEADER.size).reshape(total, dimension)
    if not np.isfinite(vectors).all():
        raise ValueError("Non-finite vector data; rebuild required")
    vectors.setflags(write=False)
    return FlatVectors(dimension, total, metric, vectors)


def read_at_most(handle: BinaryIO, limit: int) -> bytes:
    """A whole file, or one byte more than *limit* of a larger one. A read sets aside all the memory it asks for, so
    this asks for the file's size: 256 MB for every small index file made each search slow."""
    return handle.read(min(limit, os.fstat(handle.fileno()).st_size) + 1)


def write_flat_vectors(path: Path, vectors: NDArray[np.float32], metric: Metric) -> None:
    """Write a new file: never over another, and on the disk before this returns."""
    rows = np.ascontiguousarray(vectors, dtype="<f4")
    count, dimension = rows.shape
    magic, code = _KINDS[metric]
    with path.open("xb") as handle:
        handle.write(_HEADER.pack(magic, dimension, count, _UNUSED, _UNUSED, True, code, rows.size))
        handle.write(rows.data)
        handle.flush()
        os.fsync(handle.fileno())


def inner_products(vectors: NDArray[np.float32], query: NDArray[np.float32]) -> NDArray[np.float32]:
    """Each row's product with *query*. A row's result doesn't depend on its place, so equal rows score the same."""
    return np.einsum("ij,j->i", vectors, query)


def _squared_distances(vectors: NDArray[np.float32], query: NDArray[np.float32]) -> NDArray[np.float32]:
    distances = np.empty(len(vectors), dtype=np.float32)
    for start in range(0, len(vectors), _DISTANCE_ROWS):
        difference = vectors[start:start + _DISTANCE_ROWS] - query
        distances[start:start + _DISTANCE_ROWS] = np.einsum("ij,ij->i", difference, difference)
    return distances


def best_rows(scores: NDArray[np.float32], k: int, *, smallest: bool = False) -> NDArray[np.int64]:
    """The *k* best rows, best first; of equal scores the earlier row comes first, and stays when only one fits."""
    order = scores if smallest else -scores
    rows = np.arange(len(order))
    if 0 < k < len(order):
        rows = np.flatnonzero(order <= np.partition(order, k - 1)[k - 1])
    return rows[np.argsort(order[rows], kind="stable")][:max(0, k)]


def nearest(found: FlatVectors, query: NDArray[np.float32], k: int) -> list[tuple[int, float]]:
    """The *k* rows nearest to *query*, nearest first: (row, inner product or squared distance)."""
    by_distance = found.metric == "l2"
    scores = (_squared_distances if by_distance else inner_products)(found.vectors, query)
    return [(int(row), float(scores[row])) for row in best_rows(scores, k, smallest=by_distance)]
