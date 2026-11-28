"""Text-based object/event detector.

Turns a natural-language frame description (produced by a VLM, or simulated)
into structured `Detection` objects: object type, colour, make/model, action,
clothing, suspicious cues and a confidence score.

This component was generated with AI assistance (vocabulary tables and regex
patterns) and then hand-tuned against the test-suite in tests/test_detector.py.
"""
from __future__ import annotations

import re
from typing import Optional

from ..models import Detection

COLORS = [
    "black", "white", "silver", "grey", "gray", "red", "blue", "green", "yellow",
    "orange", "brown", "beige", "dark", "navy", "maroon", "gold", "purple",
]

# canonical subtype -> surface forms (regex fragments, plural tolerant)
VEHICLE_CLASSES: dict[str, list[str]] = {
    "truck": [r"pickup trucks?", r"pick-up trucks?", r"pickups?", r"trucks?", r"lorr(?:y|ies)"],
    "suv": [r"suvs?", r"jeeps?"],
    "van": [r"vans?", r"minivans?"],
    "motorcycle": [r"motorcycles?", r"motorbikes?", r"scooters?"],
    "car": [r"cars?", r"sedans?", r"hatchbacks?", r"coupes?"],
    "vehicle": [r"vehicles?"],
}
PERSON_WORDS = [
    r"people", r"persons?", r"men", r"women", r"man", r"woman", r"individuals?",
    r"figures?", r"intruders?", r"workers?", r"couriers?", r"pedestrians?",
    r"guys?", r"child(?:ren)?", r"kids?", r"strangers?",
]
ANIMALS = {
    "dog": r"dogs?", "cat": r"cats?", "deer": r"deer", "fox": r"fox(?:es)?",
    "raccoon": r"raccoons?", "bird": r"birds?",
}
PACKAGE_WORDS = [r"packages?", r"parcels?", r"boxes", r"box"]
HAZARDS = {"fire": r"fire|flames?", "smoke": r"smoke", "flood": r"flood(?:ing)?|water leak"}

MAKES = [
    "ford", "toyota", "honda", "tesla", "chevrolet", "chevy", "bmw", "mercedes",
    "nissan", "hyundai", "jeep", "ram", "audi", "kia", "volkswagen", "vw", "subaru",
    "mahindra", "tata", "maruti", "suzuki",
]
MODEL_SUBTYPE = {
    "f150": "truck", "f250": "truck", "silverado": "truck", "tacoma": "truck", "tundra": "truck",
    "ram": "truck", "camry": "car", "corolla": "car", "civic": "car", "accord": "car",
    "model 3": "car", "model s": "car", "model y": "suv", "model x": "suv", "cr-v": "suv",
    "rav4": "suv", "wrangler": "suv", "scorpio": "suv",
}
MAKE_CANON = {"chevy": "Chevrolet", "vw": "Volkswagen", "bmw": "BMW"}

# canonical action -> surface forms
ACTIONS: list[tuple[str, str]] = [
    ("loitering", r"loiter\w*|linger\w*|hanging around|lurking"),
    ("climbing", r"climb\w*|scal(?:e|es|ing) the"),
    ("tampering", r"tamper\w*|forcing|prying|trying (?:the )?(?:door|handle|lock)s?|breaking"),
    ("entering", r"enter\w*|arriv\w*|pull(?:s|ing)? in|driv(?:es|ing) in"),
    ("exiting", r"exit\w*|leav\w*|depart\w*|driv(?:es|ing) (?:away|off|out)|walking away"),
    ("delivering", r"deliver\w*|drop(?:s|ping)? (?:off|a)\b"),
    ("parked", r"park\w*|idling|stationary"),
    ("running", r"run\w*|sprint\w*"),
    ("walking", r"walk\w*|strolling"),
    ("observing", r"looking (?:around|through|into)|peering|watching|filming"),
    ("standing", r"stand\w*|waiting|still"),
    ("carrying", r"carry\w*|unload\w*"),
]

SUSPICIOUS_CUES: dict[str, str] = {
    "climbing": r"climb\w*|scal(?:e|es|ing) the",
    "tampering": r"tamper\w*|forcing|prying|breaking|trying (?:the )?(?:door|handle|lock)s?",
    "weapon": r"weapon|gun|knife|crowbar|bat\b",
    "masked": r"mask(?:ed)?|balaclava",
    "no plates": r"no (?:license |number )?plates?|plates? covered",
    "fire": r"fire\b|flames?|smoke",
}

