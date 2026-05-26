from __future__ import annotations

import hashlib
import math
import re
from collections import Counter
from collections.abc import Iterable

from policy_insight.core.config import get_settings

_ASCII_TOKEN_RE = re.compile(r"[a-z0-9_]+")
_CJK_RUN_RE = re.compile(r"[㐀-䶿一-鿿]+")
_MAX_CJK_NGRAM = 3


def _dimensions() -> int:
    return get_settings().embedding_dimensions


def _cjk_tokens(text: str) -> list[str]:
    tokens: list[str] = []
    for match in _CJK_RUN_RE.finditer(text):
        run = match.group(0)
        if len(run) == 1:
            tokens.append(run)
            continue
        upper_n = min(_MAX_CJK_NGRAM, len(run))
        for size in range(2, upper_n + 1):
            tokens.extend(run[index : index + size] for index in range(len(run) - size + 1))
    return tokens


def tokenize(text: str) -> list[str]:
    lowered = text.lower()
    return [*_ASCII_TOKEN_RE.findall(lowered), *_cjk_tokens(lowered)]


def embed_text(text: str, *, dimensions: int | None = None) -> list[float]:
    dimensions = dimensions or _dimensions()
    counts = Counter(tokenize(text))
    vector = [0.0] * dimensions
    if not counts:
        return vector

    for token, count in counts.items():
        digest = hashlib.sha256(token.encode("utf-8")).digest()
        index = int.from_bytes(digest[:4], "big") % dimensions
        sign = 1.0 if digest[4] % 2 == 0 else -1.0
        vector[index] += sign * float(count)

    norm = math.sqrt(sum(value * value for value in vector))
    if norm == 0:
        return vector
    return [round(value / norm, 8) for value in vector]


def cosine_similarity(vector_a: list[float], vector_b: list[float]) -> float:
    if not vector_a or not vector_b or len(vector_a) != len(vector_b):
        return 0.0

    dot = sum(left * right for left, right in zip(vector_a, vector_b, strict=True))
    norm_a = math.sqrt(sum(value * value for value in vector_a))
    norm_b = math.sqrt(sum(value * value for value in vector_b))
    if norm_a == 0 or norm_b == 0:
        return 0.0
    return dot / (norm_a * norm_b)


def centroid(vectors: Iterable[list[float]], *, dimensions: int | None = None) -> list[float]:
    dimensions = dimensions or _dimensions()
    total = [0.0] * dimensions
    count = 0
    for vector in vectors:
        if len(vector) != dimensions:
            continue
        count += 1
        for index, value in enumerate(vector):
            total[index] += value

    if count == 0:
        return total

    averaged = [value / count for value in total]
    norm = math.sqrt(sum(value * value for value in averaged))
    if norm == 0:
        return averaged
    return [round(value / norm, 8) for value in averaged]


def jaccard_similarity(left: set[str], right: set[str]) -> float:
    if not left or not right:
        return 0.0
    union = left | right
    if not union:
        return 0.0
    return len(left & right) / len(union)
