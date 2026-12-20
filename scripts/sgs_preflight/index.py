from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
import json
import math
from pathlib import Path
import re
import time
import unicodedata


HEADING_RE = re.compile(r"^(#{1,3})\s+(.+?)\s*$")
FENCE_RE = re.compile(r"^\s*(```+|~~~+)")
ASCII_TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9_+.-]*")
CJK_RUN_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+")
MIN_SEARCH_SCORE = 1.5


@dataclass(frozen=True)
class Chunk:
    chunk_id: int
    path: str
    heading: str
    level: int
    start_line: int
    end_line: int
    kind: str
    authority: int
    tags: tuple[str, ...]
    content: str
    token_count: int


@dataclass(frozen=True)
class SearchHit:
    chunk: Chunk
    score: float


def normalize_text(value: str) -> str:
    return unicodedata.normalize("NFKC", value).casefold()


def tokenize(value: str) -> list[str]:
    normalized = normalize_text(value)
    tokens = [f"w:{token}" for token in ASCII_TOKEN_RE.findall(normalized)]

    for run in CJK_RUN_RE.findall(normalized):
        if len(run) == 1:
            tokens.append(f"c1:{run}")
            continue
        tokens.extend(f"c2:{run[index:index + 2]}" for index in range(len(run) - 1))
        if len(run) >= 3:
            tokens.extend(f"c3:{run[index:index + 3]}" for index in range(len(run) - 2))

    return tokens


def load_config(root: Path) -> dict:
    path = root / "config" / "preflight.json"
    with path.open("r", encoding="utf-8") as stream:
        return json.load(stream)


def _default_document_meta(relative_path: str) -> dict:
    if relative_path.startswith("references/mechanics/"):
        return {"kind": "mechanism", "authority": 45, "tags": []}
    return {"kind": "reference", "authority": 40, "tags": []}


def _source_files(root: Path) -> list[Path]:
    return sorted((root / "references").rglob("*.md"))


def _parse_chunks(root: Path, path: Path, config: dict) -> list[dict]:
    relative = path.relative_to(root).as_posix()
    document_meta = _default_document_meta(relative)
    document_meta.update(config.get("documents", {}).get(relative, {}))
    tags = tuple(str(tag) for tag in document_meta.get("tags", []))

    lines = path.read_text(encoding="utf-8").splitlines()
    boundaries: list[tuple[int, int, str]] = []
    in_fence = False
    fence_marker = ""
    for index, line in enumerate(lines):
        fence_match = FENCE_RE.match(line)
        if fence_match:
            marker = fence_match.group(1)[0]
            if not in_fence:
                in_fence = True
                fence_marker = marker
            elif marker == fence_marker:
                in_fence = False
                fence_marker = ""
            continue
        if in_fence:
            continue
        match = HEADING_RE.match(line)
        if match:
            boundaries.append((index, len(match.group(1)), match.group(2)))

    if not boundaries:
        boundaries = [(0, 1, path.stem)]
    elif boundaries[0][0] > 0:
        boundaries.insert(0, (0, 1, path.stem))

    chunks: list[dict] = []
    for boundary_index, (start, level, heading) in enumerate(boundaries):
        if level == 1 and boundary_index > 0:
            continue
        end = boundaries[boundary_index + 1][0] if boundary_index + 1 < len(boundaries) else len(lines)
        content = "\n".join(lines[start:end]).strip()
        if not content:
            continue
        token_counts = Counter(tokenize(f"{heading}\n{content}"))
        chunks.append(
            {
                "path": relative,
                "heading": heading,
                "level": level,
                "start_line": start + 1,
                "end_line": end,
                "kind": str(document_meta.get("kind", "reference")),
                "authority": int(document_meta.get("authority", 40)),
                "tags": tags,
                "content": content,
                "token_counts": token_counts,
                "token_count": max(1, sum(token_counts.values())),
            }
        )
    return chunks


