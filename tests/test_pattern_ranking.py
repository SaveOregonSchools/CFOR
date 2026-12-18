"""Evidence and review details must follow the detector's final ranking."""

from unittest.mock import Mock

import pytest

from cfor.queries import (
    committee_activity_patterns as activity,
    coordination_patterns as coordination,
    investigation_patterns as investigation,
)


@pytest.fixture(autouse=True)
def temporary_reviews(tmp_path, monkeypatch):
    monkeypatch.setenv("CFOR_REVIEWS_DB_PATH", str(tmp_path / "reviews.db"))


def test_investigation_uses_shared_names_before_limiting_evidence(monkeypatch):
    base = dict(
        pattern_type="Return flow", first_date="2024-01-01", last_date="2024-01-01",
        a_id="1", a_name="A", b_id="2", b_name="B", c_id=None,
        edge_1=1, edge_2=2, edge_3=None, amount_1=500, amount_2=500, amount_3=None,
        amount_similarity=100, elapsed_days=0, corroborated_edges=0,
    )
    preferred = dict(base, b_id="3", b_name="C", edge_1=3, edge_2=4)
    people = Mock(side_effect=["", "Shared signer"])
    evidence = Mock(return_value={3: "31,32", 4: "32,41"})
    penalties = Mock(return_value="context")
    monkeypatch.setattr(investigation, "_shared_filing_people", people)
    monkeypatch.setattr(investigation, "_evidence_ids", evidence)
    monkeypatch.setattr(investigation, "_penalty_context", penalties)
    row, = investigation._format_rows(None, [base, preferred], {"max_rows": 1, "max_days": 2})
    assert row[6] == "C (3)"
    assert row[14] == "31, 32, 41"
    assert people.call_count == 2
    evidence.assert_called_once_with(None, [3, 4])
    penalties.assert_called_once_with(None, ["1", "3"], {})


def test_activity_fetches_shared_people_only_for_final_rows(monkeypatch):
    base = dict(
        pattern_type="Rapid outbound", first_date="2024-01-01", last_date="2024-01-01",
        transaction_ids="a,b", counterparty_ids="2,3", distinct_counterparties=2,
        total_amount=1000, transaction_count=2,
    )
    preferred = dict(base, transaction_ids="a,c", counterparty_ids="2,4", total_amount=20000)
    people = Mock(return_value="")
    monkeypatch.setattr(activity, "_committee_name", Mock(return_value="A"))
    monkeypatch.setattr(activity, "_shared_people", people)
    monkeypatch.setattr(activity, "_penalty_context", Mock(return_value=""))
    options = {"committee_id": "1", "window_days": 2, "max_rows": 1}
    row, = activity._format(None, [base, preferred], options)
    assert row[14] == "a,c"
    people.assert_called_once_with(None, ["1", "2", "4"], "2024-01-01", "2024-01-01")


def test_coordination_keeps_stable_ties_and_reuses_labels(monkeypatch):
    base = dict(
        pattern_type="Converging burst", first_date="2024-01-01", last_date="2024-01-01",
        committee_b_id="1", other_committee_ids="2,3", transaction_ids="a",
        participant_count=3, transaction_count=2, outbound_amount=1000,
    )
    labels = Mock(side_effect=lambda conn, value, name=None: value or "")
    penalties = Mock(return_value="")
    monkeypatch.setattr(coordination, "_committee_label", labels)
    monkeypatch.setattr(coordination, "_shared_people", Mock(side_effect=["", "Name", "Name"]))
    monkeypatch.setattr(coordination, "_penalty_context", penalties)
    options = {"focus_id": "1", "window_days": 2, "max_rows": 2}
    raw = [base, dict(base, transaction_ids="b"), dict(base, transaction_ids="c")]
    rows = coordination._format(None, raw, options)
    assert [row[15] for row in rows] == ["b", "c"]
    assert penalties.call_count == 2
    assert sum(call.args[1] == "2" for call in labels.call_args_list) == 1
