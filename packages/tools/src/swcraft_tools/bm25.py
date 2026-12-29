"""BM25 and BM25F, the one implementation the guide's rankers use.

A leaf: it imports the standard library alone, so it knows no layer, kind, field or guide page; a
caller hands it bags of terms it has already tokenised.

Two corpora, one formula:

* :class:`Corpus` -- one bag of terms per document key; :func:`bm25_scores` scores a query against it.
* :class:`FieldCorpus` -- one bag per **field** per document key, for BM25F (:func:`bm25f_scores`):
  each field's term frequency is normalised by that field's length against the field's average,
  weighed by the field's boost and summed into one pseudo-frequency, which saturates once through
  :data:`BM25_K1`. The ``idf`` counts the documents holding the term in any field. With one field at
  boost 1 it is BM25 again.

``k1 = 1.2``, ``b = 0.75`` and ``idf = ln(1 + (N - df + 0.5) / (df + 0.5))``, which
is never negative. A query term no document holds contributes nothing; the terms
are summed in sorted order, so no set's order reaches a sum.

**What this does not reach.** It ranks terms, not meanings: the tokeniser, the stop
words and the fields are the caller's, and so is every decision about what a score
is worth.
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

__all__ = [
    "BM25_B",
    "BM25_K1",
    "Corpus",
    "FieldCorpus",
    "bm25_scores",
    "bm25f_scores",
    "idf",
]

#: BM25's saturation: the standard default.
BM25_K1 = 1.2
#: BM25's length normalisation: the standard default.
BM25_B = 0.75


def idf(size: int, document_frequency: int) -> float:
    """``ln(1 + (N - df + 0.5) / (df + 0.5))``: *size* documents, *document_frequency* of them holding the term."""
    return math.log(1 + (size - document_frequency + 0.5) / (document_frequency + 0.5))


@dataclass
class Corpus:
    """One BM25 corpus: a bag of terms per document key, with an inverted index.

    A corpus with no bag, or whose bags are all empty, scores 0 for every document.
    """

    lengths: dict[Any, int] = field(default_factory=dict)
    frequencies: dict[Any, Counter[str]] = field(default_factory=dict)
    postings: dict[str, list[Any]] = field(default_factory=dict)

    def add(self, key: Any, bag: Sequence[str]) -> None:
        counts = Counter(bag)
        self.lengths[key] = len(bag)
        self.frequencies[key] = counts
        for term in sorted(counts):
            self.postings.setdefault(term, []).append(key)

    @property
    def size(self) -> int:
        return len(self.lengths)

    @property
    def total_length(self) -> int:
        return sum(self.lengths.values())

    def document_frequency(self, term: str) -> int:
        return len(self.postings.get(term, ()))


def bm25_scores(corpus: Corpus, query: Sequence[str]) -> dict[Any, float]:
    """BM25 of the distinct *query* terms against every document they reach, summed in sorted term order.

    A document no query term reaches is absent from the answer, its score 0, and so is every
    document of a corpus with no bag or only empty ones.
    """
    size = corpus.size
    total = corpus.total_length
    if size == 0 or total == 0:
        return {}
    average = total / size
    scores: dict[Any, float] = {}
    for term in sorted(set(query)):
        keys = corpus.postings.get(term, ())
        if not keys:
            continue
        weight = idf(size, len(keys))
        for key in keys:
            frequency = corpus.frequencies[key][term]
            norm = frequency + BM25_K1 * (1 - BM25_B + BM25_B * corpus.lengths[key] / average)
            scores[key] = scores.get(key, 0.0) + weight * frequency * (BM25_K1 + 1) / norm
    return scores


@dataclass
class FieldCorpus:
    """One BM25F corpus: per document key, one bag of terms per field of :attr:`fields`.

    A document's field missing from :meth:`add`'s mapping is an empty bag.
    """

    fields: tuple[str, ...]
    #: Field -> document key -> that field's bag length.
    lengths: dict[str, dict[Any, int]] = field(default_factory=dict)
    #: Document key -> field -> that field's term counts.
    frequencies: dict[Any, dict[str, Counter[str]]] = field(default_factory=dict)
    #: Term -> the document keys holding it in any field, in the order they were added.
    postings: dict[str, list[Any]] = field(default_factory=dict)

    def add(self, key: Any, bags: Mapping[str, Sequence[str]]) -> None:
        unknown = sorted(set(bags) - set(self.fields))
        if unknown:
            raise ValueError(f"fields not of this corpus: {unknown}")
        counts = {name: Counter(bags.get(name, ())) for name in self.fields}
        self.frequencies[key] = counts
        for name in self.fields:
            self.lengths.setdefault(name, {})[key] = len(bags.get(name, ()))
        for term in sorted({term for bag in counts.values() for term in bag}):
            self.postings.setdefault(term, []).append(key)

    @property
    def size(self) -> int:
        return len(self.frequencies)

    def average(self, name: str) -> float:
        """The field's average bag length over every document; 0.0 for a corpus with no document."""
        lengths = self.lengths.get(name, {})
        return sum(lengths.values()) / len(lengths) if lengths else 0.0


def bm25f_scores(corpus: FieldCorpus, query: Sequence[str], boosts: Mapping[str, float]) -> dict[Any, float]:
    """BM25F of the distinct *query* terms against every document they reach.

    Per term and document, the pseudo-frequency is the sum over the fields of
    ``boost * tf / (1 - b + b * length / average)``; the term contributes
    ``idf * tf' * (k1 + 1) / (tf' + k1)``. A field whose average length is 0 holds
    no term, so it adds nothing; a field not in *boosts* weighs 0. A document no
    query term reaches is absent from the answer.
    """
    if corpus.size == 0:
        return {}
    averages = {name: corpus.average(name) for name in corpus.fields}
    scores: dict[Any, float] = {}
    for term in sorted(set(query)):
        keys = corpus.postings.get(term, ())
        if not keys:
            continue
        weight = idf(corpus.size, len(keys))
        for key in keys:
            frequency = 0.0
            for name in corpus.fields:
                boost = boosts.get(name, 0.0)
                count = corpus.frequencies[key][name].get(term, 0)
                if boost and count:
                    norm = 1 - BM25_B + BM25_B * corpus.lengths[name][key] / averages[name]
                    frequency += boost * count / norm
            if frequency > 0:
                scores[key] = scores.get(key, 0.0) + weight * frequency * (BM25_K1 + 1) / (frequency + BM25_K1)
    return scores