class KnowledgeIndex:
    def __init__(
        self,
        chunks: list[Chunk],
        postings: dict[str, list[tuple[int, int]]],
        elapsed_ms: float,
    ) -> None:
        self.chunks = chunks
        self.elapsed_ms = elapsed_ms
        self._chunks_by_id = {chunk.chunk_id: chunk for chunk in chunks}
        self._by_path: dict[str, list[Chunk]] = defaultdict(list)
        for chunk in chunks:
            self._by_path[chunk.path].append(chunk)
        self._postings = postings
        self._average_length = (
            sum(chunk.token_count for chunk in chunks) / len(chunks) if chunks else 1.0
        )

    @property
    def chunk_count(self) -> int:
        return len(self.chunks)

    def chunks_for_target(self, path: str, sections: list[str] | None = None) -> list[Chunk]:
        chunks = self._by_path.get(path, [])
        if not sections:
            return list(chunks)

        non_h1 = [chunk for chunk in chunks if chunk.level > 1]
        matched_ids: set[int] = set()
        for raw_section in sections:
            section = normalize_text(raw_section)
            candidates = [c for c in non_h1 if normalize_text(c.heading) == section]
            if not candidates:
                candidates = [c for c in non_h1 if section in normalize_text(c.heading)]
            if not candidates:
                candidates = [c for c in chunks if normalize_text(c.heading) == section]
            if not candidates:
                candidates = [c for c in chunks if section in normalize_text(c.heading)]
            matched_ids.update(c.chunk_id for c in candidates)
        return [chunk for chunk in chunks if chunk.chunk_id in matched_ids]

    def all_headings(self, path: str) -> list[str]:
        return [chunk.heading for chunk in self.chunks_for_target(path)]

    def search(
        self,
        query: str,
        limit: int,
        excluded_kinds: set[str] | None = None,
    ) -> list[SearchHit]:
        query_counts = Counter(tokenize(query))
        if not query_counts or not self.chunks:
            return []

        excluded_kinds = excluded_kinds or set()
        total_chunks = len(self.chunks)
        scores: dict[int, float] = {}
        k1 = 1.2
        b = 0.75

        for token, query_freq in query_counts.items():
            posting_list = self._postings.get(token)
            if not posting_list:
                continue
            document_frequency = len(posting_list)
            inverse_frequency = math.log(
                1.0 + (total_chunks - document_frequency + 0.5) / (document_frequency + 0.5)
            )
            query_weight = 1.0 + 0.08 * max(0, query_freq - 1)
            for chunk_id, term_frequency in posting_list:
                chunk = self._chunks_by_id[chunk_id]
                if chunk.kind in excluded_kinds:
                    continue
                denominator = term_frequency + k1 * (
                    1.0 - b + b * chunk.token_count / max(1.0, self._average_length)
                )
                contribution = inverse_frequency * (term_frequency * (k1 + 1.0) / denominator)
                scores[chunk_id] = scores.get(chunk_id, 0.0) + contribution * query_weight

        normalized_query = normalize_text(query)
        query_cjk_terms = [term for term in CJK_RUN_RE.findall(normalized_query) if len(term) >= 2]
        is_short_query = len(query_counts) <= 3
        min_score = 0.8 if is_short_query else MIN_SEARCH_SCORE

        if is_short_query:
            for chunk in self.chunks:
                if chunk.kind in excluded_kinds or chunk.level <= 1:
                    continue
                if any(normalize_text(tag) == normalized_query for tag in chunk.tags):
                    scores.setdefault(chunk.chunk_id, 0.75)

        filtered_scores: dict[int, float] = {}
        for chunk_id, base_score in scores.items():
            chunk = self._chunks_by_id[chunk_id]
            heading = normalize_text(chunk.heading)
            heading_boost = sum(1.2 for term in query_cjk_terms if term in heading)
            tag_boost = sum(0.35 for tag in chunk.tags if normalize_text(tag) in normalized_query)
            combined = base_score + heading_boost + tag_boost
            if combined < min_score:
                continue
            authority_factor = 1.0 + max(0, chunk.authority - 40) / 400.0
            filtered_scores[chunk_id] = combined * authority_factor

        ranked = sorted(
            filtered_scores,
            key=lambda cid: (-filtered_scores[cid], self._chunks_by_id[cid].path, self._chunks_by_id[cid].start_line),
        )
        return [SearchHit(self._chunks_by_id[cid], filtered_scores[cid]) for cid in ranked[:limit]]


def load_index(root: Path, config: dict) -> KnowledgeIndex:
    started = time.perf_counter()
    chunks: list[Chunk] = []
    postings: dict[str, list[tuple[int, int]]] = defaultdict(list)
    chunk_id = 0

    for source in _source_files(root):
        for parsed in _parse_chunks(root, source, config):
            chunk_id += 1
            chunk = Chunk(
                chunk_id=chunk_id,
                path=parsed["path"],
                heading=parsed["heading"],
                level=parsed["level"],
                start_line=parsed["start_line"],
                end_line=parsed["end_line"],
                kind=parsed["kind"],
                authority=parsed["authority"],
                tags=parsed["tags"],
                content=parsed["content"],
                token_count=parsed["token_count"],
            )
            chunks.append(chunk)
            for token, frequency in parsed["token_counts"].items():
                postings[token].append((chunk_id, frequency))

    elapsed_ms = (time.perf_counter() - started) * 1000
    return KnowledgeIndex(chunks=chunks, postings=dict(postings), elapsed_ms=elapsed_ms)
