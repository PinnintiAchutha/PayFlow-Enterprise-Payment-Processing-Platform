"""Device fingerprint ring graph correlation and automated card-testing attack detector."""

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from app.core.identifiers import generate_reference


@dataclass(frozen=True, slots=True)
class TelemetrySignal:
    """Captured device/network telemetry attached to an auth or checkout attempt."""

    user_id: str
    device_fingerprint: str
    ip_subnet: str
    card_last4_or_token: str
    amount: Decimal
    succeeded: bool
    occurred_at: datetime


@dataclass(frozen=True, slots=True)
class RiskClusterFinding:
    """Connected device/account collusion ring flagged by graph analysis."""

    cluster_reference: str
    shared_devices: list[str]
    linked_user_ids: list[str]
    linked_ip_subnets: list[str]
    ring_risk_score: int
    card_testing_suspected: bool
    reasons: list[str] = field(default_factory=list)


class DeviceGraphAnalyzer:
    """Builds bipartite user-device graphs to uncover collusion rings and BIN testing."""

    def __init__(
        self,
        *,
        ring_min_linked_users: int = 3,
        card_testing_probe_threshold: int = 5,
        probe_amount_ceiling: Decimal = Decimal("5.00"),
    ) -> None:
        self.ring_min_linked_users = ring_min_linked_users
        self.card_testing_probe_threshold = card_testing_probe_threshold
        self.probe_amount_ceiling = probe_amount_ceiling
        self._signals: list[TelemetrySignal] = []

    def ingest_signal(self, signal: TelemetrySignal) -> None:
        """Record a telemetry event into the sliding risk graph buffer."""
        self._signals.append(signal)

    def detect_collusion_rings(
        self,
        *,
        window_hours: int = 24,
        as_of: datetime | None = None,
    ) -> list[RiskClusterFinding]:
        """Discover connected user-device components exceeding ring or card-testing limits."""
        now = as_of or datetime.now(UTC)
        cutoff = now - timedelta(hours=window_hours)
        recent = [s for s in self._signals if s.occurred_at >= cutoff]
        if not recent:
            return []

        user_to_devices: dict[str, set[str]] = defaultdict(set)
        device_to_users: dict[str, set[str]] = defaultdict(set)
        user_signals: dict[str, list[TelemetrySignal]] = defaultdict(list)

        for sig in recent:
            user_to_devices[sig.user_id].add(sig.device_fingerprint)
            device_to_users[sig.device_fingerprint].add(sig.user_id)
            user_signals[sig.user_id].append(sig)

        visited_users: set[str] = set()
        findings: list[RiskClusterFinding] = []

        for seed_user in sorted(user_to_devices):
            if seed_user in visited_users:
                continue

            queue = [seed_user]
            comp_users: set[str] = set()
            comp_devices: set[str] = set()
            while queue:
                uid = queue.pop()
                if uid in visited_users:
                    continue
                visited_users.add(uid)
                comp_users.add(uid)
                for dev in user_to_devices[uid]:
                    comp_devices.add(dev)
                    for peer in device_to_users[dev]:
                        if peer not in visited_users:
                            queue.append(peer)

            comp_sigs = [sig for u in comp_users for sig in user_signals[u]]
            subnets = sorted({s.ip_subnet for s in comp_sigs})
            micro_probes = [
                s
                for s in comp_sigs
                if s.amount <= self.probe_amount_ceiling and not s.succeeded
            ]
            distinct_instruments = {s.card_last4_or_token for s in micro_probes}

            card_testing = (
                len(micro_probes) >= self.card_testing_probe_threshold
                and len(distinct_instruments) >= 3
            )
            multi_account_ring = len(comp_users) >= self.ring_min_linked_users

            if not (multi_account_ring or card_testing):
                continue

            score = 0
            reasons: list[str] = []
            if multi_account_ring:
                score += min(55, len(comp_users) * 15)
                reasons.append(
                    f"{len(comp_users)} accounts share connected device fingerprints."
                )
            if card_testing:
                score += 45
                reasons.append(
                    f"{len(micro_probes)} declined micro-probes across "
                    f"{len(distinct_instruments)} instruments."
                )
            if len(subnets) >= 3:
                score += 10
                reasons.append(f"Distributed across {len(subnets)} IP subnets.")

            findings.append(
                RiskClusterFinding(
                    cluster_reference=generate_reference("ring"),
                    shared_devices=sorted(comp_devices),
                    linked_user_ids=sorted(comp_users),
                    linked_ip_subnets=subnets,
                    ring_risk_score=min(100, score),
                    card_testing_suspected=card_testing,
                    reasons=reasons,
                )
            )

        return sorted(findings, key=lambda f: f.ring_risk_score, reverse=True)
