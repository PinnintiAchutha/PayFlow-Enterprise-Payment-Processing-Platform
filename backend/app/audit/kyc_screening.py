"""Simulated AML watchlist screening, UBO ownership validation, and compliance scoring."""

from dataclasses import dataclass, field
from decimal import Decimal
from difflib import SequenceMatcher
from enum import StrEnum

from app.core.exceptions import ValidationError


class ScreeningDecision(StrEnum):
    """Automated simulated KYC/AML screening outcomes."""

    CLEAR = "clear"
    MANUAL_REVIEW = "manual_review"
    BLOCKED = "blocked"


@dataclass(frozen=True, slots=True)
class BeneficialOwner:
    """Ultimate Beneficial Owner declaration submitted during merchant onboarding."""

    full_name: str
    ownership_percent: Decimal
    country_code: str
    is_pep: bool = False


@dataclass(frozen=True, slots=True)
class WatchlistMatch:
    """Individual simulated watchlist fuzzy match finding."""

    matched_entry: str
    list_name: str
    similarity_score: float
    subject_name: str


@dataclass(frozen=True, slots=True)
class ComplianceScreeningResult:
    """Composite merchant and UBO screening report."""

    decision: ScreeningDecision
    risk_points: int
    matches: list[WatchlistMatch] = field(default_factory=list)
    findings: list[str] = field(default_factory=list)


class SimulatedComplianceScreener:
    """Performs offline simulated sanctions matching, UBO ownership summation, and PEP checks."""

    DEFAULT_WATCHLIST: dict[str, tuple[str, ...]] = {
        "SIM_SANCTIONS_GLOBAL": (
            "Crimson Shadow Syndicate",
            "Orion Shell Holdings Ltd",
            "Blackfin Offshore Trust",
        ),
        "SIM_ADVERSE_MEDIA": (
            "Apex Unlicensed Casino",
            "Quantum Fraud Brokers",
        ),
    }
    HIGH_RISK_JURISDICTIONS = frozenset({"XX", "ZZ", "KP", "IR"})

    def __init__(
        self,
        *,
        watchlist: dict[str, tuple[str, ...]] | None = None,
        fuzzy_review_threshold: float = 0.80,
        fuzzy_block_threshold: float = 0.94,
    ) -> None:
        self.watchlist = watchlist or self.DEFAULT_WATCHLIST
        self.fuzzy_review_threshold = fuzzy_review_threshold
        self.fuzzy_block_threshold = fuzzy_block_threshold

    @staticmethod
    def _normalize_entity(name: str) -> str:
        tokens = [
            tok.strip(".,").lower()
            for tok in name.split()
            if tok.strip(".,").lower() not in {"llc", "ltd", "inc", "corp", "gmbh"}
        ]
        return " ".join(tokens)

    def match_name(self, subject_name: str) -> list[WatchlistMatch]:
        """Run normalized fuzzy string similarity against offline simulated watchlists."""
        norm_subject = self._normalize_entity(subject_name)
        if not norm_subject:
            return []

        hits: list[WatchlistMatch] = []
        for list_name, entries in self.watchlist.items():
            for entry in entries:
                norm_entry = self._normalize_entity(entry)
                ratio = SequenceMatcher(None, norm_subject, norm_entry).ratio()
                if ratio >= self.fuzzy_review_threshold:
                    hits.append(
                        WatchlistMatch(
                            matched_entry=entry,
                            list_name=list_name,
                            similarity_score=round(ratio, 3),
                            subject_name=subject_name,
                        )
                    )
        return hits

    def validate_beneficial_owners(self, owners: list[BeneficialOwner]) -> list[str]:
        """Verify UBO ownership percentages stay valid and identify PEP disclosures."""
        findings: list[str] = []
        total_pct = Decimal("0.00")
        for owner in owners:
            if owner.ownership_percent <= Decimal("0") or owner.ownership_percent > Decimal("100"):
                raise ValidationError(
                    f"Invalid UBO ownership percentage for '{owner.full_name}'.",
                    details={"ownership_percent": str(owner.ownership_percent)},
                )
            total_pct += owner.ownership_percent
            if owner.is_pep:
                findings.append(f"PEP disclosure flagged for UBO '{owner.full_name}'.")
            if owner.country_code.upper() in self.HIGH_RISK_JURISDICTIONS:
                findings.append(
                    f"High-risk jurisdiction '{owner.country_code.upper()}' "
                    f"for UBO '{owner.full_name}'."
                )

        if total_pct > Decimal("100.00"):
            raise ValidationError(
                "Total beneficial ownership cannot exceed 100.00%.",
                details={"total_percent": str(total_pct)},
            )
        return findings

    def screen_merchant_onboarding(
        self,
        *,
        legal_name: str,
        country_code: str,
        beneficial_owners: list[BeneficialOwner] | None = None,
    ) -> ComplianceScreeningResult:
        """Screen merchant entity, country code, and UBOs for KYC compliance disposition."""
        owners = beneficial_owners or []
        findings = self.validate_beneficial_owners(owners)
        all_matches = self.match_name(legal_name)
        for owner in owners:
            all_matches.extend(self.match_name(owner.full_name))

        risk_points = 0
        if country_code.upper() in self.HIGH_RISK_JURISDICTIONS:
            risk_points += 75
            findings.append(f"Merchant country '{country_code.upper()}' is restricted.")

        for match in all_matches:
            if match.similarity_score >= self.fuzzy_block_threshold:
                risk_points += 90
                findings.append(
                    f"High-confidence watchlist match '{match.matched_entry}' "
                    f"({match.similarity_score}) on {match.list_name}."
                )
            else:
                risk_points += 45
                findings.append(
                    f"Potential watchlist match '{match.matched_entry}' "
                    f"({match.similarity_score}) on {match.list_name}."
                )

        for owner in owners:
            if owner.is_pep:
                risk_points += 35

        risk_points = min(100, risk_points)
        if risk_points >= 80:
            decision = ScreeningDecision.BLOCKED
        elif risk_points >= 35 or findings:
            decision = ScreeningDecision.MANUAL_REVIEW
        else:
            decision = ScreeningDecision.CLEAR

        return ComplianceScreeningResult(
            decision=decision,
            risk_points=risk_points,
            matches=all_matches,
            findings=findings,
        )
