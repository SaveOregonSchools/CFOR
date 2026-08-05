import importlib
import sqlite3


def test_home_loads_query_modules(monkeypatch, tmp_path) -> None:
    db_path = tmp_path / "oregon_cf.db"
    with sqlite3.connect(db_path) as conn:
        conn.execute("CREATE TABLE transactions (tran_date_iso TEXT)")
        conn.execute("INSERT INTO transactions VALUES ('2026-01-28')")

    monkeypatch.setenv("OR_CF_DB_PATH", str(db_path))

    import cfor.common
    import cfor.web

    importlib.reload(cfor.common)
    web = importlib.reload(cfor.web)
    response = web.app.test_client().get("/")

    assert response.status_code == 200
    assert b"Oregon Campaign Finance" in response.data
    assert b"Transaction Search" in response.data
    assert web.DEFAULT_PORT == 5180
