import json

import pytest

from app import notify_run


def test_sc3_endpoint_extracts_uid_from_sendkey():
    assert (
        notify_run.sc3_endpoint("sctp12345tabcdef")
        == "https://12345.push.ft07.com/send/sctp12345tabcdef.send"
    )


@pytest.mark.parametrize("sendkey", ["", "SCT123abc", "sctpabc", "sctp12"])
def test_sc3_endpoint_rejects_non_sc3_sendkeys(sendkey):
    assert notify_run.sc3_endpoint(sendkey) is None


def test_is_success_requires_exit_zero_and_every_target_success():
    ok = {"results": [{"status": "success"}, {"status": "success"}]}
    partial = {"results": [{"status": "success"}, {"status": "failed"}]}
    assert notify_run.is_success(0, ok)
    assert not notify_run.is_success(1, ok)
    assert not notify_run.is_success(0, partial)
    assert not notify_run.is_success(0, {"results": []})
    assert not notify_run.is_success(0, None)


def test_build_report_counts_failures_and_keeps_alias_only():
    result = {
        "task_id": "daily-streak",
        "results": [
            {"target": "好友01", "status": "success", "sent": 1},
            {"target": "好友02", "status": "failed", "error": "搜索不到目标好友"},
        ],
    }
    title, desp = notify_run.build_report(1, result, 2, 3, now="2026-12-01 00:50:00")
    assert "1/2" in title
    assert "好友02" in desp
    assert "搜索不到目标好友" in desp
    assert "第 2/3 次" in desp


def test_build_report_without_results_falls_back_to_runtime_failure(tmp_path, monkeypatch):
    log_path = tmp_path / "run.log"
    log_path.write_text("line1\nERROR boom\n", encoding="utf-8")
    monkeypatch.setattr(notify_run, "LOG_PATH", log_path)
    title, desp = notify_run.build_report(2, None, 1, 1, now="2026-12-01 00:50:00")
    assert "没跑起来" in title
    assert "ERROR boom" in desp


def test_clear_failed_placeholders_only_drops_todays_failures(tmp_path, monkeypatch):
    history = {
        "daily-streak:2026-12-01:好友01:0-a": {"status": "success"},
        "daily-streak:2026-12-01:好友02:0-a": {"status": "unknown"},
        "daily-streak:2026-11-30:好友02:0-a": {"status": "unknown"},
        "other-task:2026-12-01:好友03:0-a": {"status": "unknown"},
    }
    path = tmp_path / "history.json"
    path.write_text(json.dumps(history), encoding="utf-8")
    monkeypatch.setattr(notify_run, "HISTORY_PATH", path)

    removed = notify_run.clear_failed_placeholders("daily-streak", "2026-12-01")

    remaining = json.loads(path.read_text(encoding="utf-8"))
    assert removed == 1
    assert set(remaining) == {
        "daily-streak:2026-12-01:好友01:0-a",
        "daily-streak:2026-11-30:好友02:0-a",
        "other-task:2026-12-01:好友03:0-a",
    }


def test_clear_failed_placeholders_is_noop_without_history(tmp_path, monkeypatch):
    monkeypatch.setattr(notify_run, "HISTORY_PATH", tmp_path / "missing.json")
    assert notify_run.clear_failed_placeholders("daily-streak", "2026-12-01") == 0

def test_main_fails_fast_when_run_script_missing(tmp_path, monkeypatch):
    pushed = []
    monkeypatch.setattr(notify_run, "RUN_SCRIPT", tmp_path / "missing.py")
    monkeypatch.setattr(notify_run, "push", lambda title, desp: pushed.append(title))
    assert notify_run.main() == 2
    assert pushed and "run.py" in pushed[0]