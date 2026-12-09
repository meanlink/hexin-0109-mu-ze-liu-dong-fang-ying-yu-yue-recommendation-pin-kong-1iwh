"""Invitation screening, delivery permissions and provider receipt commands."""
from domain import audience, budget, cancellations, delivery, recommending, sessions

ADMIN = {"admin"}
STAFF = {"admin", "operator"}
ALL = {"admin", "operator", "viewer"}

OPERATIONS = {
    "register-tour-venue": (sessions.register, ADMIN),
    "publish-screening": (sessions.publish, STAFF),
    "cancel-screening": (sessions.cancel, STAFF),
    "triage-cancelled-invites": (cancellations.sweep, STAFF),
    "record-venue-cancellation-notice": (cancellations.complete, STAFF),
    "screening-cancellation-triage": (cancellations.read, STAFF),
    "screening-card": (sessions.programme_card, ALL),
    "set-household-preferences": (audience.profile, STAFF),
    "add-channel-consent": (audience.consent, STAFF),
    "withdraw-channel-consent": (audience.withdraw, STAFF),
    "household-card": (audience.household_card, STAFF),
    "current-fatigue-budget": (budget.read_balance, STAFF),
    "reserve-invitation": (budget.reserve, STAFF),
    "recommend-tour": (recommending.recommend, STAFF),
    "recommendation-batch": (recommending.saved_batch, STAFF),
    "start-provider-handoff": (delivery.offer, STAFF),
    "stop-reserved-invite": (delivery.reservation_stop, STAFF),
    "record-provider-receipt": (delivery.receipt, STAFF),
    "invitation-trace": (delivery.inspect, STAFF),
    "review-provider-outbox": (delivery.review_outbox, STAFF),
}

NO_REPLAY = {
    "screening-card", "household-card", "current-fatigue-budget", "reserve-invitation",
    "recommend-tour", "recommendation-batch", "start-provider-handoff", "invitation-trace",
    "review-provider-outbox", "screening-cancellation-triage",
}
