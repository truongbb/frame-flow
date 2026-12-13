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
    assert all(item.canonical_ref and item.platforms and set(item.performer) == set(item.platforms) for item in ACCEPTANCE_ITEMS)
    assert all(item.performer["windows"] == "user" for item in ACCEPTANCE_ITEMS if "windows" in item.platforms)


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
