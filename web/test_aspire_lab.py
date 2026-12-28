"""独立 ASPIRE 网页的 HTTP 回归。仅绑定环回临时端口，所有实验都在临时目录。"""

from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import json
from threading import Thread
from urllib.parse import urlencode

import pytest

from pipeline.aspire.feedback_params_v3 import DEFAULT_PARAMS
from pipeline.aspire.lab_v3 import Lab
from pipeline.aspire.paired_v3 import write_json
from web.aspire_lab import ASSETS, OfflineHandler


API = "/api/aspire3/"
JOB = "sim_" + "1" * 32


@pytest.fixture
def lab(tmp_path, monkeypatch):
    instance = Lab(tmp_path / "isolated")

    def unexpected_worker(*args, **kwargs):
        raise AssertionError("HTTP 接口测试不应启动仿真进程")

    monkeypatch.setattr(instance, "_launch", unexpected_worker)
    return instance


@pytest.fixture
def request_local(lab):
    with ThreadingHTTPServer(("127.0.0.1", 0), OfflineHandler) as server:
        server.lab = lab
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": .01}, daemon=True)
        thread.start()

        def send(path, *, body=None, headers=None, expected=200):
            connection = HTTPConnection(*server.server_address, timeout=5)
            try:
                if body is not None and not isinstance(body, bytes):
                    body = json.dumps(body).encode()
                origin = f"http://127.0.0.1:{server.server_port}"
                fields = {"Origin": origin, "Content-Type": "application/json", **(headers or {})}
                connection.request("GET" if body is None else "POST", path, body=body, headers=fields)
                response = connection.getresponse()
                data = response.read()
                assert response.status == expected, (path, response.status, data[:160])
                assert int(response.headers["Content-Length"]) == len(data)
                assert response.headers["Cache-Control"] == "no-store"
                assert response.headers["X-Content-Type-Options"] == "nosniff"
                assert "frame-ancestors 'none'" in response.headers["Content-Security-Policy"]
                if response.headers["Content-Type"].startswith("application/json"):
                    payload = json.loads(data)
                    if expected >= 400:
                        assert payload.get("error")
                    return payload
                return response.headers["Content-Type"], data
            finally:
                connection.close()

        try:
            yield send
        finally:
            server.shutdown()
            thread.join(timeout=5)
            assert not thread.is_alive()


def test_entry_and_static_allowlist(request_local):
    mime, page = request_local("/")
    assert mime.startswith("text/html") and b"ASPIRE 3.0" in page
    assert (mime, page) == request_local("/aspire3.html")
    assert set(ASSETS) == {
        "/aspire3.html", "/aspire3.js", "/aspire3.css", "/appearance.js", "/workbench.css", "/icons.svg",
    }
    for path, expected_mime in ASSETS.items():
        actual, data = request_local(path + "?v=3")
        assert data and actual == expected_mime
    for path in ("/index.html", "/console.js", "/server.py", "/../README.md", "/assets/unknown.png"):
        request_local(path, expected=404)


def test_catalog_and_empty_store_have_no_side_effects(lab, request_local):
    catalog = request_local(API + "catalog")
    assert catalog["jobs"] == [] and isinstance(catalog["missing"], list)
    assert catalog["defaults"] == DEFAULT_PARAMS and set(catalog["bounds"]) == set(DEFAULT_PARAMS)
    assert request_local(API + "skills") == {"skills": []}
    assert not lab.root.exists()


def test_origin_host_method_and_body_validation(lab, request_local):
    for headers in ({"Origin": "http://outside.invalid"}, {"Origin": "null"},
                    {"Host": "outside.invalid", "Origin": "http://outside.invalid"}):
        request_local(API + "catalog", headers=headers, expected=403)
        request_local(API + "start", body={}, headers=headers, expected=403)
    request_local("/api/other", body={}, expected=403)
    request_local(API + "start", body={}, headers={"Content-Type": "text/plain"}, expected=415)
    for raw in (b"", b"{", b"null", b"[]", b'{"x":"' + b"x" * 16384 + b'"}'):
        request_local(API + "start", body=raw, expected=400)
    for path in ("unknown", "start", "save", "pin"):
        request_local(API + path, expected=422)
    for path in ("unknown", "catalog", "skills", "import-legacy"):
        request_local(API + path, body={}, expected=422)
    assert not lab.root.exists()


def test_invalid_experiment_parameters_are_rejected_before_launch(lab, request_local):
    for invalid in (
        {"mode": "other"}, {"seed": True}, {"arm": "unknown"}, {"disturbance": "missing"},
        {"seed": 2**32 - 1, "repeats": 2}, {"max_attempts": 0},
        {"mode": "evolve", "train_cases": 0}, {"mode": "evolve", "population": -1},
        {"params": {"grasp_dx": 1}}, {"params": {"unknown": 0}},
        {"version": 1}, {"skill_id": "absent"}, {"folder": "other"},
    ):
        request_local(API + "start", body=invalid, expected=422)
    assert not lab.jobs.exists()


