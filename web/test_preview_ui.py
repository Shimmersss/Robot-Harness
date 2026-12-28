"""隔离验收的接口约定，直接调用处理函数，不监听端口。"""

import json
import unittest
from html.parser import HTMLParser
from types import SimpleNamespace
from xml.etree import ElementTree

from web.preview_ui import ASSETS, Preview


class _Page(HTMLParser):
    def __init__(self, doc):
        super().__init__()
        self.ids = []
        self.targets = []
        self.tabs = []
        self.files = set()
        self.icons = set()
        self.feed(doc)

    def handle_starttag(self, tag, attrs):
        node = dict(attrs)
        if "id" in node:
            self.ids.append(node["id"])
        if "data-tab" in node:
            self.tabs.append(node["data-tab"])
        for key in ("data-open-tab", "aria-controls", "aria-labelledby"):
            self.targets.extend(node.get(key, "").split())
        if tag == "link":
            self.files.add(node["href"])
        if tag == "script" and "src" in node:
            self.files.add(node["src"])
        if tag == "use":
            self.icons.add(node["href"].partition("#")[2])


def request(path, method="GET", mode="sample"):
    # 不提供 rfile。测试也能发现 POST 误读请求体的回归。
    result = {}
    handler = SimpleNamespace(
        path=path,
        server=SimpleNamespace(mode=mode),
        send=lambda data, mime, status=200: result.update(
            data=data, mime=mime, status=status
        ),
    )
    getattr(Preview, "do_" + method)(handler)
    return result


