from __future__ import annotations

from typing import Iterable, List, Sequence, Tuple
from urllib.parse import urlencode


PayloadPairs = List[Tuple[str, str]]


def build_filter_pairs(categories: Sequence[str], payment_methods: Sequence[str]) -> PayloadPairs:
    pairs: PayloadPairs = []
    for category in categories:
        pairs.append(("category[]", category))
    for payment_method in payment_methods:
        pairs.append(("payment[]", payment_method))
    return pairs


def encode_filter_pairs(payload_pairs: Iterable[Tuple[str, str]]) -> str:
    return urlencode(list(payload_pairs))
