"""scripts/start-sim-tree.sh (quality review 2026-12-10): a second start while one runs left the running one
without data, because the script emptied data/sim-tree before it found the port taken. It now stops first."""
from __future__ import annotations

import os
import shutil
import socket
import subprocess
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "start-sim-tree.sh"


def _tree(tmp: Path) -> Path:
    (tmp / "scripts").mkdir()
    shutil.copy(SCRIPT, tmp / "scripts" / "start-sim-tree.sh")
    start = tmp / "scripts" / "start-sim.sh"
    start.write_text("#!/usr/bin/env bash\necho started\n", encoding="utf-8")
    start.chmod(0o755)
    data = tmp / "data" / "sim-tree"
    data.mkdir(parents=True)
    (data / ".tree").write_text("/some/other/tree\n", encoding="utf-8")  # a new tree would empty the folder
    (data / "printfarm.db").write_text("the running server's data", encoding="utf-8")
    return data


def _run(tmp: Path, port: int) -> subprocess.CompletedProcess:
    env = {**os.environ, "PRINTFARM_SIM_TREE_PORT": str(port)}
    return subprocess.run(["bash", str(tmp / "scripts" / "start-sim-tree.sh")], env=env, capture_output=True,
                          text=True, timeout=30)


def test_a_taken_port_stops_the_start_before_the_data_is_touched(tmp_path):
    data = _tree(tmp_path)
    with socket.socket() as srv:
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        r = _run(tmp_path, srv.getsockname()[1])
    assert r.returncode == 1
    assert "already in use" in r.stderr
    assert (data / "printfarm.db").read_text(encoding="utf-8") == "the running server's data"
    assert "started" not in r.stdout


def test_a_free_port_starts_as_before(tmp_path):
    data = _tree(tmp_path)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    r = _run(tmp_path, port)
    assert r.returncode == 0, r.stderr
    assert "started" in r.stdout
    assert not (data / "printfarm.db").exists()  # another tree: fresh data, as before
