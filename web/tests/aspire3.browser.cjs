// 使用真实本机 MuJoCo，在一次性目录验证从页面到物理回合、版本库和独立留出。
const assert = require("node:assert/strict");
const {test} = require("node:test");
const path = require("node:path");
const os = require("node:os");
const fs = require("node:fs/promises");
const {spawn} = require("node:child_process");
const {once} = require("node:events");
const {chromium} = require("playwright-core");

test("闭环对照、RGB-D 校验、版本回退、复用和策略进化", {timeout: 240000}, async t => {
  const project = path.join(__dirname, "../..");
  const dir = await fs.mkdtemp(path.join(os.tmpdir(), "aspire-web-test-"));
  const server = spawn(process.env.PYTHON || path.join(project, ".venv/bin/python"),
    ["-B", "-m", "web.aspire_lab", "--root", dir], {cwd: project, stdio: ["ignore", "pipe", "inherit"]});
  t.after(() => server.kill());
  const [chunk] = await Promise.race([
    once(server.stdout, "data"),
    once(server, "exit").then(() => { throw new Error("独立实验服务退出"); }),
  ]);
  const url = String(chunk).match(/http:\/\/127\.0\.0\.1:\d+\//)?.[0];
  assert.ok(url);
  const browser = await chromium.launch({
    ...(process.env.CHROME_PATH ? {executablePath: process.env.CHROME_PATH} : {channel: "chrome"}),
    args: ["--no-proxy-server", "--disable-background-networking", "--enable-unsafe-swiftshader"],
  });
  t.after(() => browser.close());
  const page = await browser.newPage({viewport: {width: 1440, height: 980}, colorScheme: "light"});
  const errors = [];
  page.on("pageerror", err => errors.push(err.message));
  page.on("response", r => { if (r.status() >= 400) errors.push(r.url()); });
  await page.route("**/*", route => {
    const target = route.request().url();
    if (target.startsWith(url) && (!target.includes("/api/") || target.includes("/api/aspire3/"))) return route.continue();
    errors.push("离线实验之外的请求");
    return route.abort();
  });
  page.setDefaultTimeout(9000);
  async function widths() {
    for (const width of [320, 390, 720, 950, 1440]) {
      await page.setViewportSize({width, height: 960});
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), width);
    }
  }
  async function complete() {
    await page.waitForSelector("#job-state:is([data-state=completed],[data-state=failed]), #error:not([hidden])",
      {timeout: 90000});
    assert.equal(await page.isVisible("#error"), false, await page.textContent("#error"));
    assert.equal(await page.textContent("#job-state"), "已完成", await page.textContent("#problem"));
    await page.waitForSelector("#trace-card:not([aria-busy]) #path svg");
    await page.waitForSelector("#open-skill");
  }
  async function start() {
    const response = page.waitForResponse(r => r.url().includes("/api/aspire3/start"));
    await page.click("#start");
    const job = await (await response).json();
    assert.ok(job.id, job.error);
    await page.waitForSelector(`#history [data-job="${job.id}"][aria-pressed=true]`);
    await page.waitForFunction(id => document.querySelector("#download").href.includes(id), job.id);
    return job;
  }
  await page.goto(url);
  await page.waitForSelector("#start:enabled");
  await widths();
  await page.selectOption("#arm", "left");
  assert.match(await page.textContent("#cost"), /2 个物理回合/);
  const one = await start();
  assert.equal(one.total, 2);
  await complete();
  await page.selectOption("#episodes", "pair_001_feedback");
  await page.waitForFunction(() => document.querySelector("#rgb").naturalWidth > 0);
  await page.click("#next");
  assert.equal(await page.inputValue("#scrub"), "1");
  assert.match(await page.textContent("#phase"), /修正/);
  await page.click("#prev");
  await page.click("#play");
  await page.waitForFunction(() => document.querySelector("#scrub").value > 0);
  await page.click("#play");
  await page.click("#events button:first-child");
  await page.click("#replay");
  await page.waitForSelector("#matched:not(:empty)");
  assert.match(await page.textContent("#matched"), /帧感知重算一致/);
  await page.click("#counterpart");
  assert.equal(await page.inputValue("#episodes"), "pair_001_baseline");
  await page.waitForSelector("#trace-card:not([aria-busy]) #counterpart");
  await page.click("#counterpart");
  assert.equal(await page.inputValue("#episodes"), "pair_001_feedback");
  await widths();

  await page.selectOption("#disturbance", "empty_grasp");
  await page.fill("#pair-seed", "43");
  await page.click("#tuning summary");
  await page.fill("[data-param=release_dx]", "2.5");
  const two = await start();
  assert.equal(two.initial_params.release_dx, .0025);
  await complete();
  await page.click("#open-skill");
  await page.waitForSelector("#diff table");
  assert.match(await page.textContent("#diff"), /不直接比较/);
  await page.emulateMedia({colorScheme: "dark"});
  await widths();
  await page.click("[data-version='1']");
  await page.getByText("回退并固定").click();
  await page.getByText("取消固定，跟随最新").waitFor();
  await page.click("#pin");
  await page.waitForSelector("[data-version='2'][aria-pressed=true]");
  await page.click("#use");
  assert.match(await page.inputValue("#seed-skill"), /\/2$/);
  await page.click("[data-mode-id=evolve]");
  for (const id of ["generations", "population", "train_cases", "holdout_cases"]) await page.fill("#" + id, "1");
  const three = await start();
  assert.equal(three.initial_source.version, 2);
  assert.equal(three.initial_params.release_dx, .0025);
  assert.equal(three.total, 4);
  await complete();
  assert.match(await page.textContent("#summary"), /优选 · 留出成功/);
  await page.selectOption("#episodes", "holdout_best_001");
  await page.waitForSelector("#trace-card:not([aria-busy]) #counterpart");
  await page.click("#counterpart");
  assert.equal(await page.inputValue("#episodes"), "holdout_baseline_001");
  await page.waitForSelector("#trace-card:not([aria-busy]) #path svg");
  assert.equal(await page.isVisible("#verify"), false);
  await widths();
  const report = JSON.parse(await fs.readFile(path.join(dir, "experiments", three.id, "summary.json"), "utf8"));
  assert.equal(report.comparison.holdout.pairs, 1);
  assert.deepEqual(errors, []);
  // 在一次性目录制造单回合证据损坏，回放应清空旧得分并允许切换和恢复。
  const file = path.join(dir, "experiments", three.id, "episodes", "holdout_best_001.json");
  const raw = await fs.readFile(file);
  await fs.writeFile(file, JSON.stringify({...JSON.parse(raw), fitness_score: 100}));
  await page.click("#counterpart");
  await page.waitForSelector("#trace-error");
  assert.match(await page.textContent("#trace-error"), /损坏/);
  assert.equal(await page.isVisible("#outcome"), false);
  assert.equal(errors.length, 1);
  assert.match(errors.pop(), /aspire3\/episode/);
  await fs.writeFile(file, raw);
  await page.click("#reload");
  await page.waitForSelector("#trace-card:not([aria-busy]) #outcome");
  await page.click("[data-page=library]");
  await page.fill("#search", "空抓");
  await page.click("[data-page=lab]");
  await page.waitForTimeout(350);
  assert.ok(await page.isVisible("#lab"));
  assert.deepEqual(errors, []);
  // 技能库损坏不影响历史实验展示。仅修改本测试一次性目录的副本。
  const db = path.join(dir, "memory", "skills.sqlite3");
  const before = await fs.readFile(db);
  await fs.writeFile(db, Buffer.alloc(150, 42));
  await page.reload();
  await page.waitForSelector("#error:not([hidden])");
  await page.waitForSelector("#trace-card:not([aria-busy]) #outcome");
  assert.equal(errors.length, 1);
  assert.match(errors.pop(), /aspire3\/skills/);
  await fs.writeFile(db, before);
  await page.click("#reload");
  await page.waitForFunction(() => document.querySelector("#seed-skill").options.length > 1);
  assert.deepEqual(errors, []);
  await fs.rm(dir, {recursive: true});
});
