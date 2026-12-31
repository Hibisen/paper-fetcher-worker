from __future__ import annotations

import logging

logger = logging.getLogger(__name__)


def log_search_stage_counts(
    *,
    source: str,
    cluster_id: str,
    raw_response_hits: int | None,
    extracted_candidates_count: int,
) -> None:
    """Log response-level hits vs post-parse candidate count for dry-run diagnosis."""
    logger.info(
        "%s cluster=%s raw_response_hits=%s extracted_candidates_count=%s",
        source,
        cluster_id,
        raw_response_hits if raw_response_hits is not None else "unknown",
        extracted_candidates_count,
    )