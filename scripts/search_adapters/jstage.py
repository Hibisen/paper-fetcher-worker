from __future__ import annotations

import xml.etree.ElementTree as ET

from search_adapters.base import BaseSearchAdapter, SearchCandidate, build_candidate
from search_adapters.search_metrics import log_search_stage_counts
from search_adapters.url_build import build_jstage_search_url


def _local_tag(tag: str) -> str:
    if tag.startswith("{"):
        return tag.rsplit("}", 1)[-1]
    return tag


def _direct_child_text(parent: ET.Element, local_name: str) -> str:
    for child in parent:
        if _local_tag(child.tag) == local_name and (child.text or "").strip():
            return child.text.strip()
    return ""


def parse_jstage_article_feed(xml_text: str) -> tuple[int | None, list[dict[str, str | None]]]:
    root = ET.fromstring(xml_text)
    total: int | None = None
    for el in root.iter():
        if _local_tag(el.tag) == "totalResults" and el.text and el.text.strip().isdigit():
            total = int(el.text.strip())
            break
    records: list[dict[str, str | None]] = []
    for entry in (el for el in root.iter() if _local_tag(el.tag) == "entry"):
        title = ""
        for title_el in (c for c in entry if _local_tag(c.tag) == "article_title"):
            title = _direct_child_text(title_el, "ja") or _direct_child_text(title_el, "en")
            if title:
                break
        if not title:
            title = _direct_child_text(entry, "title")
        link = ""
        for link_el in (c for c in entry if _local_tag(c.tag) == "article_link"):
            link = _direct_child_text(link_el, "ja") or _direct_child_text(link_el, "en")
            if link:
                break
        if not link:
            for link_el in (c for c in entry if _local_tag(c.tag) == "link"):
                link = (link_el.get("href") or "").strip()
                if link:
                    break
        year = _direct_child_text(entry, "pubyear") or None
        doi = _direct_child_text(entry, "doi") or None
        records.append(
            {
                "title": title or "",
                "url": link,
                "year": year,
                "doi": doi,
                "rights": None,
            }
        )
    if total is None:
        total = len(records)
    return total, records


class JstageSearchAdapter(BaseSearchAdapter):
    source = "jstage"

    def search(self, query: str, cluster_id: str, limit: int = 20, *, axis: str | None = None) -> list[SearchCandidate]:
        bank = self._bank()
        url = build_jstage_search_url(query, count=max(limit, 10))
        raw = self._fetch(url)
        raw_hits, records = parse_jstage_article_feed(raw)
        out: list[SearchCandidate] = []
        for rec in records[:limit]:
            out.append(
                build_candidate(
                    cluster_id=cluster_id,
                    source=self.source,
                    query_used=query,
                    title=str(rec.get("title") or ""),
                    url=str(rec.get("url") or ""),
                    year=str(rec.get("year")) if rec.get("year") else None,
                    external_id=rec.get("doi"),
                    license_raw=str(rec["rights"]) if rec.get("rights") else None,
                    license_field="rights" if rec.get("rights") else None,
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