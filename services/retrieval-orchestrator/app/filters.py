"""Metadata-filtered retrieval helpers (CONTRACTS.md "Knowledge
repositories" / M6c).

Milvus's scalar `expr=` filters are plain boolean expressions over indexed
fields -- `build_file_id_expr` generalizes the `file_id == "..."` form this
module already used (single-file scoping for the "multi" route's
judge-triggered replan) into a reusable `IN (...)` form that also covers
"narrow retrieval to this set of files" -- e.g. a future MSSQL-side metadata
filter (by `original_name`, `created_at`, etc. against `file_metadata` /
`repository_files`) that first produces a candidate `file_id` list, then
narrows the Milvus search to just those ids with the expr this builds. That
two-phase pattern (MSSQL metadata filter -> candidate file_id list -> Milvus
expr) is the intended use; this module only builds the second half.
"""
from __future__ import annotations


def build_file_id_expr(file_ids: list[str] | None) -> str | None:
    """Build a Milvus scalar `expr=` filter scoping a search/query to one or
    more file_ids. Returns None (no filter) for an empty/missing list.
    """
    if not file_ids:
        return None
    if len(file_ids) == 1:
        return f'file_id == "{file_ids[0]}"'
    quoted = ", ".join(f'"{fid}"' for fid in file_ids)
    return f"file_id in [{quoted}]"
