import subprocess
import sys


def test_warehouse_demo(tmp_path, monkeypatch):
    db = tmp_path / "existing.sqlite3"
    db.write_bytes(b"leave existing data alone")
    monkeypatch.setenv("CLOUDOPS_DB", str(db))
    monkeypatch.setenv("WAREHOUSE_SIMULATE_DATA_LOSS", "1")
    result = subprocess.run(
        [sys.executable, "-m", "scripts.demo"],
        check=True,
        text=True,
        capture_output=True,
        timeout=60,
    )
    output = result.stdout
    assert output.count("200    201    404") == 3
    assert output.count("200    201    200") == 2
    assert output.count("warning") == 2
    assert output.index("incident_opened") < output.index("recovered")
    assert "Incident #1" in output and "0 active" in output
    assert db.read_bytes() == b"leave existing data alone"
