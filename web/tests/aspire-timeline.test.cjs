// 只执行时间线代码。使用最小节点树检查可见文本和异步状态，不启动服务。
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");
const source = name => fs.readFileSync(path.join(__dirname, "..", name), "utf8");

function element() {
  return {
    children: [], dataset: {}, style: {}, textContent: "",
    append(...nodes) { this.children.push(...nodes); },
    replaceChildren(...nodes) { this.children = nodes; },
    classList: {add() {}},
  };
}

function harness(fetchRecord) {
  const elements = new Map();
  const $ = id => {
    if (!elements.has(id)) elements.set(id, element());
    return elements.get(id);
  };
  const ctx = {document: {createElement: element, addEventListener() {}}, $, URLSearchParams};
  vm.runInNewContext(source("aspire-timeline.js"), ctx);
  const api = async route => {
    const [endpoint, params] = route.split("?");
    assert.equal(endpoint, "/api/aspire/real/run");
    return fetchRecord(new URLSearchParams(params).get("id"));
  };
  const timeline = ctx.createAspireTimeline({api, collectionStages: {}, realRunsSelect: {}});
  function text(node) { return [node.textContent, ...node.children.map(text)].join(" "); }
  return {timeline, $, content: () => text($("aspire-real-timeline"))};
}

test("时间线先于 ASPIRE 入口加载，既有的复用和历史入口保持可用", () => {
  const page = source("index.html");
  const main = source("aspire.js");
  assert.match(page, /src="\/aspire-timeline\.js" defer[\s\S]+src="\/aspire\.js" defer/);
  assert.match(main, /window\.openAspireRecords\s*=/);
  assert.match(main, /window\.fillAspireTask\s*=/);
});

test("未通过的策略即使有重试次数也不会显示通过，缺少方案时不推断成功", async () => {
  const {timeline, content} = harness(id => ({
    run_id: id, task_prompt: "示例", dry_run: true, rounds_executed: 1,
    rounds: [{round: 1, policy_code: "示例策略", compile_retries: 2,
      plan_rejected: id === "rejected" ? "示例错误" : "",
      plan_summary: id === "ok" ? {step_count: 9} : null}],
  }));
  await timeline.load("rejected");
  assert.match(content(), /方案未通过 · 重试 2 次/);
  assert.doesNotMatch(content(), /次后通过|已生成方案/);
  await timeline.load("empty");
  assert.match(content(), /未记录编译结果/);
  await timeline.load("ok");
  assert.match(content(), /已生成方案/);
  assert.match(content(), /总步数.*9/);
});

test("迟到的旧记录不能覆盖新选择，切至空列表后清空复用来源", async () => {
  let release;
  const blocked = new Promise(resolve => { release = resolve; });
  const {timeline, $} = harness(id => id === "old" ? blocked : {run_id: id, task_prompt: "新选择"});
  const old = timeline.load("old");
  await timeline.load("current");
  release({run_id: "old", task_prompt: "旧选择"});
  await old;
  assert.equal(timeline.selected.run_id, "current");
  assert.match($("aspire-real-run-meta").textContent, /新选择/);
  assert.equal($("aspire-reuse-task").disabled, false);
  await timeline.load("");
  assert.equal(timeline.selected, null);
  assert.equal($("aspire-reuse-task").disabled, true);
});
