import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from logging.config import dictConfig
from time import perf_counter
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.api.agent import agent_router
from app.api.approvals import approval_router
from app.api.assessments import assessment_router
from app.api.auth import auth_router
from app.api.dependencies import auth_dependencies
from app.api.investigation import investigation_router
from app.api.policies import policy_router
from app.api.refunds import refund_router
from app.api.tickets import ticket_router
from app.auth.access import AccessDenied, OrderNotFound
from app.auth.tokens import AuthenticationError, TokenVerifier
from app.config import Settings, get_settings
from app.db.session import make_engine
from app.schemas.common import ErrorResponse
from app.services.agent_handoff import HandoffConflict
from app.services.approvals import ApprovalConflict, ApprovalNotFound
from app.services.assessments import AssessmentFormatError, AssessmentNotFound, ProposalNotFound
from app.services.investigation import CaseChanged, CaseDataError
from app.services.policy_retrieval import PolicyDataError
from app.services.refunds import RefundConflict, RefundNotFound
from app.services.tickets import TicketNotFound

logger = logging.getLogger(__name__)


class HealthResponse(BaseModel):
    status: str


class RequestLoggingMiddleware:
    """Log IDs, methods, status and timing; exclude paths, bodies and credentials."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request_id = uuid4().hex
        started = perf_counter()
        status = 500

        async def send_response(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                message.setdefault("headers", []).append((b"x-request-id", request_id.encode()))
            await send(message)

        try:
            await self.app(scope, receive, send_response)
        finally:
            logger.info(
                "request_completed request_id=%s method=%s status=%s duration_ms=%.2f",
                request_id,
                scope["method"],
                status,
                (perf_counter() - started) * 1000,
            )


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        dictConfig(
            {
                "version": 1,
                "disable_existing_loggers": False,
                "formatters": {
                    "standard": {"format": "%(asctime)s %(levelname)s %(name)s %(message)s"}
                },
                "handlers": {
                    "console": {"class": "logging.StreamHandler", "formatter": "standard"}
                },
                "root": {"handlers": ["console"], "level": settings.log_level},
                # OAuth callbacks carry codes in query strings; use our redacted request log.
                "loggers": {"uvicorn.access": {"handlers": [], "propagate": False}},
            }
        )
        app.state.engine = make_engine(settings)
        try:
            yield
        finally:
            app.state.engine.dispose()

    app = FastAPI(
        title="Customer Support Resolution",
        version="0.1.0",
        lifespan=lifespan,
        swagger_ui_parameters={"persistAuthorization": False},
        swagger_ui_init_oauth={
            "clientId": settings.auth0_client_id or "",
            "usePkceWithAuthorizationCodeGrant": True,
            "scopes": "openid",
            "additionalQueryStringParams": {"audience": settings.auth0_audience},
        }
        if settings.auth0_domain
        else None,
    )
    app.state.token_verifier = TokenVerifier(settings) if settings.auth0_domain else None
    app.add_middleware(RequestLoggingMiddleware)
    identity_dependency, session_dependency = auth_dependencies(settings)
    app.include_router(agent_router(settings, identity_dependency, session_dependency))
    app.include_router(auth_router(identity_dependency, session_dependency))
    app.include_router(ticket_router(identity_dependency, session_dependency))
    app.include_router(assessment_router(identity_dependency, session_dependency))
    app.include_router(policy_router(identity_dependency, session_dependency))
    app.include_router(investigation_router(settings, identity_dependency, session_dependency))
    app.include_router(approval_router(identity_dependency, session_dependency))
    app.include_router(refund_router(settings, identity_dependency, session_dependency))

    @app.exception_handler(HandoffConflict)
    async def handoff_error(request: Request, exc: HandoffConflict) -> JSONResponse:
        return JSONResponse(
            status_code=409,
            content=ErrorResponse(
                error_code=exc.code,
                retryable=exc.retryable,
                message="Agent proposal could not be completed",
            ).model_dump(),
            headers={"Cache-Control": "no-store"},
        )

    @app.exception_handler(CaseDataError)
    @app.exception_handler(CaseChanged)
    async def case_error(request: Request, exc: CaseDataError | CaseChanged) -> JSONResponse:
        changed = isinstance(exc, CaseChanged)
        return JSONResponse(
            status_code=409,
            content=ErrorResponse(
                error_code="CASE_CHANGED_RETRY" if changed else "CASE_DATA_INVALID",
                retryable=changed,
                message="Case evidence cannot be used",
            ).model_dump(),
            headers={"Cache-Control": "no-store"},
        )

    @app.exception_handler(PolicyDataError)
    async def policy_error(request: Request, exc: PolicyDataError) -> JSONResponse:
        return JSONResponse(
            status_code=409,
            content=ErrorResponse(
                error_code="POLICY_DATA_INVALID",
                retryable=False,
                message="Stored policy evidence cannot be used",
            ).model_dump(),
            headers={"Cache-Control": "no-store"},
        )

    @app.exception_handler(RefundConflict)
    @app.exception_handler(RefundNotFound)
    async def refund_error(request: Request, exc: RefundConflict | RefundNotFound) -> JSONResponse:
        return JSONResponse(
            status_code=404 if isinstance(exc, RefundNotFound) else 409,
            content=ErrorResponse(
                error_code=exc.code if isinstance(exc, RefundConflict) else "REFUND_NOT_FOUND",
                retryable=False,
                message="Refund command could not be completed",
            ).model_dump(),
            headers={"Cache-Control": "no-store"},
        )

    @app.exception_handler(ApprovalConflict)
    @app.exception_handler(ApprovalNotFound)
    async def approval_error(
        request: Request,
        exc: ApprovalConflict | ApprovalNotFound,
    ) -> JSONResponse:
        return JSONResponse(
            status_code=404 if isinstance(exc, ApprovalNotFound) else 409,
            content=ErrorResponse(
                error_code=exc.code.value
                if isinstance(exc, ApprovalConflict)
                else "APPROVAL_NOT_FOUND",
                retryable=False,
                message="Approval request could not be completed",
            ).model_dump(),
            headers={"Cache-Control": "no-store"},
        )

    @app.exception_handler(AssessmentFormatError)
    @app.exception_handler(AssessmentNotFound)
    @app.exception_handler(ProposalNotFound)
    async def assessment_error(
        request: Request,
        exc: AssessmentFormatError | AssessmentNotFound | ProposalNotFound,
    ) -> JSONResponse:
        code, message = {
            AssessmentFormatError: (
                "ASSESSMENT_FORMAT_UNSUPPORTED",
                "Stored assessment cannot be used",
            ),
            AssessmentNotFound: ("WORKFLOW_NOT_FOUND", "Workflow run not found"),
            ProposalNotFound: ("PROPOSAL_NOT_FOUND", "Proposal not found"),
        }[type(exc)]
        error = ErrorResponse(error_code=code, retryable=False, message=message)
        return JSONResponse(
            status_code=409 if isinstance(exc, AssessmentFormatError) else 404,
            content=error.model_dump(),
            headers={"Cache-Control": "no-store"},
        )

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        error = ErrorResponse(
            error_code="INVALID_REQUEST" if exc.status_code == 400 else "HTTP_ERROR",
            retryable=False,
            message="Request could not be completed",
        )
        return JSONResponse(
            status_code=exc.status_code,
            content=error.model_dump(),
            headers={**(exc.headers or {}), "Cache-Control": "no-store"},
        )

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, exc: RequestValidationError) -> JSONResponse:
        error = ErrorResponse(
            error_code="INVALID_REQUEST",
            retryable=False,
            message="Request parameters or body are invalid",
        )
        return JSONResponse(
            status_code=422, content=error.model_dump(), headers={"Cache-Control": "no-store"}
        )

    @app.exception_handler(TicketNotFound)
    async def ticket_not_found(request: Request, exc: TicketNotFound) -> JSONResponse:
        error = ErrorResponse(
            error_code="TICKET_NOT_FOUND", retryable=False, message="Ticket not found"
        )
        return JSONResponse(
            status_code=404, content=error.model_dump(), headers={"Cache-Control": "no-store"}
        )

    @app.exception_handler(AuthenticationError)
    async def authentication_error(request: Request, exc: AuthenticationError) -> JSONResponse:
        error = ErrorResponse(error_code=exc.code, retryable=exc.retryable, message=exc.message)
        headers = {"Cache-Control": "no-store"}
        if exc.status == 401:
            headers["WWW-Authenticate"] = "Bearer"
        return JSONResponse(status_code=exc.status, content=error.model_dump(), headers=headers)

    @app.exception_handler(AccessDenied)
    async def access_denied(request: Request, exc: AccessDenied) -> JSONResponse:
        error = ErrorResponse(
            error_code="ACCESS_DENIED", retryable=False, message="Business access is not permitted"
        )
        return JSONResponse(
            status_code=403, content=error.model_dump(), headers={"Cache-Control": "no-store"}
        )

    @app.exception_handler(OrderNotFound)
    async def order_not_found(request: Request, exc: OrderNotFound) -> JSONResponse:
        error = ErrorResponse(
            error_code="ORDER_NOT_FOUND", retryable=False, message="Order not found"
        )
        return JSONResponse(
            status_code=404, content=error.model_dump(), headers={"Cache-Control": "no-store"}
        )

    @app.exception_handler(SQLAlchemyError)
    async def database_error(request: Request, exc: SQLAlchemyError) -> JSONResponse:
        logger.warning("database_request_failed")
        error = ErrorResponse(
            error_code="DATABASE_UNAVAILABLE",
            retryable=request.method in ("GET", "HEAD"),
            message="Database operation is unavailable",
        )
        return JSONResponse(
            status_code=503, content=error.model_dump(), headers={"Cache-Control": "no-store"}
        )

    @app.get("/health", response_model=HealthResponse)
    def health() -> HealthResponse:
        return HealthResponse(status="ok")

    @app.get("/ready", response_model=HealthResponse, responses={503: {"model": ErrorResponse}})
    def ready(request: Request) -> HealthResponse | JSONResponse:
        try:
            with request.app.state.engine.connect() as connection:
                connection.execute(text("SELECT 1"))
        except SQLAlchemyError:
            logger.warning("database_unavailable")
            error = ErrorResponse(
                error_code="DATABASE_UNAVAILABLE",
                retryable=True,
                message="Database is unavailable",
            )
            return JSONResponse(status_code=503, content=error.model_dump())
        return HealthResponse(status="ready")

    return app
