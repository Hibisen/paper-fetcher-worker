from __future__ import annotations

import argparse
import hashlib
import json
import logging
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))

from extractors import extract_document_text
from incoming_common import prefilter_url_candidate, select_next_query
from incoming_fetch_http import HttpResponse, RetryHttpClient
from incoming_transport import build_transport_bundle
from license_nc import detect_nc_license
from search_adapters import SearchCandidate, search_all_sources

logger = logging.getLogger(__name__)

SCHEMA_VERSION = "1.0"
MIN_BODY_CHARS = 300
MAX_INLINE_BODY_CHARS = 5000
REPORTS_DIR = Path("manifests/incoming_reports")
CACHE_EXTRACT_DIR = Path(".cache/extracted")

SleepFn = Callable[[float], None]


def utc_batch_id(now: datetime | None = None) -> str:
    ts = now or datetime.now(timezone.utc)
    return ts.strftime("%Y%m%dT%H%M%SZ")


def candidate_prefilter_status(
    candidate: SearchCandidate,
    *,
    papers_csv: Path,
    skip_log: Path | None = None,
    license_log: Path | None = None,
) -> str | None:
    """Return fetch_status when candidate must not be fetched, else None."""
    if candidate.noise_flag:
        return "skipped_preFilter"
    if candidate.license_raw:
        hit, _field = detect_nc_license({"license": candidate.license_raw, "rights": candidate.license_raw})
        if hit:
            return "license_nc"
    decision = prefilter_url_candidate(
        url=candidate.url,
        paper_id=candidate.paper_id,
        papers_csv=papers_csv,
        skip_log=skip_log,
        license_log=license_log,
        license_sources=[
            {"license": candidate.license_raw or "", "rights": candidate.license_raw or ""},
        ]
        if candidate.license_raw
        else None,
    )
    if not decision.accept:
        if decision.reason == "license_nc":
            return "license_nc"
        return "skipped_preFilter"
    return None


def classify_extracted_text(
    text: str,
    *,
    metadata: dict[str, str] | None = None,
    candidate: SearchCandidate | None = None,
) -> tuple[str, str | None, str | None]:
    """
    Returns (fetch_status, license_raw, license_field).
    """
    sources: list[dict] = []
    if candidate and candidate.license_raw:
        sources.append({candidate.license_field or "license": candidate.license_raw})
    if metadata:
        sources.append(metadata)
    if text:
        sources.append({"usage_terms": text[:4000]})
    hit, field = detect_nc_license(*sources)
    if hit:
        raw = hit
        if candidate and candidate.license_raw:
            raw = candidate.license_raw
        elif metadata:
            for k, v in metadata.items():
                if hit.lower() in (v or "").lower():
                    raw = v
                    field = field or k
                    break
        return "license_nc", raw, field or "usage_terms"

    stripped = (text or "").strip()
    if not stripped:
        return "short_or_empty", None, None
    if len(stripped) < MIN_BODY_CHARS:
        return "short_or_empty", None, None
    return "ok", None, None


def result_record_from_candidate(
    candidate: SearchCandidate,
    *,
    fetch_status: str,
    batch_id: str,
    fetched_at: str,
    body_text: str | None = None,
    text_sha256: str | None = None,
    text_path: str | None = None,
    license_raw: str | None = None,
    license_field: str | None = None,
    error: str | None = None,
    prefilter_detail: str | None = None,
) -> dict[str, Any]:
    rec: dict[str, Any] = {
        "paper_id": candidate.paper_id,
        "cluster_id": candidate.cluster_id,
        "source": candidate.source,
        "query_used": candidate.query_used,
        "title": candidate.title,
        "year": candidate.year,
        "url": candidate.url,
        "normalized_url": candidate.normalized_url,
        "axis": candidate.axis,
        "noise_flag": candidate.noise_flag,
        "noise_reason": candidate.noise_reason,
        "fetch_status": fetch_status,
        "status": fetch_status,
        "fetched_at": fetched_at,
        "error": error or "",
        "license_raw": license_raw or candidate.license_raw,
        "license_field": license_field or candidate.license_field,
        "text_sha256": text_sha256,
        "body_text": body_text,
        "text_path": text_path,
    }
    if prefilter_detail:
        rec["prefilter_detail"] = prefilter_detail
    if fetch_status == "ok" and body_text and text_sha256:
        rec["payload"] = {
            "paper_id": candidate.paper_id,
            "cluster_id": candidate.cluster_id,
            "source_url": candidate.url,
            "sha256": text_sha256,
            "text": body_text,
        }
    return rec


