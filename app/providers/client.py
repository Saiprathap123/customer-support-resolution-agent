"""Loopback-only mock transport; no retries or application database operations."""

import math
from types import TracebackType
from typing import TypeVar
from urllib.parse import quote, urlsplit
from uuid import UUID

import httpx
from pydantic import BaseModel

from app.providers.contracts import (
    ERROR_HTTP_STATUSES,
    ErrorCode,
    ProviderError,
    ProviderFailure,
    RefundReceipt,
    RefundRequest,
    Shipment,
    TicketReceipt,
    TicketUpdate,
)

Result = TypeVar("Result", bound=BaseModel)


class MockProviderClient:
    def __init__(
        self,
        base_url: str = "http://127.0.0.1:8010",
        *,
        timeout_seconds: float = 1,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        url = urlsplit(base_url)
        if (
            url.scheme != "http"
            or url.hostname not in ("127.0.0.1", "localhost", "::1")
            or url.username
            or url.password
            or url.query
            or url.fragment
            or url.path not in ("", "/")
        ):
            raise ValueError("Mock provider URL must be a loopback HTTP origin")
        if not math.isfinite(timeout_seconds) or not 0 < timeout_seconds <= 30:
            raise ValueError("Provider socket timeout must be between 0 and 30 seconds")
        self.http = httpx.Client(
            base_url=base_url,
            timeout=timeout_seconds,
            trust_env=False,
            follow_redirects=False,
            transport=transport,
        )

    def __enter__(self) -> "MockProviderClient":
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.http.close()

    def _request(
        self,
        method: str,
        path: str,
        response_type: type[Result],
        *,
        payload: BaseModel | None = None,
        allow_missing: bool = False,
    ) -> Result | None:
        write = method != "GET"
        try:
            response = self.http.request(
                method, path, json=payload.model_dump(mode="json") if payload else None
            )
        except httpx.TimeoutException:
            raise ProviderError(ErrorCode.TIMEOUT, outcome_unknown=write) from None
        except httpx.DecodingError:
            raise ProviderError(ErrorCode.INVALID_RESPONSE, outcome_unknown=write) from None
        except httpx.TransportError:
            raise ProviderError(ErrorCode.UNAVAILABLE, outcome_unknown=write) from None
        if response.status_code >= 400:
            try:
                failure = ProviderFailure.model_validate(response.json())
            except (ValueError, TypeError, RecursionError):
                raise ProviderError(ErrorCode.INVALID_RESPONSE, outcome_unknown=write) from None
            if ERROR_HTTP_STATUSES.get(failure.code) != response.status_code:
                raise ProviderError(ErrorCode.INVALID_RESPONSE, outcome_unknown=write)
            if (
                allow_missing
                and response.status_code == 404
                and failure.code == ErrorCode.NOT_FOUND
                and not failure.outcome_unknown
            ):
                return None
            definite_rejections = {
                ErrorCode.INVALID_REQUEST,
                ErrorCode.NOT_FOUND,
                ErrorCode.IDEMPOTENCY_CONFLICT,
                ErrorCode.PAYMENT_MISMATCH,
                ErrorCode.AMOUNT_EXCEEDED,
                ErrorCode.PROVIDER_REJECTED,
            }
            raise ProviderError(
                failure.code,
                outcome_unknown=failure.outcome_unknown
                or (write and failure.code not in definite_rejections),
            )
        if response.status_code != 200:
            raise ProviderError(ErrorCode.INVALID_RESPONSE, outcome_unknown=write)
        try:
            return response_type.model_validate(response.json())
        except (ValueError, TypeError, RecursionError):
            raise ProviderError(ErrorCode.INVALID_RESPONSE, outcome_unknown=write) from None

    @staticmethod
    def _match(receipt: BaseModel | None, expected: dict) -> None:
        if receipt is None or any(
            getattr(receipt, name) != value for name, value in expected.items()
        ):
            raise ProviderError(ErrorCode.INVALID_RESPONSE, outcome_unknown=True)

    def refund(self, request: RefundRequest) -> RefundReceipt:
        result = self._request("POST", "/payments/refunds", RefundReceipt, payload=request)
        self._match(result, request.model_dump())
        if result is None:
            raise ProviderError(ErrorCode.INVALID_RESPONSE, outcome_unknown=True)
        return result

    def lookup_refund(self, request: RefundRequest) -> RefundReceipt | None:
        result = self._request(
            "GET",
            f"/payments/refunds/{request.tenant_id}/{quote(request.idempotency_key, safe='')}",
            RefundReceipt,
            allow_missing=True,
        )
        if result is not None:
            self._match(result, request.model_dump())
        return result

    def get_shipment(self, tenant_id: UUID, order_id: UUID) -> Shipment | None:
        result = self._request(
            "GET", f"/shipping/{tenant_id}/{order_id}", Shipment, allow_missing=True
        )
        if result is not None:
            self._match(result, {"tenant_id": tenant_id, "order_id": order_id})
        return result

    def update_ticket(self, request: TicketUpdate) -> TicketReceipt:
        result = self._request("POST", "/ticketing/updates", TicketReceipt, payload=request)
        self._match(result, request.model_dump())
        if result is None:
            raise ProviderError(ErrorCode.INVALID_RESPONSE, outcome_unknown=True)
        return result

    def get_ticket(self, tenant_id: UUID, ticket_id: UUID) -> TicketReceipt | None:
        result = self._request(
            "GET", f"/ticketing/{tenant_id}/{ticket_id}", TicketReceipt, allow_missing=True
        )
        if result is not None:
            self._match(result, {"tenant_id": tenant_id, "ticket_id": ticket_id})
        return result