HEDGES = r"\b(possibly|maybe|unclear|blurry|blurred|partially visible|might be|appears to be|low light)\b"
NUMBER_WORDS = {"two": 2, "three": 3, "four": 4, "five": 5, "several": 3, "multiple": 2, "group of": 3}
CLOTHING = (
    r"\b(?:in|wearing)\s+(?:an?\s+)?((?:[a-z-]+\s+){0,2}"
    r"(?:hoodie|jacket|coat|shirt|t-shirt|vest|uniform|cap|hat|dress|jeans|sweater|raincoat))\b"
)

_CLAUSE_SPLIT = re.compile(r"[;.]|,\s+|\s+while\s+|\s+and\s+(?=(?:an?|the|two|three|one)\b)", re.I)


def _alt(patterns: list[str]) -> str:
    return r"\b(?:" + "|".join(patterns) + r")\b"


_VEHICLE_RES = {k: re.compile(_alt(v), re.I) for k, v in VEHICLE_CLASSES.items()}
_PERSON_RE = re.compile(_alt(PERSON_WORDS), re.I)
_ANIMAL_RES = {k: re.compile(rf"\b(?:{v})\b", re.I) for k, v in ANIMALS.items()}
_PACKAGE_RE = re.compile(_alt(PACKAGE_WORDS), re.I)
_HAZARD_RES = {k: re.compile(rf"\b(?:{v})\b", re.I) for k, v in HAZARDS.items()}
_MAKE_RE = re.compile(
    r"\b(" + "|".join(MAKES) + r")\b(?:\s+((?:model\s+[a-z0-9])|[a-z]{0,3}-?\d{2,4}|[a-z][a-z0-9-]+))?", re.I
)
_ACTION_RES = [(name, re.compile(rf"\b(?:{pat})", re.I)) for name, pat in ACTIONS]
_SUSPICIOUS_RES = {k: re.compile(rf"\b(?:{v})", re.I) for k, v in SUSPICIOUS_CUES.items()}
_CLOTHING_RE = re.compile(CLOTHING, re.I)
_NUMBER_RE = re.compile(r"\b(" + "|".join(NUMBER_WORDS) + r")\b", re.I)
_NEGATED = re.compile(r"\bno (?:activity|one|people|persons?|vehicles?|movement)\b|\bempty\b|\bquiet\b", re.I)
# words after a make that are not model names
_NOT_MODELS = {"pickup", "truck", "car", "suv", "van", "sedan", "parked", "entering", "exiting", "at", "in",
               "near", "is", "was", "with", "leaving", "driving", "still", "the", "a"}


def _normalize_model(raw: str) -> str:
    m = raw.strip().lower()
    m = re.sub(r"^f-?(\d{3})$", r"f\1", m)  # F-150 -> f150
    if m.startswith("model "):
        return "Model " + m.split()[1].upper()
    return m.upper() if re.match(r"^[a-z]{1,3}\d", m) else m.capitalize()


def _color_before(text: str, pos: int, window: int = 3) -> Optional[str]:
    """Colour word within `window` tokens before character position `pos`."""
    tokens = re.findall(r"[a-z-]+", text[:pos].lower())[-window:]
    for tok in reversed(tokens):
        if tok in COLORS:
            return "grey" if tok == "gray" else tok
    return None


def _action(clause: str) -> Optional[str]:
    hits = [(m.start(), name) for name, rx in _ACTION_RES if (m := rx.search(clause))]
    if not hits:
        return None
    # priority order of ACTIONS wins over position (loitering beats standing etc.)
    order = [n for n, _ in ACTIONS]
    return min(hits, key=lambda h: order.index(h[1]))[1]


