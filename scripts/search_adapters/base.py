from __future__ import annotations

import hashlib
import logging
from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

from incoming_common import (
    load_query_bank,
    normalize_text_nfkc,
    normalize_url_incoming,
    prefilter_url_candidate,
)

logger = logging.getLogger(__name__)

HttpTransport = Callable[[str], str]


@dataclass
class SearchCandidate:
    paper_id: str
    cluster_id: str
    source: str
    query_used: str
    title: str
    year: str | None
    url: str
    normalized_url: str
    license_raw: str | None = None
    license_field: str | None = None
    noise_flag: bool = False
    noise_reason: str | None = None
    axis: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def deterministic_paper_id(
    *,
    cluster_id: str,
    source: str,
    normalized_url: str,
    external_id: str | None = None,
) -> str:
    if external_id and str(external_id).strip():
        return normalize_text_nfkc(str(external_id).strip())
    seed = f"{cluster_id}|{source}|{normalized_url}"
    digest = hashlib.sha256(seed.encode("utf-8")).hexdigest()[:12]
    return f"{cluster_id}-SRC-{digest}"


def cluster_bank_config(bank: dict[str, Any], cluster_id: str) -> dict[str, Any]:
    rotation = bank.get("cluster_rotation") or {}
    if cluster_id not in rotation:
        raise KeyError(f"Unknown cluster_id in query_bank: {cluster_id}")
    return rotation[cluster_id]


def irdb_oai_request_options(bank: dict[str, Any], cluster_id: str) -> tuple[str, str | None]:
    from search_adapters.irdb_oai_constants import IRDB_OAI_METADATA_PREFIX_DEFAULT, IRDB_OAI_SET_DEFAULT

    cfg = cluster_bank_config(bank, cluster_id)
    prefix = str(cfg.get("irdb_oai_metadata_prefix") or IRDB_OAI_METADATA_PREFIX_DEFAULT).strip()
    raw_set = cfg.get("irdb_oai_set")
    oai_set = IRDB_OAI_SET_DEFAULT if raw_set is None else str(raw_set).strip() or None
    return prefix, oai_set


def noise_match(
    title: str,
    bank: dict[str, Any],
    cluster_id: str,
    *,
    axis: str | None = None,
) -> str | None:
    text = normalize_text_nfkc(title)
    for term in bank.get("global_exclude_terms") or []:
        t = normalize_text_nfkc(str(term))
        if t and t in text:
            return f"global_exclude:{t}"
    if axis == "D" or axis is None:
        cfg = cluster_bank_config(bank, cluster_id)
        for term in cfg.get("axis_d_excludes") or []:
            t = normalize_text_nfkc(str(term))
            if t and t in text:
                return f"axis_d_exclude:{t}"
    return None


def build_candidate(
    *,
    cluster_id: str,
    source: str,
    query_used: str,
    title: str,
    url: str,
    year: str | None = None,
    external_id: str | None = None,
    license_raw: str | None = None,
    license_field: str | None = None,
    bank: dict[str, Any] | None = None,
    axis: str | None = None,
) -> SearchCandidate:
    bank = bank or load_query_bank()
    norm_url = normalize_url_incoming(url)
    title_n = normalize_text_nfkc(title)
    pid = deterministic_paper_id(
        cluster_id=cluster_id,
        source=source,
        normalized_url=norm_url,
        external_id=external_id,
    )
    noise_reason = noise_match(title_n, bank, cluster_id, axis=axis)
    return SearchCandidate(
        paper_id=pid,
        cluster_id=cluster_id,
        source=source,
        query_used=query_used,
        title=title_n,
        year=str(year).strip() if year not in (None, "") else None,
        url=url,
        normalized_url=norm_url,
        license_raw=license_raw,
        license_field=license_field,
        noise_flag=bool(noise_reason),
        noise_reason=noise_reason,
        axis=axis,
    )


def filter_prefiltered(
    candidates: list[SearchCandidate],
    papers_csv: Path,
    *,
    skip_noise: bool = True,
    skip_log: Path | None = None,
    license_log: Path | None = None,
) -> tuple[list[SearchCandidate], list[SearchCandidate]]:
    kept: list[SearchCandidate] = []
    dropped: list[SearchCandidate] = []
    for c in candidates:
        if skip_noise and c.noise_flag:
            dropped.append(c)
            continue
        decision = prefilter_url_candidate(
            url=c.url,
            paper_id=c.paper_id,
            papers_csv=papers_csv,
            skip_log=skip_log,
            license_log=license_log,
            license_sources=[
                {"license": c.license_raw or "", "rights": c.license_raw or ""},
            ]
            if c.license_raw
            else None,
        )
        if decision.accept:
            kept.append(c)
        else:
            c.extra["prefilter_reason"] = decision.reason
            dropped.append(c)
    return kept, dropped


class BaseSearchAdapter(ABC):
    source: str = "base"

    def __init__(self, transport: HttpTransport | None = None, query_bank: dict[str, Any] | None = None):
        self.transport = transport
        self.query_bank = query_bank

    @abstractmethod
    def search(self, query: str, cluster_id: str, limit: int = 20, *, axis: str | None = None) -> list[SearchCandidate]:
        raise NotImplementedError

    def _safe_search(self, query: str, cluster_id: str, limit: int = 20, *, axis: str | None = None) -> list[SearchCandidate]:
        try:
            return self.search(query, cluster_id, limit, axis=axis)
        except Exception as exc:
            logger.warning("%s search failed cluster=%s query=%r: %s", self.source, cluster_id, query, exc)
            return []

    def safe_search(self, query: str, cluster_id: str, limit: int = 20, *, axis: str | None = None) -> list[SearchCandidate]:
        return self._safe_search(query, cluster_id, limit, axis=axis)

    def _fetch(self, url: str) -> str:
        if not self.transport:
            raise RuntimeError(f"{self.source}: HTTP transport not configured")
        return self.transport(url)

    def _bank(self) -> dict[str, Any]:
        return self.query_bank or load_query_bank()