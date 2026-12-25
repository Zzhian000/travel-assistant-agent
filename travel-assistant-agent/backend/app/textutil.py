from __future__ import annotations

import hashlib
import json
import math
import re
from collections import Counter
from typing import Any

TOKEN_RE = re.compile(r"[a-z0-9]+|[\u4e00-\u9fff]")


def tokenize(text: str) -> list[str]:
    """Stable lexical tokenizer: lowercase English words plus Chinese characters."""

    lowered = text.lower()
    units = TOKEN_RE.findall(lowered)
    tokens: list[str] = []
    for unit in units:
        tokens.append(unit)
        if len(unit) > 1 and not unit.isascii():
            tokens.extend(unit[i : i + 2] for i in range(len(unit) - 1))
    return tokens


def term_frequencies(text: str) -> list[str]:
    return tokenize(text)


def hash_vector(text: str, dimensions: int = 128) -> dict[str, float]:
    counts = Counter(tokenize(text))
    vector: dict[str, float] = {}
    for token, count in counts.items():
        digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
        bucket = int.from_bytes(digest, "big") % dimensions
        weight = 1.0 + math.log(count)
        vector[str(bucket)] = vector.get(str(bucket), 0.0) + weight
    norm = math.sqrt(sum(value * value for value in vector.values())) or 1.0
    return {key: round(value / norm, 6) for key, value in vector.items()}


def cosine(left: dict[str, float], right: dict[str, float]) -> float:
    if not left or not right:
        return 0.0
    return sum(value * right.get(key, 0.0) for key, value in left.items())


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_json(value: Any) -> str:
    canonical = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return sha256_text(canonical)
