import uuid
from typing import Protocol


class SubscriberLookup(Protocol):
    def is_subscribed(self, tenant_id: uuid.UUID, email: str) -> bool | None: ...


class UnknownSubscriberLookup:
    def is_subscribed(self, tenant_id: uuid.UUID, email: str) -> bool | None:
        return None


def get_subscriber_lookup() -> SubscriberLookup:
    return UnknownSubscriberLookup()
