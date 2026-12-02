"""Versioned, fictional records; no network calls or financial execution."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid5

from faker import Faker

from app.db.models import (
    Base,
    Customer,
    Delivery,
    InspectionStatus,
    Order,
    OrderItem,
    Payment,
    PaymentStatus,
    PolicyChunk,
    PolicyDocument,
    Product,
    Return,
    Ticket,
    TicketCategory,
)

DEMO_TIME = datetime(2026, 12, 1, 12, tzinfo=UTC)
DEMO_NAMESPACE = UUID("990cd6f9-17e1-4593-962c-772ace663050")
DEMO_TENANT_ID = uuid5(DEMO_NAMESPACE, "demo-v1:tenant")


def demo_id(table: str, key: str) -> UUID:
    return uuid5(DEMO_NAMESPACE, f"demo-v1:{table}:{key}")


def _record[T: Base](model: type[T], key: str, **fields: object) -> T:
    return model(
        id=demo_id(model.__tablename__, key),
        tenant_id=DEMO_TENANT_ID,
        created_at=DEMO_TIME,
        **fields,
    )


@dataclass(frozen=True)
class DemoScenario:
    slug: str
    product: str
    customer: int
    summary: str
    category: TicketCategory = TicketCategory.REFUND
    delivered_days_ago: int | None = 14
    return_after_days: int | None = 5
    received: bool = True
    inspection: InspectionStatus = InspectionStatus.PASSED
    payment: PaymentStatus = PaymentStatus.CAPTURED
    quantity: int = 1


SCENARIOS = (
    DemoScenario(
        "eligible_refund",
        "headphones",
        1,
        "I returned my headphones and inspection passed, but my refund has not arrived.",
    ),
    DemoScenario(
        "return_in_transit",
        "keyboard",
        2,
        "I shipped my keyboard back. Can you refund it?",
        received=False,
        inspection=InspectionStatus.PENDING,
    ),
    DemoScenario(
        "inspection_failed",
        "earbuds",
        3,
        "My returned earbuds failed inspection. Please explain the next step.",
        inspection=InspectionStatus.FAILED,
        quantity=2,
    ),
    DemoScenario(
        "late_return",
        "mouse",
        1,
        "I requested a mouse return 31 days after delivery. Can I receive a refund?",
        delivered_days_ago=45,
        return_after_days=31,
    ),
    DemoScenario(
        "above_cap",
        "speaker",
        2,
        "My speaker return passed inspection. I am waiting for the refund.",
    ),
    DemoScenario(
        "payment_pending",
        "monitor",
        3,
        "My monitor was returned, but the payment record still shows pending.",
        payment=PaymentStatus.PENDING,
    ),
    DemoScenario(
        "order_in_transit",
        "headphones",
        2,
        "Where are my headphones? Tracking still says in transit.",
        category=TicketCategory.ORDER_STATUS,
        delivered_days_ago=None,
        return_after_days=None,
    ),
    DemoScenario(
        "damaged_missing_evidence",
        "monitor",
        1,
        "My monitor arrived with a cracked corner. I have not supplied photos yet.",
        category=TicketCategory.DAMAGED_ITEM,
        delivered_days_ago=2,
        return_after_days=None,
    ),
)

PRODUCTS = (
    ("headphones", "Aurora Wireless Headphones", 249900),
    ("keyboard", "Orbit Mechanical Keyboard", 349900),
    ("earbuds", "Ripple Bluetooth Earbuds", 199900),
    ("mouse", "Comet Wireless Mouse", 149900),
    ("speaker", "Summit Home Speaker", 1499900),
    ("monitor", "Horizon 24-inch Monitor", 899900),
)

POLICIES = {
    "refund": (
        "Whole-order INR refunds require one fully captured payment matching the order amount "
        "and currency. No partial returns, split payments, fees or automatic exceptions.",
        "Request the whole-order return within 30 days after confirmed delivery. The return "
        "must be received and pass inspection. The policy version is selected by delivery date.",
        "Every refund needs human approval of the exact proposal, valid for 24 hours. "
        "Revalidate material facts, eligibility and balance before execution. Refund the full "
        "paid amount only, with an execution cap of INR 10,000 inclusive. Larger cases escalate. "
        "Prior refunds and reservations prevent a second full refund.",
    ),
    "damaged_item": (
        "Collect evidence for damaged-item complaints and route to human review. A complaint "
        "alone does not establish refund eligibility; missing evidence needs clarification.",
    ),
    "shipping": (
        "Report only the latest confirmed provider shipment facts. Do not invent delivery "
        "dates or claim delivery when the provider reports the shipment is in transit.",
    ),
}


def build_demo_records() -> list[Base]:
    """Return fresh records in foreign-key insertion order, with fixed fixture timestamps."""
    fake = Faker("en_IN")
    fake.seed_instance(20261201)
    records: list[Base] = [
        _record(
            Customer,
            str(number),
            name=fake.name(),
            email=f"customer{number}@example.test",
            external_auth_subject=f"demo:customer:{number}",
        )
        for number in range(1, 4)
    ]
    records.extend(
        _record(Product, key, name=name, sku=f"DEMO-{key.upper()}") for key, name, _ in PRODUCTS
    )
    for name, sections in POLICIES.items():
        document = _record(
            PolicyDocument,
            name,
            name=name,
            version="v1",
            effective_from=datetime(2026, 1, 1, tzinfo=UTC),
            source_uri=f"synthetic:demo-v1/{name}",
        )
        records.append(document)
        records.extend(
            _record(
                PolicyChunk,
                f"{name}:{number}",
                document_id=document.id,
                section_reference=f"section_{number}",
                content=content,
                embedding=None,
                chunk_metadata={"synthetic": True, "dataset": "demo-v1"},
            )
            for number, content in enumerate(sections, 1)
        )
    prices = {key: price for key, _, price in PRODUCTS}
    for case in SCENARIOS:
        delivered = (
            DEMO_TIME - timedelta(days=case.delivered_days_ago)
            if case.delivered_days_ago is not None
            else None
        )
        order = _record(
            Order,
            case.slug,
            customer_id=demo_id("customers", str(case.customer)),
            status="delivered" if delivered else "shipped",
            currency="INR",
            paid_amount_minor=prices[case.product] * case.quantity,
            refunded_amount_minor=0,
            reserved_amount_minor=0,
            delivered_at=delivered,
        )
        records.extend(
            [
                order,
                _record(
                    OrderItem,
                    case.slug,
                    order_id=order.id,
                    product_id=demo_id("products", case.product),
                    quantity=case.quantity,
                    paid_amount_minor=order.paid_amount_minor,
                ),
                _record(
                    Payment,
                    case.slug,
                    order_id=order.id,
                    amount_minor=order.paid_amount_minor,
                    currency="INR",
                    status=case.payment,
                    provider_reference=f"synthetic_payment_{case.slug}",
                ),
                _record(
                    Delivery,
                    case.slug,
                    order_id=order.id,
                    status="delivered" if delivered else "in_transit",
                    delivered_at=delivered,
                    tracking_reference=f"synthetic_tracking_{case.slug}",
                ),
            ]
        )
        if delivered is not None and case.return_after_days is not None:
            requested = delivered + timedelta(days=case.return_after_days)
            records.append(
                _record(
                    Return,
                    case.slug,
                    order_id=order.id,
                    requested_at=requested,
                    received_at=requested + timedelta(days=2) if case.received else None,
                    status="received" if case.received else "in_transit",
                    inspection_status=case.inspection,
                )
            )
        records.append(
            _record(
                Ticket,
                case.slug,
                order_id=order.id,
                customer_id=order.customer_id,
                category=case.category,
                summary=case.summary,
                provider_sync_status="pending",
                status="awaiting_information"
                if case.category == TicketCategory.DAMAGED_ITEM
                else "open",
            )
        )
    return records
