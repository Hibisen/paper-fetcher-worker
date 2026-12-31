from __future__ import annotations

import logging
import xml.etree.ElementTree as ET

from search_adapters.base import BaseSearchAdapter, SearchCandidate, build_candidate
from search_adapters.search_metrics import log_search_stage_counts
from search_adapters.url_build import build_jstage_search_url, sanitize_jstage_keyword

logger = logging.getLogger(__name__)


def _local_tag(tag: str) -> str:
    if tag.startswith("{"):
        return tag.rsplit("}", 1)[-1]
    return tag


def _direct_child_text(parent: ET.Element, local_name: str) -> str:
    for child in parent:
        if _local_tag(child.tag) == local_name and (child.text or "").strip():
            return child.text.strip()
    return ""


def _feed_api_error(root: ET.Element) -> str | None:
    for el in root.iter():
        if _local_tag(el.tag) != "result":
            continue
        for child in el:
            if _local_tag(child.tag) == "status":
                code = (child.text or "").strip()
                if code and code != "0":
                    return code
    return None


def _entry_to_record(entry: ET.Element) -> dict[str, str | None] | None:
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
    if not title.strip() or not link.strip():
        return None
    return {
        "title": title,
        "url": link,
        "year": _direct_child_text(entry, "pubyear") or None,
        "doi": _direct_child_text(entry, "doi") or None,
        "rights": None,
    }


def parse_jstage_article_feed(xml_text: str) -> tuple[int | None, list[dict[str, str | None]]]:
    root = ET.fromstring(xml_text)
    api_error = _feed_api_error(root)
    if api_error:
        logger.warning("jstage API feed status=%s", api_error)
        return 0, []

    entry_els = [el for el in root.iter() if _local_tag(el.tag) == "entry"]
    records: list[dict[str, str | None]] = []
    for entry in entry_els:
        rec = _entry_to_record(entry)
        if rec:
            records.append(rec)

    total: int | None = None
    for el in root.iter():
        if _local_tag(el.tag) == "totalResults" and el.text and el.text.strip().isdigit():
            total = int(el.text.strip())
            break
    if total is None:
        total = len(entry_els)
    return total, records


class JstageSearchAdapter(BaseSearchAdapter):
    source = "jstage"

    def search(self, query: str, cluster_id: str, limit: int = 20, *, axis: str | None = None) -> list[SearchCandidate]:
        bank = self._bank()
        keyword = sanitize_jstage_keyword(query)
        if not keyword:
            logger.warning("jstage search skipped: keyword empty after sanitize cluster=%s", cluster_id)
            log_search_stage_counts(
                source=self.source,
                cluster_id=cluster_id,
                raw_response_hits=0,
                extracted_candidates_count=0,
            )
            return []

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