def store_body_text(
    text: str,
    *,
    batch_id: str,
    paper_id: str,
    cache_root: Path | None = None,
) -> tuple[str | None, str | None, str]:
    """
    Returns (body_text_inline, text_path, text_sha256).
    Bodies longer than MAX_INLINE_BODY_CHARS are written under cache_root; inline body is None.
    """
    sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
    if len(text) <= MAX_INLINE_BODY_CHARS:
        return text, None, sha
    root = cache_root or CACHE_EXTRACT_DIR
    rel = Path(".cache/extracted") / batch_id / f"{paper_id}.txt"
    dest = root / batch_id / f"{paper_id}.txt"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(text, encoding="utf-8")
    return None, rel.as_posix(), sha


def fetch_and_extract_candidate(
    candidate: SearchCandidate,
    http: RetryHttpClient,
    *,
    batch_id: str,
    fetched_at: str,
    html_extractor: Callable[[bytes], str] | None = None,
    pdf_extractor: Callable[[bytes], str] | None = None,
    cache_root: Path | None = None,
) -> dict[str, Any]:
    resp = http.fetch(candidate.url)
    if resp.error or resp.status_code == 0:
        return result_record_from_candidate(
            candidate,
            fetch_status="fetch_error",
            batch_id=batch_id,
            fetched_at=fetched_at,
            error=resp.error or "connection_error",
        )
    if resp.status_code in (403, 404) or resp.status_code >= 400:
        return result_record_from_candidate(
            candidate,
            fetch_status="fetch_error",
            batch_id=batch_id,
            fetched_at=fetched_at,
            error=f"http_{resp.status_code}",
        )

    ctype = ""
    for k, v in resp.headers.items():
        if k.lower() == "content-type":
            ctype = v
            break
    try:
        text, meta = extract_document_text(
            resp.content,
            ctype,
            html_extractor=html_extractor,
            pdf_extractor=pdf_extractor,
        )
    except Exception as exc:
        return result_record_from_candidate(
            candidate,
            fetch_status="short_or_empty",
            batch_id=batch_id,
            fetched_at=fetched_at,
            error=type(exc).__name__,
        )

    status, lic_raw, lic_field = classify_extracted_text(text, metadata=meta, candidate=candidate)
    if status != "ok":
        return result_record_from_candidate(
            candidate,
            fetch_status=status,
            batch_id=batch_id,
            fetched_at=fetched_at,
            license_raw=lic_raw,
            license_field=lic_field,
            error="" if status == "license_nc" else f"len={len((text or '').strip())}",
        )

    inline, path, sha = store_body_text(text, batch_id=batch_id, paper_id=candidate.paper_id, cache_root=cache_root)
    return result_record_from_candidate(
        candidate,
        fetch_status="ok",
        batch_id=batch_id,
        fetched_at=fetched_at,
        body_text=inline,
        text_sha256=sha,
        text_path=path,
    )


def build_report(
    *,
    batch_id: str,
    cluster_id: str,
    query_used: str,
    results: list[dict[str, Any]],
    created_at: str | None = None,
) -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "batch_id": batch_id,
        "created_at": created_at or datetime.now(timezone.utc).isoformat(),
        "cluster_id": cluster_id,
        "query_used": query_used,
        "count": len(results),
        "results": results,
    }


