from __future__ import annotations

import json

from search_adapters.base import BaseSearchAdapter, SearchCandidate, build_candidate


class JstageSearchAdapter(BaseSearchAdapter):
    source = "jstage"

    def search(self, query: str, cluster_id: str, limit: int = 20, *, axis: str | None = None) -> list[SearchCandidate]:
        bank = self._bank()
        url = f"https://api.jstage.jst.go.jp/searchapi/do/search?q={query}&format=json"
        raw = self._fetch(url)
        data = json.loads(raw)
        records = data.get("articles") or data.get("result") or []
        out: list[SearchCandidate] = []
        for rec in records[:limit]:
            title = rec.get("title") or rec.get("articleTitle") or ""
            link = rec.get("articleUrl") or rec.get("url") or ""
            year = rec.get("pubYear") or rec.get("year")
            rights = rec.get("rights") or rec.get("copyright")
            out.append(
                build_candidate(
                    cluster_id=cluster_id,
                    source=self.source,
                    query_used=query,
                    title=str(title),
                    url=str(link),
                    year=str(year) if year else None,
                    external_id=rec.get("doi") or rec.get("articleId"),
                    license_raw=str(rights) if rights else None,
                    license_field="rights" if rights else None,
                    bank=bank,
                    axis=axis,
                )
            )
        return out