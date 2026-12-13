"""Strict validation of the acceptance table and its local evidence references."""

import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from .items import AcceptanceItem

STATUSES = ("observed", "partially verified", "blocked", "unverified")
RESULTS = ("meets", "does not meet", "n/a")


@dataclass(frozen=True)
class ReportRow:
    item_id: str
    platform: str
    status: str
    result: str
    evidence: str
    notes: str


def _cells(line: str) -> list[str]:
    return [c.strip().replace(r"\|", "|") for c in re.split(r"(?<!\\)\|", line.strip().strip("|"))]


def parse_report(markdown: str) -> list[ReportRow]:
    lines = markdown.splitlines()
    start = next((i for i, line in enumerate(lines) if line.strip() == "## Acceptance items"), None)
    if start is None:
        raise ValueError("Missing ## Acceptance items table")
    rows: list[ReportRow] = []
    header = False
    separator = False
    for line in lines[start + 1 :]:
        if line.startswith("## "):
            break
        if not line.strip():
            continue
        if not line.lstrip().startswith("|"):
            raise ValueError("Unexpected text in Acceptance items table")
        cells = _cells(line)
        if not header:
            if [c.lower() for c in cells] != [
                "item",
                "platform",
                "status",
                "result",
                "evidence",
                "notes",
            ]:
                raise ValueError(
                    "Acceptance table columns must be Item, Platform, Status, Result, Evidence, Notes"
                )
            header = True
        elif not separator:
            if len(cells) != 6 or not all(re.fullmatch(r":?-{3,}:?", c) for c in cells):
                raise ValueError("Invalid acceptance table separator")
            separator = True
        else:
            if len(cells) != 6:
                raise ValueError("Acceptance table row must have six cells")
            rows.append(ReportRow(*cells))
    if not header or not separator:
        raise ValueError("Missing Acceptance items table header")
    return rows


def _evidence_paths(value: str) -> list[str]:
    value = value.strip()
    if not value or value == "-":
        return []
    links = re.findall(r"\[[^\]]*\]\(([^)]+)\)", value)
    return links or [part.strip().strip("`") for part in value.split(";") if part.strip()]


def check_report(
    rows: Sequence[ReportRow], items: Sequence[AcceptanceItem], *, evidence_root: Path | None = None
) -> list[str]:
    expected = {(item.id, platform) for item in items for platform in item.platforms}
    counts = Counter((r.item_id, r.platform) for r in rows)
    problems: list[str] = []
    for key in sorted(expected - set(counts.keys())):
        problems.append(f"{key[0]}/{key[1]}: missing row")
    for observed_key, count in counts.items():
        label = f"{observed_key[0]}/{observed_key[1]}"
        if observed_key not in expected:
            problems.append(f"{label}: unknown item/platform")
        if count != 1:
            problems.append(f"{label}: duplicate row")
    for row in rows:
        label = f"{row.item_id}/{row.platform}"
        if row.status not in STATUSES:
            problems.append(f"{label}: invalid status {row.status!r}")
        if row.result not in RESULTS:
            problems.append(f"{label}: invalid result {row.result!r}")
        paths = _evidence_paths(row.evidence)
        if row.status in {"observed", "partially verified"} and not paths:
            problems.append(f"{label}: evidence is required")
        if row.status == "observed" and row.result == "n/a":
            problems.append(f"{label}: observed requires an assessed result")
        if row.status in {"blocked", "unverified"}:
            if row.result != "n/a":
                problems.append(f"{label}: {row.status} result must be n/a")
            if not row.notes.strip() or row.notes.strip() == "-":
                problems.append(f"{label}: {row.status} requires a reason in notes")
        if row.status == "partially verified" and not row.notes.strip():
            problems.append(f"{label}: partial verification requires limitations in notes")
        if evidence_root is not None:
            root = evidence_root.resolve()
            for value in paths:
                path = Path(value)
                path = path if path.is_absolute() else root / path
                resolved = path.resolve()
                if not resolved.is_relative_to(root) or not resolved.exists():
                    problems.append(f"{label}: evidence missing or outside evidence root: {value}")
    for row in rows:
        if row.item_id == "ACC-30" and row.status == "observed" and row.result == "meets":

            def meets(item_id: str, platform: str = row.platform) -> bool:
                return any(
                    candidate.item_id == item_id
                    and candidate.platform in {platform, "any"}
                    and candidate.status == "observed"
                    and candidate.result == "meets"
                    for candidate in rows
                )

            fixed = ("ACC-07", "ACC-08", "ACC-13", "PKG-03")
            missing = [item_id for item_id in fixed if not meets(item_id)]
            if not (meets("ACC-01") or (meets("ACC-02") and meets("ACC-03"))):
                missing.append("ACC-01 or ACC-02+ACC-03")
            if missing:
                problems.append(
                    f"ACC-30/{row.platform}: composite result has unmet or unverified prerequisites: "
                    + ", ".join(missing)
                )
    return problems


def render_report_skeleton(items: Sequence[AcceptanceItem]) -> str:
    lines = [
        "# FrameFlow Phase 1 acceptance report",
        "",
        "Use observed / partially verified / blocked / unverified. Result records meets / does not meet / n/a. Automated tests do not establish manual acceptance.",
        "",
        "## Acceptance items",
        "",
        "| Item | Platform | Status | Result | Evidence | Notes |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    lines.extend(
        f"| {item.id} | {platform} | unverified | n/a | | not run |"
        for item in items
        for platform in item.platforms
    )
    return "\n".join(lines) + "\n"
