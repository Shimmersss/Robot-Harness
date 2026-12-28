"""只装 web/requirements.txt 时，训练台必须能启动。不连接机器人。"""

import json
from pathlib import Path
import subprocess
import sys
import urllib.request

ROOT = Path(__file__).resolve().parents[1]

# 屏蔽可选依赖，这样在装齐依赖的开发机上也能测出顶层误导入。
# 不走 server.main()：它会读取本机保存的机器人连接。
PROGRAM = """
import sys
from http.server import ThreadingHTTPServer

BLOCKED = {"PIL", "scipy", "mujoco", "cv2", "imageio", "yaml", "torch", "cap_harness"}

class Block:
    def find_spec(self, name, path=None, target=None):
        if name.split(".")[0] in BLOCKED:
            raise ModuleNotFoundError(f"No module named {name!r}", name=name)

sys.meta_path.insert(0, Block())
from web import server

httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
print(httpd.server_address[1], flush=True)
httpd.serve_forever()
"""


def test_server_starts_without_optional_dependencies():
    process = subprocess.Popen(
        [sys.executable, "-c", PROGRAM], cwd=ROOT, text=True,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    try:
        line = process.stdout.readline().strip()
        assert line.isdigit(), process.communicate(timeout=10)[1]
        client = urllib.request.build_opener(urllib.request.ProxyHandler({}))

        def get(path):
            with client.open(f"http://127.0.0.1:{line}{path}", timeout=15) as response:
                assert response.status == 200
                return response.read()

        assert "工作台".encode() in get("/")
        # 正式服务和隔离预览均需要提供外观、导航和各面板的全部资源。
        from web.web_assets import STATIC_TYPES

        for asset in STATIC_TYPES:
            assert get(asset) == (ROOT / "web" / asset.lstrip("/")).read_bytes()
        assert json.loads(get("/api/health"))["service"] == "kuavo-training"
        lab = json.loads(get("/api/aspire3/catalog"))
        assert {"PIL", "mujoco", "scipy"} <= set(lab["missing"])
        assert "grasp_dx" in lab["defaults"]
        catalog = json.loads(get("/api/workflow/catalog"))
        assert len(catalog["node_catalog"]) == 13 and catalog["templates"]
        json.loads(get("/api/aspire/real/overview"))
    finally:
        process.kill()
        process.communicate()


def test_missing_dependency_message_points_to_readme(tmp_path, monkeypatch):
    import pytest
    from types import SimpleNamespace

    from pipeline.workflow import nodes

    def needs_missing(ctx, cfg, node_dir):
        raise ModuleNotFoundError("No module named 'mujoco'", name="mujoco")

    monkeypatch.setitem(nodes.NODE_EXECUTORS, "start", needs_missing)
    ctx = SimpleNamespace(sys_vars={}, node_outputs={})
    with pytest.raises(RuntimeError, match="mujoco.*ASPIRE 可选依赖"):
        nodes.execute_node({"type": "start"}, ctx, tmp_path / "node")
