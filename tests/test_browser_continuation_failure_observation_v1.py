from hashlib import sha256
import json

from nico.comprehensive_browser_continuation_dispatch_v1 import _log_continuation_failure


def test_failure_log_retains_static_code_without_dynamic_message(capsys):
    _log_continuation_failure("comprun_test", ValueError("invalid_run_record:secret-evidence"))
    output = capsys.readouterr().out
    assert "secret-evidence" not in output
    value = json.loads(output.split(" ", 1)[1])
    assert value["error_code"] == "invalid_run_record"
    assert value["error_type"] == "ValueError"
    assert value["content_retained"] is False


def test_unknown_message_cannot_be_exposed_as_code(capsys):
    _log_continuation_failure("comprun_test", RuntimeError("secret-evidence"))
    output = capsys.readouterr().out
    assert "secret-evidence" not in output
    assert json.loads(output.split(" ", 1)[1])["error_code"] == "unrecognized"


def test_requester_failure_uses_the_same_digest_as_its_worker_start(capsys):
    run_id = "comprun_5251" + "a" * 28
    _log_continuation_failure(run_id, ValueError("stale_revision:private context"))
    output = capsys.readouterr().out
    assert run_id not in output and "private context" not in output
    event = json.loads(output.split(" ", 1)[1])
    assert "run_id" not in event
    assert event["run_sha256"] == sha256(run_id.encode("ascii")).hexdigest()
    assert event["error_code"] == "stale_revision"
