"""Survey scoring scales and order-preserving equivalence mapping.

The household preference table stores affinity on the canonical legacy
1..100 scale.  When the community switches to a new survey scale (for example
a five-point Likert scale), re-registering the *same* relative preferences
must map back through the declared equivalence without changing a frozen
candidate batch's order, joint-send combination or handoff readback.

Equivalence is deliberately judged on relative ordering (no pair reversal),
not on exact round-tripped numbers: a coarser scale quantizes the old scores
and the narrative only guarantees that the household's relative liking did
not change.
"""
import hashlib
import math

from runtime.errors import BusinessError

LEGACY_100 = "LEGACY-100"
SURVEY_5 = "SURVEY-5"

# Canonical storage scale is the original one-hundred-point survey.
CANONICAL_SCALE = LEGACY_100
SCALE_RANGES = {
    LEGACY_100: (1, 100),
    SURVEY_5: (1, 5),
}

_ALIASES = {
    # legacy hundred-point scale
    "LEGACY-100": LEGACY_100, "LEGACY": LEGACY_100, "LEGACY100": LEGACY_100,
    "OLD": LEGACY_100, "OLD-SCALE": LEGACY_100, "OLD-SURVEY": LEGACY_100,
    "100": LEGACY_100, "1-100": LEGACY_100, "1..100": LEGACY_100,
    "SCALE-100": LEGACY_100, "HUNDRED": LEGACY_100, "HUNDRED-POINT": LEGACY_100,
    "PERCENT": LEGACY_100, "百分制": LEGACY_100, "旧分制": LEGACY_100,
    "旧调研分制": LEGACY_100, "原分制": LEGACY_100,
    # new five-point survey scale
    "SURVEY-5": SURVEY_5, "SURVEY5": SURVEY_5, "SURVEY": SURVEY_5,
    "NEW": SURVEY_5, "NEW-SCALE": SURVEY_5, "NEW-SURVEY": SURVEY_5,
    "5": SURVEY_5, "1-5": SURVEY_5, "1..5": SURVEY_5, "SCALE-5": SURVEY_5,
    "FIVE": SURVEY_5, "FIVE-POINT": SURVEY_5, "LIKERT-5": SURVEY_5,
    "LIKERT": SURVEY_5, "五星": SURVEY_5, "五分制": SURVEY_5,
    "新分制": SURVEY_5, "新调研分制": SURVEY_5, "调研分制": SURVEY_5,
}


def normalize_scale(value, *, default=LEGACY_100):
    """Resolve a client-supplied scale token to a registered scale id."""
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        raise BusinessError("Survey score scale must be a recognised scale", 400, code="invalid_input")
    if isinstance(value, int):
        if value in (100,):
            return LEGACY_100
        if value in (5,):
            return SURVEY_5
        raise BusinessError(f"Unknown survey score scale {value}", 400, code="unknown_scale")
    if not isinstance(value, str):
        raise BusinessError("Survey score scale must be a recognised scale", 400, code="invalid_input")
    key = value.strip().upper().replace(" ", "-").replace("_", "-")
    key = key.replace("–", "-").replace("—", "-")
    if key in SCALE_RANGES:
        return key
    alias = _ALIASES.get(key) or _ALIASES.get(value.strip())
    if alias is not None:
        return alias
    raise BusinessError(f"Unknown survey score scale {value!r}", 400, code="unknown_scale")


def range_of(scale):
    return SCALE_RANGES[normalize_scale(scale)]


def map_affinity(value, source_scale, target_scale=CANONICAL_SCALE):
    """Map an integer affinity through the affine endpoint-preserving equivalence."""
    source = normalize_scale(source_scale)
    target = normalize_scale(target_scale)
    if source == target:
        return int(value)
    lo, hi = SCALE_RANGES[source]
    tlo, thi = SCALE_RANGES[target]
    if not isinstance(value, int) or isinstance(value, bool) or not lo <= value <= hi:
        raise BusinessError(
            f"Interest affinity must be an integer in {lo}..{hi} for scale {source}",
            400, code="invalid_input",
        )
    mapped = tlo + (value - lo) * (thi - tlo) / (hi - lo)
    # Half-up rounding keeps the declared endpoints exact and is deterministic.
    return max(tlo, min(thi, int(math.floor(mapped + 0.5))))


def canonical_interests(choices, scale):
    """Validate a raw interest map and return canonical 1..100 affinities."""
    resolved = normalize_scale(scale)
    lo, hi = SCALE_RANGES[resolved]
    canonical = {}
    for activity, affinity in choices.items():
        if type(affinity) is not int or not lo <= affinity <= hi:
            raise BusinessError(
                f"Interest affinity for {activity} must be an integer in {lo}..{hi}",
                400, code="invalid_input",
            )
        canonical[activity] = map_affinity(affinity, resolved, CANONICAL_SCALE)
    return canonical


def ordinal_order(affinities):
    """Activity references ordered by strongest liking, activity name as tiebreak."""
    return tuple(sorted(affinities, key=lambda activity: (-affinities[activity], activity)))


def ordinal_fingerprint(affinities):
    """Stable fingerprint of the household's relative preference ordering."""
    order = ordinal_order(affinities)
    digest = hashlib.sha256("|".join(order).encode("utf-8")).hexdigest()[:16]
    return f"ord-{digest}"


def canonical_digest(affinities):
    """Digest of the full canonical vector (order + levels)."""
    items = sorted(affinities.items())
    payload = ",".join(f"{activity}={score}" for activity, score in items)
    return "can-" + hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def relative_preferences_preserved(old_affinities, new_affinities):
    """True when no pair of activities reverses its relative liking.

    Quantization across a coarser scale may create ties, which are allowed;
    only an actual reversal (a previously stronger activity becoming weaker)
    counts as a preference correction.
    """
    for left, left_score in old_affinities.items():
        if left not in new_affinities:
            return False
        for right, right_score in old_affinities.items():
            if left == right or right not in new_affinities:
                continue
            old_delta = left_score - right_score
            new_delta = new_affinities[left] - new_affinities[right]
            if old_delta != 0 and new_delta * old_delta < 0:
                return False
    # New activities are additions rather than reversals of existing pairs.
    return True


def describe(conn=None, body=None, role=None):
    """Read-only catalogue of registered scales and their equivalence ranges."""
    scales = []
    for scale, (low, high) in SCALE_RANGES.items():
        scales.append({
            "scale": scale,
            "label": "旧调研分制(1-100)" if scale == LEGACY_100 else "新调研分制(1-5)",
            "minimum": low,
            "maximum": high,
            "canonical": CANONICAL_SCALE,
            "equivalence": "affine endpoint-preserving mapping; relative order is pinned",
        })
    return {"canonical_scale": CANONICAL_SCALE, "scales": scales}
