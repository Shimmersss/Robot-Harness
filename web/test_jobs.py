"""使用临时目录和独立的本机短进程验证监督、排队、取消。"""

import os
import subprocess
import sys
import time

import pytest

from web import job_runner, jobs, training_remote as remote

BODY = {"template": "demo", "steps": 1, "batch": 1}


def config(tmp_path, code="import time; time.sleep(.25)"):
    return dict(
        datasets_path=tmp_path / "datasets",
        runs_path=tmp_path / "runs",
        templates={"demo": {"label": "测试", "argv": ["{python}", "-c", code]}},
    )


def wait_for(cfg, job_id, expected):
    until = time.monotonic() + 12
    while time.monotonic() < until:
        detail = jobs.job_detail(cfg, job_id)
        job = detail["job"]
        if job["status"] == expected:
            return job
        if job["status"] not in job_runner.ACTIVE:
            break
        time.sleep(0.035)
    pytest.fail(f"等待 {expected} 未达成，{detail}")


def test_cancel_one_and_run_next(tmp_path):
    cfg = config(tmp_path, "import time; time.sleep(6)")
    a = jobs.start_job(cfg, BODY)["id"]
    wait_for(cfg, a, "running")
    other = config(tmp_path)
    b = jobs.start_job(other, BODY)["id"]
    c = jobs.start_job(other, BODY)["id"]
    assert len({a, b, c}) == 3
    assert wait_for(cfg, b, "queued")["started"] is None
    jobs.stop_job(cfg, b)
    assert "pid" not in wait_for(cfg, b, "stopped")
    assert wait_for(cfg, a, "running")
    assert wait_for(cfg, c, "queued")
    jobs.stop_job(cfg, a)
    stopped = wait_for(cfg, a, "stopped")
    assert stopped["returncode"] < 0
    last = wait_for(cfg, c, "finished")
    assert last["started"] >= stopped["ended"]
    assert jobs.stop_job(cfg, c)["status"] == "finished"


def test_survives_submitter_exit(tmp_path):
    cfg = config(tmp_path)
    script = """
from pathlib import Path
import sys
from web import jobs
cfg = dict(runs_path=Path(sys.argv[1]), templates={"demo": {"label":"隔离任务","argv":
    ["{python}", "-c", "import time,sys; time.sleep(.55);print('step:4 loss:0.001');sys.exit(7)"]}})
print(jobs.start_job(cfg,dict(template="demo",steps=5,batch=1))["id"])
"""
    identifier = subprocess.check_output(
        [sys.executable, "-c", script, str(cfg["runs_path"])], cwd=jobs.ROOT, text=True
    ).strip()
    assert wait_for(cfg, identifier, "running")
    assert wait_for(cfg, identifier, "failed")["returncode"] == 7
    assert jobs.job_detail(cfg, identifier)["points"] == [[4, 0.001]]


def test_pid_reuse_never_signalled(tmp_path, monkeypatch):
    cfg = config(tmp_path)
    identifier = "20260101-120000-demo"
    folder = cfg["runs_path"] / identifier
    folder.mkdir(parents=True)
    monkeypatch.setattr(os, "killpg", lambda *a: pytest.fail("不能按旧 PID 停止"))
    for version in (1, 2):
        job_runner.atomic_json(
            folder / "job.json", {"status": "running", "pid": os.getpid(), "supervisor": version}
        )
        assert jobs.stop_job(cfg, identifier)["status"] == "lost"
        assert not (folder / "cancel").exists()


def test_failed_signal_still_waits(tmp_path, monkeypatch):
    job = dict(id="demo", argv=[sys.executable, "-c", "import time; time.sleep(.22)"], cwd=str(tmp_path))
    original = job_runner.atomic_json
    folder = tmp_path / "jobs"
    folder.mkdir()

    def record(path, data):
        original(path, data)
        if data["status"] == "running":
            (folder / "cancel").touch()

    def denied(*args):
        raise PermissionError("没有权限")

    monkeypatch.setattr(os, "killpg", denied)
    monkeypatch.setattr(job_runner, "atomic_json", record)
    with (tmp_path / "owner").open("wb") as slot:
        job_runner._run(folder, job, slot)
    assert job["status"] == "finished" and "没有权限" in job["error"]


def test_content_bound_to_job(tmp_path):
    cfg = config(tmp_path, "print('ready')")
    cfg["templates"]["demo"]["needs_dataset"] = True
    root = cfg["datasets_path"] / "samples"
    (root / "meta").mkdir(parents=True)
    (root / "meta/info.json").write_text("{}")
    digest = remote.digest_manifest(remote.manifest(root))
    body = dict(BODY, dataset="samples", expected_sha256=digest)
    ok = jobs.start_job(cfg, body)
    assert wait_for(cfg, ok["id"], "finished")["dataset_sha256"] == digest
    (root / "added").write_text("change")
    bad = jobs.start_job(cfg, body)
    assert "pid" not in wait_for(cfg, bad["id"], "failed")
    assert "内容已变化" in jobs.job_detail(cfg, bad["id"])["job"]["error"]
    with pytest.raises(jobs.BadRequest):
        jobs.start_job(cfg, dict(body, expected_sha256="invalid"))


