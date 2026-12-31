from search_adapters.base import (
    BaseSearchAdapter,
    HttpTransport,
    SearchCandidate,
    build_candidate,
    filter_prefiltered,
    noise_match,
)
from search_adapters.cinii import CiniiSearchAdapter
from search_adapters.irdb_oai import IrdbOaiSearchAdapter
from search_adapters.jstage import JstageSearchAdapter

ADAPTER_SOURCES = {
    "cinii": CiniiSearchAdapter,
    "jstage": JstageSearchAdapter,
    "irdb_oai": IrdbOaiSearchAdapter,
}


def get_adapter(source: str, transport: HttpTransport | None = None, query_bank=None) -> BaseSearchAdapter:
    key = source.lower().replace("-", "_")
    cls = ADAPTER_SOURCES.get(key)
    if not cls:
        raise KeyError(f"Unknown search adapter: {source}")
    return cls(transport=transport, query_bank=query_bank)


def search_all_sources(
    query: str,
    cluster_id: str,
    limit: int = 20,
    *,
    transport_map: dict[str, HttpTransport] | None = None,
    axis: str | None = None,
) -> list[SearchCandidate]:
    transport_map = transport_map or {}
    results: list[SearchCandidate] = []
    for name, cls in ADAPTER_SOURCES.items():
        adapter = cls(transport=transport_map.get(name), query_bank=None)
        results.extend(adapter.safe_search(query, cluster_id, limit, axis=axis))
    return results


__all__ = [
    "ADAPTER_SOURCES",
    "BaseSearchAdapter",
    "CiniiSearchAdapter",
    "IrdbOaiSearchAdapter",
    "JstageSearchAdapter",
    "SearchCandidate",
    "build_candidate",
    "filter_prefiltered",
    "get_adapter",
    "noise_match",
    "search_all_sources",
]