import importlib.util
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("oracle_retry", Path(__file__).parent.parent / "deploy" / "oracle-retry.py")
retry = importlib.util.module_from_spec(spec)
spec.loader.exec_module(retry)


class OciError(Exception):  # same attributes as oci.exceptions.ServiceError
    def __init__(self, status, message):
        super().__init__(message)
        self.status, self.message = status, message


def test_waits_out_capacity_then_returns_the_server():
    answers = [OciError(500, "Out of host capacity."), OciError(429, "Too many requests"), "server"]
    sleeps, tried = [], []

    def launch(ad):
        tried.append(ad)
        r = answers.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    assert retry.launch_until_free(launch, ["AD-1"], 120, sleep=sleeps.append, log=lambda m: None) == "server"
    assert tried == ["AD-1"] * 3 and len(sleeps) == 2 and all(120 <= s <= 150 for s in sleeps)


def test_tries_every_domain_before_sleeping():
    def launch(ad):
        if ad == "AD-1":
            raise OciError(500, "Out of host capacity.")
        return ad

    sleeps = []
    assert retry.launch_until_free(launch, ["AD-1", "AD-2"], 60, sleep=sleeps.append, log=lambda m: None) == "AD-2"
    assert sleeps == []


def test_real_errors_stop_at_once():
    def launch(ad):
        raise OciError(400, "LimitExceeded: standard-a1-core-count")

    with pytest.raises(OciError):
        retry.launch_until_free(launch, ["AD-1"], 60, sleep=lambda s: pytest.fail("slept"), log=lambda m: None)


def test_never_asks_above_the_free_limit(monkeypatch):
    monkeypatch.setattr("sys.argv", ["oracle-retry.py", "--ocpus", "4", "--memory", "24"])
    with pytest.raises(SystemExit, match="Always Free limit"):
        retry.main()
