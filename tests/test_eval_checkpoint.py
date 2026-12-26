import json
from evals import run

def test_evaluation_checkpoint_resume_does_not_repeat_completed_intents(tmp_path, monkeypatch):
    checkpoint = tmp_path / "checkpoint.json"
    monkeypatch.setattr(run, "CHECKPOINT", checkpoint)
    completed = {1: {"id": 1, "success": True, "api_requests": 4, "in": 1200, "out": 300}}
    partial = {"id": 2, "api_requests": 2, "in": 500, "out": 0}
    run.save_checkpoint(completed, partial, "dataset-hash", 5)
    loaded, loaded_partial = run.load_checkpoint("dataset-hash", True)
    assert loaded == completed
    assert loaded_partial == partial
    try:
        run.load_checkpoint("different-dataset", True)
        assert False, "A mismatched dataset must not resume an old checkpoint"
    except ValueError as exc:
        assert "differs" in str(exc)

def test_partial_results_record_actual_requests_tokens_and_rate_errors(tmp_path, monkeypatch):
    results = tmp_path / "results.json"
    monkeypatch.setattr(run, "RESULTS", results)
    complete = {1: {"id": 1, "success": True, "api_requests": 3, "rate_limit_errors": 0,
                    "in": 900, "out": 220, "calls": 1, "seconds": 25, "violations": []}}
    partial = {"id": 2, "api_requests": 1, "rate_limit_errors": 1, "in": 0, "out": 0}
    report = run.save_results(complete, partial, "daily quota exhausted")
    saved = json.loads(results.read_text(encoding="utf-8"))
    assert report["status"] == "blocked"
    assert saved["actual_api_requests"] == 4
    assert saved["rate_limit_errors"] == 1
    assert saved["tokens"] == {"input": 900, "output": 220}
    assert saved["evaluated"] == 1 and saved["partial_intent"]["id"] == 2
