"""Report endpoints.

Read-only against the ``reports`` table:

- ``GET /api/v1/reports`` — paginated list of summaries.
- ``GET /api/v1/reports/{id}`` — single report detail, with rendered HTML and
  its adjacent reports (``previous`` = the row above it in the list, i.e. the
  nearest newer one; ``next`` = the row below, i.e. the nearest older one).
- ``GET /api/v1/reports/{id}/raw`` — raw markdown body.

Every response declares a ``response_model`` so OpenAPI is the
single source of truth for the frontend types. Rate limiting is wired through
the shared ``limiter`` instance registered by :mod:`progress.api.routes`.
"""

from __future__ import annotations

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from tortoise.expressions import Q

from progress.api.auth import get_current_user
from progress.api.markdown import render_markdown
from progress.api.routes._limiter import limiter
from progress.api.schemas import (
    PaginatedResponse,
    RawMarkdownResponse,
    ReportDetail,
    ReportSummary,
)
from progress.db.models.report import Report

logger = logging.getLogger(__name__)

router = APIRouter(tags=["reports"], dependencies=[Depends(get_current_user)])

#: The list order: newest first, ``id`` breaking ``created_at`` ties so the
#: sequence a reader walks with previous/next is the one the list page shows.
LIST_ORDER: tuple[str, ...] = ("-created_at", "-id")
_REVERSED_LIST_ORDER: tuple[str, ...] = ("created_at", "id")


@router.get(
    "/reports",
    response_model=PaginatedResponse[ReportSummary],
    status_code=status.HTTP_200_OK,
)
@limiter.limit("60 per minute")
async def list_reports(
    request: Request,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    report_type: Annotated[str | None, Query()] = None,
) -> PaginatedResponse[ReportSummary]:
    """Paginated list of report summaries (newest first)."""
    qs = Report.filter(repo_id__isnull=True).order_by(*LIST_ORDER)
    if report_type:
        qs = qs.filter(report_type=report_type)
    total = await qs.count()
    offset = (page - 1) * page_size
    rows = await qs.offset(offset).limit(page_size)
    items = [ReportSummary.model_validate(_serialize_row(r)) for r in rows]
    return PaginatedResponse[ReportSummary](
        items=items,
        page=page,
        page_size=page_size,
        total=total,
        has_next=(offset + page_size) < total,
    )


@router.get(
    "/reports/{report_id}",
    response_model=ReportDetail,
    status_code=status.HTTP_200_OK,
)
@limiter.limit("120 per minute")
async def get_report(request: Request, report_id: int) -> ReportDetail:
    """Single report detail with rendered HTML and its list neighbours."""
    row = await Report.get_or_none(id=report_id)
    if row is None:
        raise HTTPException(status_code=404, detail=f"report {report_id} not found")
    previous, nxt = await _adjacent_reports(row)
    payload = _serialize_row(row)
    payload["content"] = row.content or ""
    payload["rendered_html"] = render_markdown(row.content or "")
    payload["previous"] = previous.model_dump() if previous else None
    payload["next"] = nxt.model_dump() if nxt else None
    return ReportDetail.model_validate(payload)


async def _adjacent_reports(row: Report) -> tuple[ReportSummary | None, ReportSummary | None]:
    """Return ``(previous, next)``: the rows adjacent to ``row`` in list order.

    ``previous`` is the nearest report that the list shows above ``row`` (newer,
    or same ``created_at`` with a higher ``id``); ``next`` is the one below it.
    """
    newer = Q(created_at__gt=row.created_at) | Q(created_at=row.created_at, id__gt=row.id)
    older = Q(created_at__lt=row.created_at) | Q(created_at=row.created_at, id__lt=row.id)
    prev_row = await Report.filter(repo_id__isnull=True).filter(newer).order_by(*_REVERSED_LIST_ORDER).first()
    next_row = await Report.filter(repo_id__isnull=True).filter(older).order_by(*LIST_ORDER).first()
    previous = ReportSummary.model_validate(_serialize_row(prev_row)) if prev_row else None
    nxt = ReportSummary.model_validate(_serialize_row(next_row)) if next_row else None
    return previous, nxt


@router.get(
    "/reports/{report_id}/raw",
    response_model=RawMarkdownResponse,
    status_code=status.HTTP_200_OK,
)
@limiter.limit("120 per minute")
async def get_report_raw(request: Request, report_id: int) -> RawMarkdownResponse:
    """Raw markdown body for the report."""
    row = await Report.get_or_none(id=report_id)
    if row is None:
        raise HTTPException(status_code=404, detail=f"report {report_id} not found")
    return RawMarkdownResponse(
        id=row.id,
        report_type=row.report_type,
        title=row.title,
        markdown=row.content or "",
    )


def _serialize_row(row: Report) -> dict:  # ty:ignore[missing-type-argument]
    """Flatten a Report row into a JSON-friendly dict (no content — summary only)."""
    return {
        "id": row.id,
        "report_type": row.report_type,
        "title": row.title,
        "commit_hash": row.commit_hash,
        "previous_commit_hash": row.previous_commit_hash,
        "commit_count": row.commit_count,
        "markpost_url": row.markpost_url,
        "created_at": row.created_at.isoformat() if row.created_at else "",
    }


__all__ = ["router"]
