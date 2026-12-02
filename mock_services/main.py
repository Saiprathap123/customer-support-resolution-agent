import sqlite3
from collections.abc import Callable
from time import sleep as real_sleep
from uuid import UUID

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.providers.contracts import (
    ErrorCode,
    ProviderError,
    ProviderFailure,
    RefundReceipt,
    RefundRequest,
    Shipment,
    TicketReceipt,
    TicketUpdate,
)
from mock_services.behavior import simulate
from mock_services.config import MockSettings
from mock_services.store import ProviderStore


def create_app(
    settings: MockSettings | None = None,
    *,
    sleep: Callable[[float], None] = real_sleep,
) -> FastAPI:
    settings = settings or MockSettings()
    store = ProviderStore(settings.state_path)
    app = FastAPI(title="Local synthetic provider simulator", version="0.1.0")

    @app.exception_handler(ProviderError)
    async def provider_error(request: Request, exc: ProviderError) -> JSONResponse:
        statuses = {
            ErrorCode.NOT_FOUND: 404,
            ErrorCode.IDEMPOTENCY_CONFLICT: 409,
            ErrorCode.PAYMENT_MISMATCH: 422,
            ErrorCode.AMOUNT_EXCEEDED: 422,
            ErrorCode.PROVIDER_REJECTED: 502,
            ErrorCode.TIMEOUT: 504,
            ErrorCode.OUTCOME_UNKNOWN: 504,
        }
        return JSONResponse(
            status_code=statuses.get(exc.code, 503),
            content=ProviderFailure(code=exc.code, outcome_unknown=exc.outcome_unknown).model_dump(
                mode="json"
            ),
            headers={"Cache-Control": "no-store"},
        )

    @app.exception_handler(sqlite3.Error)
    async def store_error(request: Request, exc: sqlite3.Error) -> JSONResponse:
        return JSONResponse(
            status_code=503,
            content={"code": "UNAVAILABLE", "outcome_unknown": request.method != "GET"},
            headers={"Cache-Control": "no-store"},
        )

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content={"code": "PROVIDER_REJECTED", "outcome_unknown": False},
            headers={"Cache-Control": "no-store"},
        )

    @app.post("/payments/refunds", response_model=RefundReceipt)
    def refund(payload: RefundRequest) -> RefundReceipt:
        return simulate(settings.payments_mode, lambda: store.refund(payload), settings, sleep)

    @app.get("/payments/refunds/{tenant_id}/{key}", response_model=RefundReceipt)
    def lookup_refund(tenant_id: UUID, key: str) -> RefundReceipt:
        result = simulate(
            settings.refund_lookup_mode,
            lambda: store.lookup_refund(tenant_id, key),
            settings,
            sleep,
        )
        if result is None:
            raise ProviderError(ErrorCode.NOT_FOUND)
        return result

    @app.get("/shipping/{tenant_id}/{order_id}", response_model=Shipment)
    def shipment(tenant_id: UUID, order_id: UUID) -> Shipment:
        result = simulate(
            settings.shipping_mode, lambda: store.get_shipment(tenant_id, order_id), settings, sleep
        )
        if result is None:
            raise ProviderError(ErrorCode.NOT_FOUND)
        return result

    @app.post("/ticketing/updates", response_model=TicketReceipt)
    def update_ticket(payload: TicketUpdate) -> TicketReceipt:
        return simulate(
            settings.ticketing_mode, lambda: store.update_ticket(payload), settings, sleep
        )

    @app.get("/ticketing/{tenant_id}/{ticket_id}", response_model=TicketReceipt)
    def ticket(tenant_id: UUID, ticket_id: UUID) -> TicketReceipt:
        result = simulate(
            settings.ticketing_mode, lambda: store.get_ticket(tenant_id, ticket_id), settings, sleep
        )
        if result is None:
            raise ProviderError(ErrorCode.NOT_FOUND)
        return result

    return app
