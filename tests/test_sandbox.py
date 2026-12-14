import asyncio

from violett import sandbox


def test_sandbox_persists_partial_failure_and_continues(monkeypatch, tmp_path):
    def unavailable():
        raise sandbox.CheckIssue("GPU telemetry unavailable.")

    monkeypatch.setitem(sandbox.CHECKS["gpu"], "run", unavailable)
    monkeypatch.setattr(sandbox, "RUNS_DIR", tmp_path)
    run = sandbox.new_run(["gpu", "router"], source="nightly")

    asyncio.run(sandbox.execute_run(run))

    assert run["status"] == "failed"
    assert run["checks"][0]["summary"] == "GPU telemetry unavailable."
    assert run["checks"][1]["status"] == "passed"
    assert sandbox.recent_runs() == [run]
    assert list(tmp_path.glob("*.tmp")) == []


def test_sandbox_reports_disabled_web_without_searching(monkeypatch, tmp_path):
    from tools import web_search

    async def unexpected_search(*args, **kwargs):
        raise AssertionError("Web providers should not be called when disabled.")

    monkeypatch.setenv("VIOLETT_WEB", "0")
    monkeypatch.setattr(web_search, "search_web", unexpected_search)
    monkeypatch.setattr(sandbox, "RUNS_DIR", tmp_path)
    run = sandbox.new_run(["web"], source="manual")

    asyncio.run(sandbox.execute_run(run))

    assert run["status"] == "failed"
    assert "disabled" in run["checks"][0]["summary"]
