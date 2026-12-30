"""Rule-based starter tags. These are deliberately simple and marked
`suggested_by: rules` so a model can replace or extend them later in the pipeline."""
from __future__ import annotations

import re

# tag -> keywords (lower-case, matched on word boundaries)
VOCAB: dict[str, list[str]] = {
    "regulation": ["zoning", "building code", "code", "far", "setback", "egress", "variance", "waiver", "regulation", "compliance", "permit"],
    "weather": ["weather", "wind", "gust", "rain", "storm", "forecast", "visibility", "precipitation", "temperature"],
    "schedule": ["schedule", "deadline", "due", "postpone", "reschedule", "cancel", "milestone", "timeline"],
    "rfi": ["rfi", "request for information"],
    "decision": ["decide", "decision", "approve", "approved", "approval", "sign off", "sign-off", "confirm"],
    "design": ["concept", "scheme", "option", "massing", "layout", "plan", "section", "elevation", "detail", "design review"],
    "structure": ["structure", "structural", "column", "beam", "slab", "core", "foundation", "load", "span"],
    "mep": ["mep", "mechanical", "electrical", "plumbing", "hvac", "duct", "riser", "lighting"],
    "envelope": ["facade", "curtain wall", "cladding", "glazing", "window", "insulation", "envelope"],
    "survey": ["survey", "photogrammetry", "lidar", "point cloud", "scan", "existing conditions"],
    "inspection": ["inspection", "inspect", "defect", "crack", "damage", "facade", "roof", "corrosion"],
    "phase": ["schematic design", "design development", "construction documents", "tender", "construction administration"],
    "site": ["site", "location", "address", "boundary", "parcel", "coordinates", "gps"],
    "geometry": ["model", "rhino", "revit", "ifc", "geometry", "mesh", "brep", "layer"],
    "cost": ["budget", "cost", "fee", "invoice", "quote", "price"],
    "safety": ["safety", "risk", "hazard", "fire", "life safety", "emergency"],
}

_PATTERNS = {tag: re.compile(r"\b(" + "|".join(re.escape(k) for k in kws) + r")\b", re.I) for tag, kws in VOCAB.items()}
_DECISION_HINTS = re.compile(r"(\?\s*$|please confirm|can you confirm|need(s)? (a )?decision|approve|sign[- ]off|let me know)", re.I | re.M)


def keyword_tags(text: str) -> set[str]:
    return {tag for tag, pat in _PATTERNS.items() if pat.search(text)}


def needs_decision(text: str) -> bool:
    return bool(_DECISION_HINTS.search(text))