class PreviewTest(unittest.TestCase):
    def test_resources_and_links(self):
        page = request("/")["data"].decode()
        self.assertIn('data-preview="true"', page)
        self.assertNotIn('id="preview-flag" hidden', page)
        self.assertNotIn('data-preview="true"', ASSETS["/"].read_text())
        doc = _Page(page)
        self.assertEqual(len(set(doc.ids)), len(doc.ids))
        self.assertFalse(set(doc.targets + doc.tabs) - set(doc.ids))
        self.assertFalse(doc.files - set(ASSETS))
        # 官方产品图不随仓库分发，缺失时页面会移除图片
        required = {k: v for k, v in ASSETS.items() if k != "/assets/kuavo-4-pro.png"}
        self.assertTrue(all(item.is_file() for item in required.values()))
        symbols = ElementTree.fromstring(request("/icons.svg")["data"])
        ids = {node.get("id") for node in symbols.iter()}
        aliases = {node.get("href")[1:] for node in symbols.iter() if node.get("href")}
        self.assertFalse((doc.icons | aliases) - ids)

    def test_preview_rejects_commands_and_unknown_files(self):
        for path in (
            "/api/robot/execute",
            "/api/aspire/real/run",
            "/api/training/start",
        ):
            self.assertEqual(request(path, "POST")["status"], 403)
        for path in ("/server.py", "/../README.md", "/api/unknown"):
            self.assertEqual(request(path)["status"], 404)
        template = json.loads(request("/api/overview")["data"])["templates"]
        for card in template.values():
            self.assertFalse({"argv", "cwd", "command", "env"} & set(card))

    def test_workflow_preview_only_exposes_builtin_graphs(self):
        catalog = json.loads(request("/api/workflow/catalog")["data"])
        self.assertEqual(len(catalog["node_catalog"]), 13)
        self.assertEqual(len(catalog["templates"]), 4)
        for field in ("runs", "active_runs", "profiles", "workflows", "replay_rounds", "meshes"):
            self.assertEqual(catalog[field], [])
        for template in catalog["templates"]:
            graph = json.loads(request("/api/workflow/get?id=" + template["id"])["data"])
            self.assertTrue(template["builtin"])
            self.assertEqual(graph["workflow"], template)
        self.assertEqual(request("/api/workflow/get?id=unknown")["status"], 404)
        for op in ("save", "run", "test_node", "replay", "stop", "resume_gate"):
            self.assertEqual(request("/api/workflow/" + op, "POST")["status"], 403)

    def test_experiment_samples_and_trajectory_are_consistent(self):
        path = "/api/experiments/history"
        data = json.loads(request(path)["data"])
        reports = data["reports"]
        self.assertIn("合成", "".join(data["warnings"]))
        self.assertEqual({r["step"] for r in reports}, {2000, 4000, 6000})
        self.assertEqual(len({r["protocol"] for r in reports}), 1)
        self.assertEqual(json.loads(request(path, mode="empty")["data"])["reports"], [])
        self.assertEqual(json.loads(request(path, mode="offline")["data"]), data)
        for report in reports:
            held = [ep for ep in report["episodes"] if ep["holdout"]]
            self.assertEqual(len(held), 2)
            for ep in report["episodes"]:
                route = f"/api/experiments/trajectory?report={report['id']}&episode={ep['id']}"
                trace = json.loads(request(route)["data"])
                self.assertEqual(len(trace["record"]), ep["frames"])
                self.assertEqual(sum(trace["valid"]), ep["valid_frames"])
                self.assertEqual(sum(p["valid_frames"] for p in trace["phases"]), ep["frames"])
                for i, row in enumerate(trace["hold"]):
                    self.assertEqual(len(row), 26)
                    self.assertEqual(row, trace["state"][i - i % report["horizon"]])
                for key, (a, b) in trace["groups"].items():
                    self.assertAlmostEqual(report["holdout_mae"][key],
                                           sum(e["mae"][key] for e in held) / len(held))
                    for field, score in (("pred", "mae"), ("hold", "baseline")):
                        values = [abs(x[j] - y[j]) for x, y in zip(trace["record"], trace[field])
                                  for j in range(a, b)]
                        self.assertAlmostEqual(ep[score][key], sum(values) / len(values))
                self.assertEqual(request(route, mode="empty")["status"], 404)
        self.assertEqual(request("/api/experiments/trajectory?report=other&episode=0:1")["status"], 404)
        for action in ("subset", "trial", "manifest"):
            self.assertEqual(request("/api/experiments/" + action, "POST")["status"], 403)

    def test_modes(self):
        for mode in ("sample", "offline", "empty"):
            overview = json.loads(request("/api/overview", mode=mode)["data"])
            self.assertTrue(overview["preview"])
            self.assertEqual(bool(overview["datasets"]), mode != "empty")
            training = json.loads(request("/api/training/overview", mode=mode)["data"])
            self.assertEqual(bool(training["gpus"]), mode == "sample")
            live = json.loads(request("/api/live", mode=mode)["data"])
            self.assertEqual(live["state"] == "connected", mode == "sample")
            steps = json.loads(request("/api/pipeline", mode=mode)["data"])["steps"]
            self.assertEqual(len(steps), 9)

    def test_wrist_keys_are_mapped_once(self):
        for live, episode, name in (("r", "l", "左腕"), ("l", "r", "右腕")):
            a = request("/api/live/image?camera=wrist_cam_" + live)["data"]
            b = request("/api/episode/image?camera=wrist_cam_" + episode)["data"]
            self.assertEqual(a, b)
            self.assertIn(name, a.decode())
        self.assertIn(
            b"rotate(180", request("/api/live/image?camera=head_cam_h")["data"]
        )
        self.assertNotIn(
            b"rotate(180", request("/api/live/image?camera=head_snapshot")["data"]
        )

    def test_collection_is_idle_in_preview(self):
        state = json.loads(request("/api/aspire/real/overview")["data"])
        self.assertFalse(state["capabilities"]["foam_collection"])
        self.assertEqual(state["job"]["status"], "idle")
        self.assertEqual(
            json.loads(request("/api/aspire/real/job")["data"])["job"], state["job"]
        )
        self.assertEqual(request("/api/aspire/real/start", "POST")["status"], 403)

    def test_automatic_collection_sample(self):
        listing = json.loads(request("/api/collect/recordings")["data"])["episodes"]
        watch = json.loads(request("/api/collect/state")["data"])["jobs"]["watch"]
        opened = [row["episode_id"] for row in watch["recordings"]]
        self.assertLessEqual(set(opened), {item["id"] for item in listing})
        for episode in opened:
            detail = json.loads(request("/api/collect/segments?id=" + episode)["data"])
            for segment in detail["record"]["segments"]:
                self.assertLessEqual(segment["end_s"], detail["times"][-1])
        for mode in ("offline", "empty"):
            jobs = json.loads(request("/api/collect/state", mode=mode)["data"])["jobs"]
            self.assertIsNone(jobs["watch"])
        self.assertEqual(request("/api/collect/watch", "POST")["status"], 403)


if __name__ == "__main__":
    unittest.main()
