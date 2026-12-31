from __future__ import annotations

import xml.etree.ElementTree as ET

from search_adapters.base import (
    BaseSearchAdapter,
    SearchCandidate,
    build_candidate,
    irdb_oai_request_options,
)
from search_adapters.search_metrics import log_search_stage_counts
from search_adapters.url_build import build_irdb_oai_list_records_url, build_irdb_oai_resumption_url


def _local_tag(tag: str) -> str:
    if tag.startswith("{"):
        return tag.rsplit("}", 1)[-1]
    return tag


def _find_all(root: ET.Element, local_name: str) -> list[ET.Element]:
    return [el for el in root.iter() if _local_tag(el.tag) == local_name]


def _count_oai_records(xml_text: str) -> int:
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return 0
    if _find_all(root, "error"):
        return 0
    return len(_find_all(root, "record"))


class IrdbOaiSearchAdapter(BaseSearchAdapter):
    source = "irdb_oai"

    def search(self, query: str, cluster_id: str, limit: int = 20, *, axis: str | None = None) -> list[SearchCandidate]:
        bank = self._bank()
        metadata_prefix, oai_set = irdb_oai_request_options(bank, cluster_id)
        out: list[SearchCandidate] = []
        resumption: str | None = None
        raw_hits_total = 0
        while len(out) < limit:
            if resumption:
                url = build_irdb_oai_resumption_url(resumption)
            else:
                url = build_irdb_oai_list_records_url(metadata_prefix=metadata_prefix, oai_set=oai_set)
            raw = self._fetch(url)
            raw_hits_total += _count_oai_records(raw)
            batch, resumption = self._parse_list_records(raw, query, cluster_id, bank, axis, limit - len(out))
            out.extend(batch)
            if not resumption:
                break
        log_search_stage_counts(
            source=self.source,
            cluster_id=cluster_id,
            raw_response_hits=raw_hits_total,
            extracted_candidates_count=len(out),
        )
        return out[:limit]

    def _parse_list_records(
        self,
        xml_text: str,
        query: str,
        cluster_id: str,
        bank: dict,
        axis: str | None,
        limit: int,
    ) -> tuple[list[SearchCandidate], str | None]:
        root = ET.fromstring(xml_text)
        resumption_els = _find_all(root, "resumptionToken")
        resumption_el = resumption_els[0] if resumption_els else None
        token = (resumption_el.text or "").strip() if resumption_el is not None else None
        out: list[SearchCandidate] = []
        for rec in _find_all(root, "record"):
            header_els = [c for c in rec if _local_tag(c.tag) == "header"]
            header = header_els[0] if header_els else None
            ext_id = None
            if header is not None:
                for identifier in _find_all(header, "identifier"):
                    if identifier.text:
                        ext_id = identifier.text.strip()
                        break
            meta_els = [c for c in rec if _local_tag(c.tag) == "metadata"]
            meta = meta_els[0] if meta_els else None
            title = ""
            year = None
            link = ""
            license_raw = None
            if meta is not None:
                for t in _find_all(meta, "title"):
                    if t.text:
                        title = t.text.strip()
                        break
                for d in _find_all(meta, "date"):
                    if d.text:
                        year = d.text.strip()[:4]
                        break
                for id_el in _find_all(meta, "identifier"):
                    if id_el.text and id_el.text.strip().startswith("http"):
                        link = id_el.text.strip()
                        break
                for r in _find_all(meta, "rights"):
                    if r.text:
                        license_raw = r.text.strip()
                        break
            if not link and ext_id:
                link = ext_id
            out.append(
                build_candidate(
                    cluster_id=cluster_id,
                    source=self.source,
                    query_used=query,
                    title=title or "（無題）",
                    url=link,
                    year=year,
                    external_id=ext_id,
                    license_raw=license_raw,
                    license_field="rights" if license_raw else None,
                    bank=bank,
                    axis=axis,
                )
            )
            if len(out) >= limit:
                break
        return out, token or None