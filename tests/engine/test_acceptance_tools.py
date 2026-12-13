from dataclasses import replace
from pathlib import Path

import pytest
from frameflow.acceptance.items import ACCEPTANCE_ITEMS
from frameflow.acceptance.report import (
    ReportRow,
    check_report,
    parse_report,
    render_report_skeleton,
)


def test_acceptance_items_are_canonical_and_windows_are_user_performed():
    ids = [item.id for item in ACCEPTANCE_ITEMS]
    assert ids == [f"PKG-{i:02d}" for i in range(1, 14)] + [f"ACC-{i:02d}" for i in range(1, 31)]
    assert all(
        item.canonical_ref and item.platforms and set(item.performer) == set(item.platforms)
        for item in ACCEPTANCE_ITEMS
    )
    assert all(
        item.performer["windows"] == "user"
        for item in ACCEPTANCE_ITEMS
        if "windows" in item.platforms
    )


def test_skeleton_has_one_row_per_item_platform_and_is_clean():
    rows = parse_report(render_report_skeleton(ACCEPTANCE_ITEMS))
    assert len(rows) == sum(len(item.platforms) for item in ACCEPTANCE_ITEMS)
    assert check_report(rows, ACCEPTANCE_ITEMS) == []


def test_report_checker_rejects_missing_duplicate_bad_status_and_evidence(tmp_path: Path):
    item = [next(i for i in ACCEPTANCE_ITEMS if i.id == "ACC-01")]
    row = ReportRow("ACC-01", "mac", "observed", "meets", "", "")
    problems = check_report([row, row], item)
    assert any("duplicate" in problem for problem in problems)
    assert any("evidence" in problem for problem in problems)
    assert check_report([ReportRow("ACC-01", "mac", "passed", "meets", "work/x", "")], item)


def test_report_checker_requires_block_reason_and_existing_evidence(tmp_path: Path):
    item = [next(i for i in ACCEPTANCE_ITEMS if i.id == "ACC-01")]
    row = ReportRow("ACC-01", "mac", "blocked", "meets", "x.txt", "")
    problems = check_report([row], item, evidence_root=tmp_path)
    assert any("result must be n/a" in problem for problem in problems)
    assert any("requires a reason" in problem for problem in problems)
    assert any("evidence missing" in problem for problem in problems)


def test_report_parser_rejects_missing_table():
    with pytest.raises(ValueError, match="Acceptance items"):
        parse_report("# report\n")


def test_composite_accepts_local_mp4_or_both_source_platforms_and_ignores_unrelated():
    ids = ("ACC-30", "ACC-01", "ACC-02", "ACC-03", "ACC-07", "ACC-08", "ACC-13", "PKG-03")
    items = [next(item for item in ACCEPTANCE_ITEMS if item.id == item_id) for item_id in ids]
    rows = [
        ReportRow(item.id, platform, "unverified", "n/a", "", "not run")
        for item in items
        for platform in item.platforms
    ]

    def mark(item_id: str, status: str = "observed", result: str = "meets") -> None:
        for index, row in enumerate(rows):
            if row.item_id == item_id and row.platform == "mac":
                rows[index] = replace(
                    row, status=status, result=result, evidence="evidence.txt", notes="checked"
                )

    for item_id in ("ACC-30", "ACC-01", "ACC-07", "ACC-08", "ACC-13", "PKG-03"):
        mark(item_id)
    assert check_report(rows, items) == []

    mark("ACC-01", "unverified", "n/a")
    mark("ACC-02")
    mark("ACC-03")
    assert check_report(rows, items) == []

    mark("ACC-03", "unverified", "n/a")
    assert any("ACC-01 or ACC-02+ACC-03" in problem for problem in check_report(rows, items))


def test_composite_rejects_missing_prerequisite_even_if_registry_subset_omits_it():
    composite = next(item for item in ACCEPTANCE_ITEMS if item.id == "ACC-30")
    rows = [
        ReportRow("ACC-30", platform, "observed", "meets", "proof.txt", "")
        for platform in composite.platforms
    ]
    problems = check_report(rows, [composite])
    assert all(
        any(f"ACC-30/{platform}: composite" in p and "PKG-03" in p for p in problems)
        for platform in composite.platforms
    )