def _detect_clause(clause: str, confidence: float) -> list[Detection]:
    dets: list[Detection] = []
    action = _action(clause)
    suspicious = [k for k, rx in _SUSPICIOUS_RES.items() if rx.search(clause)]

    # --- vehicles (all mentions in a clause merge into one vehicle) ---
    make = model = subtype = None
    color = None
    anchor = None
    if (mm := _MAKE_RE.search(clause)):
        make = MAKE_CANON.get(mm.group(1).lower(), mm.group(1).capitalize())
        raw_model = mm.group(2)
        if raw_model and raw_model.lower() not in _NOT_MODELS:
            model = _normalize_model(raw_model)
            subtype = MODEL_SUBTYPE.get(model.lower())
        anchor = mm.start()
    generic_only = False
    for sub, rx in _VEHICLE_RES.items():  # dict order = match priority
        if (vm := rx.search(clause)):
            anchor = vm.start() if anchor is None else min(anchor, vm.start())
            if sub == "vehicle":
                generic_only = subtype is None and make is None
            elif subtype is None:
                subtype = sub
            break
    if anchor is not None:
        if subtype is None and not generic_only:
            subtype = "suv" if make == "Jeep" else "car"
        color = _color_before(clause, anchor)
        vehicle_suspicious = [s for s in suspicious if s in ("no plates", "tampering", "weapon", "fire")]
        dets.append(Detection("vehicle", subtype=subtype, color=color,
                              make=make, model=model, action=action, suspicious=vehicle_suspicious,
                              confidence=confidence))

    # --- people ---
    if (pm := _PERSON_RE.search(clause)):
        cm = _CLOTHING_RE.search(clause)
        clothing = cm.group(1).lower().strip() if cm else None
        count = 1
        if (nm := _NUMBER_RE.search(clause[: pm.end()])):
            count = NUMBER_WORDS[nm.group(1).lower()]
        elif pm.group(0).lower() in ("people", "men", "women", "children", "kids"):
            count = 2
        dets.append(Detection("person", subtype="person", clothing=clothing, count=count, action=action,
                              suspicious=suspicious, confidence=confidence))

    # --- animals / packages / hazards ---
    for name, rx in _ANIMAL_RES.items():
        if rx.search(clause):
            dets.append(Detection("animal", subtype=name, action=action, confidence=confidence))
            break
    if (pk := _PACKAGE_RE.search(clause)):
        dets.append(Detection("package", subtype="package", color=_color_before(clause, pk.start(), 2),
                              action=action, confidence=confidence))
    for name, rx in _HAZARD_RES.items():
        if rx.search(clause):
            dets.append(Detection("hazard", subtype=name, suspicious=["fire"] if name in ("fire", "smoke") else [],
                                  confidence=confidence))
            break
    return dets


def finalize(det: Detection) -> Detection:
    """Fill in a stable `entity_key` (for re-identification) and a human label."""
    if det.object_type == "vehicle":
        if det.make:
            det.entity_key = f"vehicle:{det.color or '?'}:{det.make}:{det.model or det.subtype}".lower()
            name = " ".join(x for x in (det.make, det.model) if x)
            if not det.model and det.subtype:
                name += f" {det.subtype if det.subtype != 'suv' else 'SUV'}"
        else:
            det.entity_key = f"vehicle:{det.color or '?'}:{det.subtype or 'vehicle'}".lower()
            name = {"suv": "SUV", "truck": "pickup truck"}.get(det.subtype or "", det.subtype or "vehicle")
        det.label = f"{det.color.capitalize()} {name}" if det.color else name[0].upper() + name[1:]
    elif det.object_type == "person":
        noun = "Person" if det.count == 1 else f"Group of {det.count} people"
        det.entity_key = f"person:{det.clothing or 'unknown'}"
        det.label = f"{noun} in {det.clothing}" if det.clothing else noun
    else:
        det.entity_key = f"{det.object_type}:{det.subtype}"
        base = det.subtype or det.object_type
        det.label = (f"{det.color.capitalize()} {base}" if det.color else base.capitalize())
    return det


def detect(description: str) -> list[Detection]:
    """Extract all detections from a frame description."""
    if not description or not description.strip():
        return []
    confidence = 0.5 if re.search(HEDGES, description, re.I) else 0.9
    out: list[Detection] = []
    for clause in _CLAUSE_SPLIT.split(description):
        clause = clause.strip()
        if not clause or (_NEGATED.search(clause) and not _MAKE_RE.search(clause)):
            continue
        out.extend(_detect_clause(clause, confidence))
    return [finalize(d) for d in out]


def parse_query_terms(text: str) -> dict:
    """Interpret a short object query ("trucks", "blue ford", "people") as index filters."""
    dets = detect(text)
    if not dets:
        return {}
    d = dets[0]
    filters: dict = {"object_type": d.object_type}
    explicit_vehicle_class = any(rx.search(text) for k, rx in _VEHICLE_RES.items() if k != "vehicle")
    if d.object_type == "vehicle":
        if d.subtype and (explicit_vehicle_class or d.model):
            filters["subtype"] = d.subtype
        for k in ("color", "make", "model"):
            if getattr(d, k):
                filters[k] = getattr(d, k)
    elif d.object_type in ("animal", "hazard", "package"):
        filters["subtype"] = d.subtype
    elif d.clothing:
        filters["clothing"] = d.clothing
    return filters
