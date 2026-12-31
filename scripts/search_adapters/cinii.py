from __future__ import annotations

import json

from search_adapters.base import BaseSearchAdapter, SearchCandidate, build_candidate
from search_adapters.search_metrics import log_search_stage_counts
from search_adapters.url_build import build_cinii_search_url


class CiniiSearchAdapter(BaseSearchAdapter):
    source = "cinii"

    def search(self, query: str, cluster_id: str, limit: int = 20, *, axis: str | None = None) -> list[SearchCandidate]:
        bank = self._bank()
        url = build_cinii_search_url(query)
        raw = self._fetch(url)
        data = json.loads(raw)
        items = data.get("items") or data.get("@graph") or []
        raw_hits = len(items)
        out: list[SearchCandidate] = []
        for item in items[:limit]:
            title = item.get("title") or item.get("dc:title") or ""
            link = ""
            if isinstance(item.get("link"), str):
                link = item["link"]
            elif isinstance(item.get("link"), dict):
                link = item["link"].get("@id") or item["link"].get("href") or ""
            link = link or item.get("url") or item.get("id") or ""
            year = item.get("issued") or item.get("year")
            if isinstance(year, dict):
                year = year.get("@value")
            lic = item.get("license") or item.get("rights")
            out.append(
                build_candidate(
                    cluster_id=cluster_id,
                    source=self.source,
                    query_used=query,
                    title=str(title),
                    url=str(link),
                    year=str(year) if year else None,
                    external_id=item.get("paper_id") or item.get("@id"),
                    license_raw=str(lic) if lic else None,
                    license_field="license" if lic else None,
                    bank=bank,
                    axis=axis,
                )
            )
        log_search_stage_counts(
            source=self.source,
            cluster_id=cluster_id,
            raw_response_hits=raw_hits,
            extracted_candidates_count=len(out),
        )
        return out