def test_job_episode_and_frame_are_scoped_to_one_manifest(lab, request_local):
    folder = lab.jobs / JOB
    frames = folder / "episodes" / "e1"
    frames.mkdir(parents=True)
    write_json(folder / "job.json", {"id": JOB, "status": "completed", "created": 1})
    write_json(folder / "summary.json", {"status": "completed", "episodes": [{"id": "e1"}]})
    write_json(frames.with_suffix(".json"), {"trace": [{"image": "frame_001.png"}]})
    write_json(folder / "episodes" / "e2.json", {"trace": []})
    frame = frames / "frame_001.png"
    frame.write_bytes(b"\x89PNG\r\n\x1a\n")
    assert request_local(API + "catalog")["jobs"][0]["id"] == JOB
    assert request_local(API + "experiment?id=" + JOB)["summary"]["status"] == "completed"
    info = "?id=" + JOB + "&episode=e1"
    assert request_local(API + "episode" + info)["trace"][0]["image"] == frame.name
    assert request_local(API + "frame" + info + "&index=0") == ("image/png", frame.read_bytes())
    for path in ("experiment?id=unknown", "experiment?id=..%2Fother", "episode?id=" + JOB + "&episode=e2",
                 "episode?id=" + JOB + "&episode=..", "frame" + info + "&index=-1", "frame" + info + "&index=1"):
        request_local(API + path, expected=422)
    frame.unlink()
    frame.symlink_to(folder / "job.json")
    request_local(API + "frame" + info + "&index=0", expected=422)


@pytest.mark.parametrize("part", (
    "experiments", JOB, "job.json", "summary.json", "episodes", "episodes/e1.json",
    ".worker.lock", "cancel", "worker.log",
))
def test_linked_experiment_paths_are_rejected(tmp_path, lab, request_local, part):
    folder = lab.jobs / JOB
    (folder / "episodes").mkdir(parents=True)
    write_json(folder / "job.json", {"id": JOB, "status": "completed", "created": 1})
    write_json(folder / "summary.json", {"status": "completed", "episodes": [{"id": "e1"}]})
    write_json(folder / "episodes/e1.json", {"trace": []})
    source = {"experiments": lab.jobs, JOB: folder}.get(part, folder / part)
    if part in (".worker.lock", "cancel", "worker.log"):
        source.touch()
    outside = tmp_path / "other"
    source.rename(outside)
    source.symlink_to(outside, target_is_directory=outside.is_dir())
    request_local(API + "episode?id=" + JOB + "&episode=e1", expected=422)
    if part != "episodes/e1.json":
        request_local(API + "experiment?id=" + JOB, expected=422)
    if part == "experiments":
        request_local(API + "catalog", expected=422)
        request_local(API + "start", body={"mode": "compare"}, expected=422)
        assert list(outside.iterdir()) == [outside / JOB]
    elif part != "episodes/e1.json":
        assert request_local(API + "catalog")["jobs"] == []


def test_linked_skill_store_is_rejected(tmp_path, lab, request_local):
    db = lab.memory().path
    db.parent.mkdir(parents=True)
    target = tmp_path / "outside.sqlite3"
    target.touch()
    db.symlink_to(target)
    request_local(API + "skills", expected=422)
    request_local(API + "pin", body={"skill_id": "missing", "version": 1}, expected=422)
    assert target.read_bytes() == b""


def test_skills_history_diff_and_activation(request_local, lab):
    db = lab.memory()
    for shift in (0., .01):
        row = db.record_feedback({
            "feedback": True, "success": False, "fitness_score": .3, "failure_reason": "盒外",
            "params": {**DEFAULT_PARAMS, "grasp_dx": shift}, "arm": "left", "seed": 4,
        })
    key = {"skill_id": row["skill_id"]}
    query = urlencode({"arm": "left", "query": "盒外"})
    results = request_local(API + "skills?" + query)["skills"]
    assert len(results) == 1 and results[0]["version"] == 2 and "episodes" not in results[0]
    assert request_local(API + "skills?arm=right")["skills"] == []
    history = request_local(API + "history?" + urlencode(key))["versions"]
    assert [r["version"] for r in history] == [2, 1]
    diff = request_local(API + "diff?" + urlencode({**key, "a": 1, "b": 2}))
    assert diff["changes"]["grasp_dx"]["delta"] == .01 and "episodes" not in diff["before"]
    assert request_local(API + "rollback", body={**key, "version": 1})["pinned"]
    assert request_local(API + "skills")["skills"][0]["version"] == 1
    request_local(API + "pin", body={**key, "version": 3}, expected=422)
    assert request_local(API + "pin", body={**key, "version": None})["version"] == 2