def process_candidates(
    candidates: list[SearchCandidate],
    *,
    papers_csv: Path,
    http: RetryHttpClient | None = None,
    batch_id: str | None = None,
    skip_log: Path | None = None,
    license_log: Path | None = None,
    html_extractor: Callable[[bytes], str] | None = None,
    pdf_extractor: Callable[[bytes], str] | None = None,
    cache_root: Path | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    batch_id = batch_id or utc_batch_id()
    fetched_at = datetime.now(timezone.utc).isoformat()
    cluster_id = candidates[0].cluster_id if candidates else ""
    query_used = candidates[0].query_used if candidates else ""
    results: list[dict[str, Any]] = []

    for cand in candidates:
        skip_status = candidate_prefilter_status(
            cand,
            papers_csv=papers_csv,
            skip_log=skip_log,
            license_log=license_log,
        )
        if skip_status:
            lic_raw, lic_field = None, None
            if skip_status == "license_nc":
                lic_raw = cand.license_raw
                lic_field = cand.license_field or "license"
            results.append(
                result_record_from_candidate(
                    cand,
                    fetch_status=skip_status,
                    batch_id=batch_id,
                    fetched_at=fetched_at,
                    license_raw=lic_raw,
                    license_field=lic_field,
                    prefilter_detail=cand.noise_reason or skip_status,
                )
            )
            continue
        if http is None:
            results.append(
                result_record_from_candidate(
                    cand,
                    fetch_status="fetch_error",
                    batch_id=batch_id,
                    fetched_at=fetched_at,
                    error="no_http_client",
                )
            )
            continue
        results.append(
            fetch_and_extract_candidate(
                cand,
                http,
                batch_id=batch_id,
                fetched_at=fetched_at,
                html_extractor=html_extractor,
                pdf_extractor=pdf_extractor,
                cache_root=cache_root,
            )
        )

    report = build_report(
        batch_id=batch_id,
        cluster_id=cluster_id,
        query_used=query_used,
        results=results,
        created_at=fetched_at,
    )
    if not dry_run:
        out_path = REPORTS_DIR / f"{batch_id}.json"
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        report["report_path"] = out_path.as_posix()
    return report


def run_search_and_fetch(
    cluster_id: str,
    *,
    query: str | None = None,
    limit: int = 10,
    papers_csv: Path,
    search_transport_map: dict[str, Callable[[str], str]] | None = None,
    body_transport: Callable[[str], HttpResponse] | None = None,
    sleep_fn: SleepFn | None = None,
    dry_run: bool = False,
    html_extractor: Callable[[bytes], str] | None = None,
    pdf_extractor: Callable[[bytes], str] | None = None,
    cache_root: Path | None = None,
) -> dict[str, Any]:
    if not query:
        selected = select_next_query(cluster_id)
        if not selected:
            raise RuntimeError(f"No query available for cluster {cluster_id}")
        query = selected["query"]
    candidates = search_all_sources(
        query,
        cluster_id,
        limit,
        transport_map=search_transport_map,
    )
    if body_transport is not None:
        http = RetryHttpClient(body_transport, sleep_fn=sleep_fn)
    else:
        http = None
    return process_candidates(
        candidates,
        papers_csv=papers_csv,
        http=http,
        dry_run=dry_run,
        html_extractor=html_extractor,
        pdf_extractor=pdf_extractor,
        cache_root=cache_root,
    )


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    parser = argparse.ArgumentParser(description="Fetch and extract bodies for incoming search candidates")
    parser.add_argument("--cluster", required=True, help="cluster_id from query_bank.yaml")
    parser.add_argument("--query", default=None, help="Override search query (default: rotate from query_bank)")
    parser.add_argument("--limit", type=int, default=10)
    parser.add_argument("--papers-csv", default="papers.csv", type=Path)
    parser.add_argument(
        "--live",
        action="store_true",
        help="Enable live HTTP (or set INCOMING_LIVE_HTTP=1). Default is offline empty search.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Do not write manifests/incoming_reports/*.json",
    )
    args = parser.parse_args()
    if not args.papers_csv.is_file():
        raise SystemExit(f"papers.csv not found: {args.papers_csv}")

    bundle = build_transport_bundle(live=args.live)
    logger.info("fetch_incoming live_http=%s", bundle.live)
    report = run_search_and_fetch(
        args.cluster,
        query=args.query,
        limit=args.limit,
        papers_csv=args.papers_csv,
        search_transport_map=bundle.search_transport_map,
        body_transport=bundle.body_transport,
        dry_run=args.dry_run,
    )
    print(
        json.dumps(
            {
                "batch_id": report["batch_id"],
                "count": report["count"],
                "live_http": bundle.live,
                "report_path": report.get("report_path"),
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()