from __future__ import annotations

# Confirmed via IRDB OAI-PMH Identify / ListMetadataFormats / ListSets (2026-12-31).
IRDB_OAI_BASE_URL = "https://irdb.nii.ac.jp/oai"
IRDB_OAI_METADATA_PREFIX_DEFAULT = "jpcoar_2.0"
# setSpec from ListSets; not the paper-fetcher cluster id (e.g. CLU-TEST).
IRDB_OAI_SET_DEFAULT = "irdb"