def test_sync_root_and_differences(tmp_path, monkeypatch):
    cfg = {"dir": "/work"}
    assert remote.dataset_root(cfg, "/work/custom", "/work/custom") == "/work/custom"
    for path in ["/work", "/work/../elsewhere", "/work-other/data", "relative", None]:
        with pytest.raises(remote.RemoteError):
            remote.dataset_root(cfg, path)
    with pytest.raises(remote.RemoteError):
        remote.dataset_root(cfg, "/work/new", "/work/old")
    (tmp_path / "a").write_text("a")
    (tmp_path / "b").write_text("b")
    existing = {"./a": "changed", "./extra": "extra"}
    monkeypatch.setattr(remote, "remote_manifest", lambda *_: existing)
    state = dict(root="/work/custom", target="/work/custom/samples", verify_only=True, total=2)
    remote._sync(cfg, tmp_path, "samples", state)
    assert state["state"] == "conflict"
    assert [v["paths"] for v in state["diff"].values()] == [["./b"], ["./extra"], ["./a"]]
    existing = None
    remote._sync(cfg, tmp_path, "samples", state)
    assert state["state"] == "missing"
    existing = remote.manifest(tmp_path)
    remote._sync(cfg, tmp_path, "samples", state)
    assert state["state"] == "done"


def test_stream_verify_and_publish_locally(tmp_path, monkeypatch):
    """只把 SSH 传输换成同机 shell。实际运行 tar、两端核对、发布和冲突检测。"""
    from web import dataset_files

    source = tmp_path / "source"
    root = tmp_path / "project"
    target = root / "custom datasets" / "例子"
    (source / "meta").mkdir(parents=True)
    (source / "meta/stats.json").write_text('{"v":1}')
    file = source / "空 格'换行\n名字"
    file.write_bytes(b"data" * 30000)
    (source / ".DS_Store").write_text("skip")
    cfg = dict(dir=str(root.resolve()), ssh="unused")
    target = target.resolve()
    monkeypatch.setattr(remote, "ssh_base", lambda _: ["sh", "-c", 'exec sh -c "$2"'])
    state = dict(root=str(target.parent), target=str(target), sent=0, total=120007)
    remote._sync(cfg, source, target.name, state)
    assert state["state"] == "done", state
    assert not (target / ".DS_Store").exists()
    assert dataset_files.manifest(source) == dataset_files.manifest(target)
    assert not list(target.parent.glob(".sync-*"))
    file.write_text("changed")
    remote._sync(cfg, source, target.name, state)
    assert state["state"] == "conflict"
    assert (target / file.name).stat().st_size == 120000
    alias = root / "alias"
    alias.symlink_to(tmp_path, target_is_directory=True)
    with pytest.raises(ValueError):
        dataset_files.remote_action("inspect", root.resolve(), alias.parent.resolve() / "alias" / "source")


def test_http_restart_retains_queue(tmp_path):
    """实际关闭并重启 HTTP 服务，原子读取仍运行、排队和已结束的作业。"""
    from contextlib import contextmanager
    import json
    from urllib.request import ProxyHandler, Request, build_opener

    program = """
from pathlib import Path
from web import server, storage
import sys
cfg = dict(runs_path=Path(sys.argv[1])/"runs", datasets_path=Path(sys.argv[1])/"datasets",
    templates={"demo":{"label":"服务重启","argv":["{python}","-c",
        "import time; print('begin');time.sleep({steps});print('done')"]}})
server.load_config=storage.load_config=lambda:cfg
server.env_info=lambda: {}
httpd=server.ThreadingHTTPServer(("127.0.0.1",0),server.Handler)
print(httpd.server_address[1],flush=True)
httpd.serve_forever()
"""
    client = build_opener(ProxyHandler({}))

    @contextmanager
    def serve():
        process = subprocess.Popen(
            [sys.executable, "-c", program, str(tmp_path)],
            cwd=jobs.ROOT,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            port = process.stdout.readline().strip()
            assert port.isdigit(), process.communicate(timeout=5)[1]

            def call(path, body=None):
                req = Request(
                    f"http://127.0.0.1:{port}/api/" + path,
                    headers={"Content-Type": "application/json"},
                    data=json.dumps(body).encode() if body else None,
                )
                with client.open(req, timeout=5) as response:
                    return json.load(response)

            yield call
        finally:
            process.terminate()
            process.communicate(timeout=5)

    cfg = config(tmp_path)
    with serve() as call:
        a = call("start", dict(BODY, steps=6))["job"]
        wait_for(cfg, a["id"], "running")
        b = call("start", BODY)["job"]
    with serve() as call:
        states = {j["id"]: j["status"] for j in call("overview")["jobs"]}
        assert states == {a["id"]: "running", b["id"]: "queued"}
        call("stop", {"id": a["id"]})
        wait_for(cfg, a["id"], "stopped")
        wait_for(cfg, b["id"], "finished")
    with serve() as call:
        final = call("job?id=" + b["id"])
        assert final["job"]["returncode"] == 0 and "done" in final["log"]


def test_digest_cancel_and_before_start_duration(tmp_path):
    from web import dataset_files, training_view

    (tmp_path / "test.data").write_bytes(b"example")
    with pytest.raises(InterruptedError):
        dataset_files.manifest(tmp_path, cancelled=lambda: True)
    job = dict(status="stopped", started=None, ended=20, submitted=10, params=BODY)
    detail = training_view.add_summary(dict(job=job, log="", points=[]))
    assert detail["summary"]["seconds"] is None
