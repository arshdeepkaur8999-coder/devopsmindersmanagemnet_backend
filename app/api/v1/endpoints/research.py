import uuid
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, Query

from app.api.deps import DbSession, WorkspaceContext, require_permission
from app.core.config import settings
from app.core.permissions import Permission
from app.core.rate_limit import rate_limit
from app.db.session import get_session_factory
from app.schemas.common import Page
from app.schemas.content import ContentDraftResponse
from app.schemas.lead import LeadOut
from app.schemas.research import (
    ContentBriefRequest, ReportAccepted, ReportOut, ReportStatus, ResearchCreateRequest, ResearchLeadRequest, SourceOut,
)
from app.tasks.dispatch import enqueue_research
from app.services import content_service, research_service as svc

router = APIRouter(prefix="/research", tags=["research"])
Reader = Annotated[WorkspaceContext, Depends(require_permission(Permission.WORKSPACE_READ))]
Researcher = Annotated[WorkspaceContext, Depends(require_permission(Permission.RESEARCH_WRITE))]
LeadManager = Annotated[WorkspaceContext, Depends(require_permission(Permission.LEADS_MANAGE))]
Writer = Annotated[WorkspaceContext, Depends(require_permission(Permission.CONTENT_WRITE))]


@router.post(
    "", status_code=202, response_model=ReportAccepted,
    dependencies=[Depends(rate_limit("research", settings.research_rate_limit))],
)
def create(data: ResearchCreateRequest, db: DbSession, ctx: Researcher, background: BackgroundTasks,
           factory=Depends(get_session_factory)):
    report = svc.create_report(db, ctx, data)
    db.commit()
    enqueue_research(background, factory, report.id)
    return ReportAccepted(id=report.id, status="queued")


@router.get("", response_model=Page[ReportOut])
def list_reports(db: DbSession, ctx: Reader, status: ReportStatus | None = None,
                 limit: Annotated[int, Query(ge=1, le=100)] = 25, cursor: str | None = None):
    items, nxt = svc.list_reports(db, ctx, status, limit, cursor)
    return Page[ReportOut](items=items, next_cursor=nxt)


@router.get("/{report_id}", response_model=ReportOut)
def get_report(report_id: uuid.UUID, db: DbSession, ctx: Reader):
    return svc.report_out(db, svc.get_report(db, ctx, report_id))


@router.get("/{report_id}/sources", response_model=Page[SourceOut])
def sources(report_id: uuid.UUID, db: DbSession, ctx: Reader,
            limit: Annotated[int, Query(ge=1, le=100)] = 50, cursor: str | None = None):
    items, nxt = svc.list_sources(db, ctx, report_id, limit, cursor)
    return Page[SourceOut](items=items, next_cursor=nxt)


@router.post("/{report_id}/mark-reviewed", response_model=ReportOut)
def mark_reviewed(report_id: uuid.UUID, db: DbSession, ctx: Researcher):
    r = svc.mark_reviewed(db, ctx, report_id)
    db.commit()
    return svc.report_out(db, r)


@router.post("/{report_id}/create-content-brief", status_code=201, response_model=ContentDraftResponse)
def create_content_brief(report_id: uuid.UUID, data: ContentBriefRequest, db: DbSession, ctx: Writer):
    item = svc.create_content_brief(db, ctx, report_id, data)
    db.commit()
    return content_service.to_out(item)


@router.post("/{report_id}/create-lead", status_code=201, response_model=LeadOut)
def create_lead(report_id: uuid.UUID, data: ResearchLeadRequest, db: DbSession, ctx: LeadManager):
    lead = svc.create_lead_from_report(db, ctx, report_id, data)
    db.commit()
    return lead
