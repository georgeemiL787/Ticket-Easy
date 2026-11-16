"""Startup recovery with concurrent processes (REAL separate OS processes sharing one SQLite database)."""
import json
import os
import sqlite3
import subprocess
import sys
from conftest import ROOT
from tools_service import storage
from tools_service.persistence import recovery
from tools_service.storage import Store, now

CHILD = r"""
import sqlite3, sys
from tools_service.storage import OWNER, Store, now
store = Store(sys.argv[1])
db = sqlite3.connect(sys.argv[1])
db.execute("INSERT INTO runs(id,business_id,kind,input_hash,status,created_at,owner) VALUES('child-run','b','generation','h','running',?,?)", (now(), OWNER))
db.execute("INSERT INTO executions(id,artifact_id,mode,identity,status,created_at,owner) VALUES('child-exec','a','sandbox','alice','running',?,?)", (now(), OWNER))
db.commit()
print("ready", flush=True)
sys.stdin.readline()
"""


def rows(db):
    c = sqlite3.connect(db)
    c.row_factory = sqlite3.Row
    return {r["id"]: dict(r) for r in c.execute("SELECT id,status,report FROM executions UNION ALL SELECT id,status,NULL FROM runs")}


def test_starting_a_process_leaves_another_live_process_running(tmp_path):
    db = str(tmp_path / "shared.sqlite3")
    Store(db)
    child = subprocess.Popen([sys.executable, "-c", CHILD, db], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, cwd=str(ROOT), env=dict(os.environ, PYTHONPATH=str(ROOT)))
    try:
        assert child.stdout.readline().strip() == "ready"
        c = sqlite3.connect(db)
        c.execute("INSERT INTO executions(id,artifact_id,mode,identity,status,created_at,owner) VALUES('gone','a','sandbox','bob','running',?,?)", (now(), "0" * 32))
        c.execute("INSERT INTO executions(id,artifact_id,mode,identity,status,created_at) VALUES('legacy','a','sandbox','bob','running',?)", (now(),))
        c.execute("INSERT INTO executions(id,artifact_id,mode,identity,status,created_at,owner) VALUES('mine','a','sandbox','bob','running',?,?)", (now(), storage.OWNER))
        c.commit()
        Store(db)  # a second process start while the child is live
        state = rows(db)
        assert state["child-run"]["status"] == "running" and state["child-exec"]["status"] == "running"
        assert state["mine"]["status"] == "running"  # this process is alive too
        assert state["gone"]["status"] == "interrupted" and state["legacy"]["status"] == "interrupted"
        assert json.loads(state["gone"]["report"])["message"].startswith("The owning process ended")
    finally:
        child.kill()
        child.wait()
    # The child crashed without cleanup: the OS released its lock, so the next start interrupts its work.
    Store(db)
    state = rows(db)
    assert state["child-run"]["status"] == "interrupted" and state["child-exec"]["status"] == "interrupted"
    assert "may or may not have been applied" in json.loads(state["child-exec"]["report"])["message"]
    assert state["mine"]["status"] == "running"
    assert not any(p.stem != storage.OWNER for p in (tmp_path / "shared.sqlite3.owners").glob("*.lock"))


def test_a_finished_execution_is_never_rewritten(tmp_path):
    db = str(tmp_path / "done.sqlite3")
    Store(db)
    c = sqlite3.connect(db)
    c.execute("INSERT INTO executions(id,artifact_id,mode,identity,status,report,created_at,owner) VALUES('done','a','sandbox','bob','succeeded','{}',?,?)", (now(), "0" * 32))
    c.commit()
    Store(db)
    assert rows(db)["done"]["status"] == "succeeded"


# ---- the PID hint: only a PROVIDABLY dead process may make a contended lock look dead ----

CHILD_HOLDING_LOCK = r"""
import sys, time
from tools_service.persistence import recovery
f = open(sys.argv[1], "a+b")
recovery._lock(f)
print("held", flush=True)
sys.stdin.readline()
"""


def _dead_pid() -> int:
    """A PID the OS proves is gone: a child that exited and was waited for."""
    child = subprocess.Popen([sys.executable, "-c", "pass"])
    child.wait()
    return child.pid


def _hold_lock_in_child(path):
    child = subprocess.Popen(
        [sys.executable, "-c", CHILD_HOLDING_LOCK, str(path)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        cwd=str(ROOT),
        env=dict(os.environ, PYTHONPATH=str(ROOT)),
    )
    assert child.stdout.readline().strip() == "held"
    return child


def test_the_pid_is_written_past_the_locked_byte_so_a_live_owner_can_be_identified(tmp_path):
    lock = tmp_path / "owner.lock"
    lock.write_bytes(b"\xffgarbage" + b" " * 4 + b"4242\n")
    with open(lock, "r+b") as f:
        recovery._lock(f)
        assert recovery._read_pid(f) == 4242  # the holder can still be named while the byte lock is held
        recovery._lock(f, unlock=True)


def test_a_pid_that_the_os_proves_is_gone_is_not_alive():
    assert recovery._pid_alive(_dead_pid()) is False
    assert recovery._pid_alive(os.getpid()) is True
    assert recovery._pid_alive(0) is True  # an unusable value never kills a live owner


def test_a_contended_lock_whose_pid_is_provably_gone_is_the_dead_owners(tmp_path):
    """Windows can release a lock a few milliseconds after its process exits.

    The byte lock then still says "held", but the PID in the file proves the owner is gone. The decision is made on
    the PID (the only witness that can tell these apart), and the answer is "dead" so startup recovery can interrupt
    the abandoned run. A live PID would keep the fail-safe answer "alive" (covered by the process test above).
    """
    lock = tmp_path / "dead-owner.lock"
    lock.write_bytes(b"\x00" + b" " * 7 + f"{_dead_pid()}\n".encode("ascii"))
    holder = _hold_lock_in_child(lock)
    try:
        assert recovery.owner_alive(tmp_path / "db.sqlite3", "dead-owner") is False
    finally:
        holder.kill()
        holder.wait()


def test_a_missing_lock_file_means_the_owner_exited(tmp_path):
    assert recovery.owner_alive(tmp_path / "db.sqlite3", "never-started") is False
