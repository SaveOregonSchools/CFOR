import csv
import json
from pathlib import Path
import sqlite3
import sys
from unittest.mock import patch

import pytest

from cfor import common

# Standalone repository scripts are not part of the installed cfor package.
with patch.object(sys, "path", [str(Path(__file__).resolve().parents[1]), *sys.path]):
    from scripts import review_leads as review


@pytest.fixture
def packet(tmp_path, monkeypatch):
    db = tmp_path / "public.db"
    monkeypatch.setattr(common, "DB_PATH", db)
    private = tmp_path / "private.db"
    monkeypatch.setenv("CFOR_REVIEWS_DB_PATH", str(private))
    with sqlite3.connect(db) as conn:
        conn.executescript("""
            CREATE TABLE committee_money_edges (
                edge_id INTEGER PRIMARY KEY, transaction_id TEXT, transaction_date TEXT,
                source_committee_id TEXT, target_committee_id TEXT, amount REAL, subtype TEXT,
                reporter_role TEXT, source_committee_name TEXT, target_committee_name TEXT
            );
            CREATE TABLE committee_filing_people (
                committee_id TEXT, person_name TEXT, person_name_norm TEXT, relationship_type TEXT,
                first_transaction_date TEXT, last_transaction_date TEXT
            );
        """)
        for i in range(1, 16):
            source, target = (1, 2) if i <= 2 else (2, 3) if i == 3 else (5, 6)
            kind = "Cash Contribution" if i == 2 else "Cash Expenditure"
            role = "target" if i == 2 else "source"
            conn.execute("""
                INSERT INTO committee_money_edges
                VALUES (?, ?, ?, ?, ?, 1000, ?, ?, 'Private Name A', 'Private Name B')
            """, (i, str(100000+i), f"2024-01-{i:02}", source, target, kind, role))
    baseline = tmp_path / "baseline.py"
    baseline.write_text("""
def _common_parameters(form): return dict(form, max_rows=500, max_days=180)
def _return_flow_rows(conn, opts): return []
def _cycle_rows(conn, opts): return []
def _two_step_rows(conn, opts):
    return [dict(a_id='1', b_id='2', c_id='3', edge_1=2, edge_2=3, edge_3=None,
                 a_name='Private Name A', b_name='Private Name B',
                 first_date='2024-01-02', last_date='2024-01-03')]
def _shared_filing_people(*args): return ''
def _score(*args): return 75
def _committee_label(*args): return 'Private Name A'
""", encoding="utf8")
    yield tmp_path / "output", baseline
    assert not private.exists()


def _read(folder):
    with (folder / "blind.csv").open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def _write(folder, rows):
    with (folder / "blind.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=review.FIELDS)
        writer.writeheader()
        writer.writerows(rows)


def test_public_sample_blinds_source_and_reuses_same_evidence(packet):
    folder, baseline = packet
    info = review.prepare(folder, baseline, ["1"], [2024])
    assert info["panels"] == info["review_items"] == 1
    item, = _read(folder)
    assert "#100001" in item["public_reports"] and "#100002" in item["public_reports"]
    assert "#100003" in item["public_reports"]
    assert "Private Name" not in str(item)
    assert "before" not in str(item) and "after" not in str(item)
    report = review.score(folder)
    assert report["before"]["top"]["unreviewed"] == report["after"]["top"]["unreviewed"] == 1
    assert report["after"]["per_top_20_list"] is None
    assert "No human labels" in report["status"]
    with pytest.raises(FileExistsError):
        review.prepare(folder, baseline, ["1"], [2024])
    assert _read(folder) == [item]


def test_duplicate_control_and_lost_useful_scores(packet, monkeypatch):
    folder, baseline = packet

    def path(a, b):
        return dict(edge_1=a, edge_2=b, edge_3=None)

    def rank(*args, baseline):
        common = path(1, 3)
        lost = path(4, 5)
        retained = path(6, 7)
        if baseline:
            return [common, path(2, 3), lost, retained] + [common] * 16 + [path(8, 9)]
        sequence = dict(instances=[retained, path(8, 9)])
        return [common, sequence, path(10, 11), path(12, 13), path(14, 15)] + [common] * 15 + [lost]

    monkeypatch.setattr(review, "_rank", rank)
    review.prepare(folder, baseline, ["1", "2"], [2024], controls=1)
    key = json.loads((folder / "key.json").read_text(encoding="utf8"))
    assert len(key["panels"]) == 2
    votes = {}
    missed = []
    for panel in key["panels"].values():
        before, after = panel["before"], panel["after"]
        assert len(before) == len(after) == 21
        assert before[0]["review_id"] == before[1]["review_id"] == after[0]["review_id"]
        missed.append(before[2]["review_id"])
        votes[before[2]["review_id"]] = "Interesting"
        votes[before[3]["review_id"]] = "Follow up"
        votes[after[2]["review_id"]] = "Explained"
        votes[after[3]["review_id"]] = "False positive"
        votes[after[4]["review_id"]] = "Duplicate"
    _write(folder, [dict(item, label=votes.get(item["review_id"], "")) for item in reversed(_read(folder))])
    report = review.score(folder)
    assert report["before"]["top"]["duplicate"] == 34
    assert report["before"]["per_top_20_list"]["useful"] == 2
    assert report["after"]["per_top_20_list"] == {
        "shown": 20, "useful": 0, "duplicate": 16, "unreviewed": 2, "explained": 1, "false_positive": 1,
    }
    assert report["after"]["below_cutoff"]["useful"] == 2
    assert report["after"]["useful_below_cutoff_ids"] == sorted(missed)
    assert report["previously_useful_missing_from_top_20"] == sorted(missed)
    assert "Partial" in report["status"]


@pytest.mark.parametrize("change", ["label", "missing", "duplicate", "public_reports"])
def test_score_rejects_unknown_or_damaged_items(packet, change):
    folder, baseline = packet
    review.prepare(folder, baseline, ["1"], [2024])
    rows = _read(folder)
    if change == "missing":
        rows = []
    elif change == "duplicate":
        rows += rows
    else:
        rows[0][change] = "unrecognized"
    _write(folder, rows)
    with pytest.raises(ValueError):
        review.score(folder)
