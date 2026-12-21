"""全文思考流落盘 / 增量读取与系统提示词自定义覆盖的离线单元测试。"""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from pipeline.aspire.live_stream import LiveStreamWriter, read_stream, stream_paths
from pipeline.aspire import prompt_store


class LiveStreamTest(unittest.TestCase):
    def test_writer_and_incremental_read_keep_utf8_boundaries(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp)
            w = LiveStreamWriter(run_dir)
            w.begin_call(1, "首次思考")
            w.append(1, "先看桌面", "")
            w.marker(1, "自动续想第 2/5 段")
            w.append(1, "再决定用左臂", '{"action": "run_code"}')
            d = read_stream(run_dir, 1)
            self.assertTrue(d["available"])
            self.assertIn("━━ 首次思考 ━━", d["reasoning"])
            self.assertIn("先看桌面", d["reasoning"])
            self.assertIn("自动续想第 2/5 段", d["reasoning"])
            self.assertTrue(d["reasoning"].endswith("再决定用左臂"))
            self.assertTrue(d["content"].startswith("━━ 首次思考 ━━\n"))
            self.assertIn('{"action": "run_code"}', d["content"])
            self.assertFalse(d["more"])
            # 从返回的偏移继续读：没有新内容
            d2 = read_stream(run_dir, 1, d["r_off"], d["c_off"])
            self.assertEqual(d2["reasoning"], "")
            self.assertEqual(d2["content"], "")
            # 第二次调用写入分隔标题，增量读取只拿到新增部分
            w.begin_call(1, "沙盒打回 · 第 1 次改代码")
            w.append(1, "改成右臂")
            d3 = read_stream(run_dir, 1, d["r_off"], d["c_off"])
            self.assertTrue(d3["reasoning"].startswith("\n\n━━ 沙盒打回 · 第 1 次改代码 ━━"))
            self.assertTrue(d3["reasoning"].endswith("改成右臂"))
            # 第二次调用还没有正文：正文文件不应提前出现新的分隔标题
            self.assertEqual(d3["content"], "")

    def test_partial_multibyte_char_is_held_back_until_complete(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp)
            r_path, _ = stream_paths(run_dir, 2)
            r_path.parent.mkdir(parents=True)
            raw = "思考".encode("utf-8")
            r_path.write_bytes(raw[:-1])  # 模拟写入方恰好写到半个汉字
            d = read_stream(run_dir, 2)
            self.assertEqual(d["reasoning"], "思")
            self.assertEqual(d["r_off"], 3)
            with r_path.open("ab") as fh:
                fh.write(raw[-1:])
            d2 = read_stream(run_dir, 2, d["r_off"], d["c_off"])
            self.assertEqual(d2["reasoning"], "考")

    def test_missing_round_reports_unavailable(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            d = read_stream(Path(tmp), 3)
            self.assertFalse(d["available"])
            self.assertEqual((d["reasoning"], d["content"], d["r_off"], d["c_off"]), ("", "", 0, 0))

    def test_sse_reader_emits_deltas_that_rebuild_full_text(self) -> None:
        from unittest.mock import patch
        from pipeline.aspire.real_agent_loop import _read_chat_completion_response

        lines = []
        for i in range(40):
            lines.append("data: " + json.dumps({"choices": [{"delta": {"reasoning_content": f"第{i}步思考；"}}]}) + "\n")
        for i in range(10):
            lines.append("data: " + json.dumps({"choices": [{"delta": {"content": f"代码{i}\n"}}]}) + "\n")
        lines.append("data: [DONE]\n")

        class _Resp:
            headers = {"Content-Type": "text/event-stream"}

            def __iter__(self):
                return iter(lines)

        events: list[dict] = []
        clock = {"t": 0.0}

        def fake_monotonic() -> float:
            clock["t"] += 0.05  # 每个分片 50 ms：节流后只会发出部分进度事件
            return clock["t"]

        with patch("pipeline.aspire.real_agent_loop.time.monotonic", side_effect=fake_monotonic):
            content, reasoning, _finish = _read_chat_completion_response(_Resp(), stream=True, on_progress=events.append)
        self.assertLess(len(events), 51)
        self.assertEqual("".join(e["reasoning_delta"] for e in events), reasoning)
        self.assertEqual("".join(e["content_delta"] for e in events), content)
        self.assertTrue(events[-1]["reasoning_tail"].endswith("第39步思考；"))


class PromptStoreTest(unittest.TestCase):
    def test_defaults_match_module_constants(self) -> None:
        from pipeline.aspire.real_agent_loop import GENERAL_MULTIMODAL_SYSTEM_PROMPT
        from pipeline.aspire.real_code_policy import CODE_AS_POLICIES_SYSTEM_PROMPT

        self.assertEqual(prompt_store.default_prompt("l2"), CODE_AS_POLICIES_SYSTEM_PROMPT)
        self.assertEqual(prompt_store.default_prompt("l1"), GENERAL_MULTIMODAL_SYSTEM_PROMPT)

    def test_save_resolve_reset_and_history(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "system_prompts.json"
            default_l2 = prompt_store.default_prompt("l2")
            text, meta = prompt_store.resolve_system_prompt("l2", default_l2, path)
            self.assertEqual((text, meta["source"]), (default_l2, "default"))

            data = prompt_store.save_prompt("l2", default_l2 + "\n额外规则：抓取前先确认腕部高度。", "加一条规则", path)
            item = next(p for p in data["prompts"] if p["key"] == "l2")
            self.assertTrue(item["is_custom"])
            self.assertEqual(item["note"], "加一条规则")
            text, meta = prompt_store.resolve_system_prompt("l2", default_l2, path)
            self.assertTrue(text.endswith("额外规则：抓取前先确认腕部高度。"))
            self.assertEqual(meta["source"], "custom")
            # L1 不受影响
            self.assertEqual(prompt_store.resolve_system_prompt("l1", "L1默认", path)[1]["source"], "default")

            # 再次保存：旧自定义版本进入历史
            data = prompt_store.save_prompt("l2", "完全重写的提示词", "", path)
            item = next(p for p in data["prompts"] if p["key"] == "l2")
            self.assertEqual(item["text"], "完全重写的提示词")
            self.assertEqual(len(item["history"]), 1)
            self.assertIn("额外规则", item["history"][0]["text"])

            # 恢复默认：自定义版本归档，回到内置文本
            data = prompt_store.reset_prompt("l2", path)
            item = next(p for p in data["prompts"] if p["key"] == "l2")
            self.assertFalse(item["is_custom"])
            self.assertEqual(item["text"], default_l2)
            self.assertEqual(len(item["history"]), 2)
            self.assertEqual(prompt_store.resolve_system_prompt("l2", default_l2, path)[1]["source"], "default")

            # 保存与内置完全相同的文本等同于恢复默认
            prompt_store.save_prompt("l2", "临时版本", "", path)
            data = prompt_store.save_prompt("l2", default_l2, "", path)
            self.assertFalse(next(p for p in data["prompts"] if p["key"] == "l2")["is_custom"])

    def test_rejects_unknown_key_and_empty_text(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "system_prompts.json"
            with self.assertRaises(ValueError):
                prompt_store.save_prompt("l9", "x", "", path)
            with self.assertRaises(ValueError):
                prompt_store.save_prompt("l2", "   ", "", path)
            with self.assertRaises(ValueError):
                prompt_store.save_prompt("l2", "x" * (prompt_store.MAX_PROMPT_CHARS + 1), "", path)


class WebStreamEndpointTest(unittest.TestCase):
    def test_read_live_stream_validates_run_and_round(self) -> None:
        from web import aspire_real

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            run_dir = aspire_real._real_loop_root(root) / "web_20261217_000000_live"
            LiveStreamWriter(run_dir).append(1, "思考中", "")
            d = aspire_real.read_live_stream(root, run_dir.name, "1", "0", "0")
            self.assertEqual(d["reasoning"], "思考中")
            for bad in (("../etc", 1), ("_latest_snapshot", 1), (run_dir.name, 0), (run_dir.name, "x"), ("web_missing", 1)):
                with self.assertRaises(FileNotFoundError):
                    aspire_real.read_live_stream(root, bad[0], bad[1])


if __name__ == "__main__":
    unittest.main()
