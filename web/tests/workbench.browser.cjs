// 用已安装的 Chrome 跑端到端检查。每组独立启动只读预览，只允许浏览器访问该随机端口。
const assert = require("node:assert/strict");
const {test} = require("node:test");
const path = require("node:path");
const {spawn} = require("node:child_process");
const {once} = require("node:events");
const {chromium} = require("playwright-core");

async function setup(t, mode) {
  const server = spawn(process.env.PYTHON || "python3", [
    "-B", path.join(__dirname, "..", "preview_ui.py"), "--mode", mode, "--port", "0",
  ], {stdio: ["ignore", "pipe", "inherit"]});
  t.after(() => server.kill());
  const [chunk] = await Promise.race([
    once(server.stdout, "data"),
    once(server, "exit").then(() => { throw new Error("隔离预览未能启动"); }),
  ]);
  const url = String(chunk).match(/http:\/\/127\.0\.0\.1:\d+\//)?.[0];
  assert.ok(url);
  const browser = await chromium.launch({
    ...(process.env.CHROME_PATH ? {executablePath: process.env.CHROME_PATH} : {channel: "chrome"}),
    args: ["--no-proxy-server", "--disable-background-networking", "--enable-unsafe-swiftshader"],
  });
  t.after(() => browser.close());
  const page = await browser.newPage({viewport: {width: 1440, height: 960}, colorScheme: "light"});
  page.setDefaultTimeout(8000);
  const errors = [];
  page.on("pageerror", err => errors.push(err.message));
  page.on("response", r => { if (r.status() >= 400 && !r.url().endsWith("/kuavo-4-pro.png")) errors.push(r.url().slice(url.length)); });
  await page.route("**/*", route => {
    const request = route.request();
    if (request.method() === "GET" && request.url().startsWith(url)) return route.continue();
    errors.push("出现非预览请求");
    return route.abort();
  });
  t.after(() => assert.deepEqual(errors, []));
  await page.goto(url + "#overview");
  await page.waitForSelector("#preview-flag");
  await page.waitForSelector("#overview .pose-stage[data-active]");
  await page.waitForSelector("#flow-track button");
  return page;
}
async function checkWidth(page) {
  const width = await page.evaluate(() => [innerWidth, document.documentElement.scrollWidth]);
  assert.equal(width[0], width[1], "页面横向溢出 " + page.url().split("#").pop() + " " + width);
}
async function jump(page, query) {
  await page.keyboard.press("Control+k");
  await page.fill("#switch-query", query);
  await page.press("#switch-query", "Enter");
  await page.waitForSelector("#switch-dialog", {state: "hidden"});
}

test("首页外观、任务草稿、流程和本机项目跳转", async t => {
  const page = await setup(t, "sample");
  await page.waitForSelector("#recent-list button");
  assert.equal(await page.textContent("#episode-count"), "4");
  assert.match(await page.textContent("#review-total"), /3 \/ 4/);
  assert.equal(await page.locator("#overview [data-live]").count(), 0);
  await page.click("#overview [data-pose-view=full]");
  assert.equal(await page.getAttribute("#overview [data-pose-view=full]", "aria-pressed"), "true");
  await page.click("#overview [data-pose-view=reset]");
  assert.equal(await page.getAttribute("#overview [data-pose-view=full]", "aria-pressed"), "false");
  await page.click("#nav-collapse");
  await page.click("#appearance-toggle");
  await page.click("[data-mode=dark]");
  await page.click("[data-example]:first-child");
  const task = await page.inputValue("#quick-prompt");
  assert.match(task, /泡棉方块/);
  await page.reload();
  await page.waitForSelector("html[data-theme=dark][data-rail=true]");
  assert.equal(await page.inputValue("#quick-prompt"), task);
  await page.press("#quick-prompt", "Control+Enter");
  await page.waitForSelector("#aspire");
  assert.equal(await page.inputValue("#aspire-task-prompt"), task);
  await page.click("#tab-overview");
  await page.click("#flow-toggle");
  assert.equal(await page.locator("#flow li").count(), 9);
  await page.click("#flow-track li:first-child button");
  assert.match(await page.textContent("#flow-status"), /连接机器人/);
  await page.click("#flow-toggle");
  await page.click("#review-next");
  await page.waitForSelector("#recording-title");
  assert.match(await page.textContent("#recording-title"), /04/);
  await jump(page, "foam_box_02");
  await page.waitForFunction(() => document.getElementById("recording-title").textContent.endsWith("02"));
  await jump(page, "cloth_fold_v3");
  await page.waitForSelector("#datasets");
  assert.equal(await page.inputValue("#ds-search"), "cloth_fold_v3");
  await jump(page, "example_01");
  await page.waitForSelector("#detail");
  assert.equal(await page.inputValue("#job-source"), "local");
  await page.click("#tab-overview");
  await page.click("[data-local-jobs=running]");
  assert.equal(await page.inputValue("#job-filter"), "running");
  await page.click("#tab-overview");
  await page.click("[data-recent=jobs]");
  await page.click("#recent-list button");
  await page.waitForSelector("#detail");
  assert.equal(await page.inputValue("#job-filter"), "all");
  await page.click("#switch-open");
  await page.press("#switch-query", "ArrowDown");
  assert.equal(await page.getAttribute("#switch-query", "aria-activedescendant"), "switch-result-1");
  await page.press("#switch-query", "Escape");
  assert.equal(await page.evaluate(() => document.activeElement.id), "switch-open");
  await page.click("#appearance-toggle");
  await page.click("[data-mode=system]");
  await page.waitForSelector("html[data-theme=light]");
  await page.emulateMedia({colorScheme: "dark"});
  await page.waitForSelector("html[data-theme=dark]");
});

test("设备离线时仍能查看参考模型，十个页面适配手机与桌面", async t => {
  const page = await setup(t, "offline");
  await page.waitForFunction(() => document.querySelector("#overview .pose-status").textContent.includes("参考姿态"));
  const tabs = await page.locator("#workspace-nav [data-tab]").evaluateAll(nodes => nodes.map(n => n.dataset.tab));
  assert.equal(tabs.length, 10);
  for (const width of [320, 390, 768, 1160, 1440]) {
    await page.setViewportSize({width, height: 860});
    await page.emulateMedia({colorScheme: width % 3 === 0 ? "dark" : "light"});
    for (const tab of tabs) {
      if (width <= 720) await page.click("#nav-open");
      await page.click("#tab-" + tab);
      await page.waitForSelector("#" + tab);
      await page.evaluate(() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done))));
      await checkWidth(page);
    }
  }
});

test("空库、窄屏侧栏、输入无匹配项和焦点恢复", async t => {
  const page = await setup(t, "empty");
  await page.setViewportSize({width: 360, height: 800});
  await page.waitForFunction(() => document.getElementById("episode-count").textContent === "0");
  assert.equal(await page.isVisible("#review-next"), false);
  await page.click("#nav-open");
  assert.equal(await page.locator(".workspace").evaluate(n => n.inert), true);
  await page.keyboard.press("Escape");
  assert.equal(await page.evaluate(() => document.activeElement.id), "nav-open");
  await page.click("#switch-open");
  await page.fill("#switch-query", "未匹配的名称");
  await page.press("#switch-query", "Enter");
  assert.equal(await page.isVisible("#switch-dialog"), true);
  assert.equal(await page.locator("#switch-list [role=option]").count(), 0);
  await page.press("#switch-query", "Escape");
  await checkWidth(page);
});

test("相机通道、节点库、回放波形、显存和实验曲线均可交互", async t => {
  const page = await setup(t, "sample");
  await page.click('[data-camera-target="wrist_cam_r"]');
  await page.click('[data-camera="wrist_cam_r"] .camera-enlarge');
  assert.equal(await page.textContent("#live-camera-count"), "1 / 3");
  assert.match(await page.textContent("#live-enlarged-title"), /左腕/);
  await page.waitForSelector("#live-enlarged-frame canvas");
  await page.click("#live-enlarged-close");
  await page.click("#camera-all-off");
  await page.click("#tab-workflow");
  await page.waitForSelector("#wf-nodes-layer > div");
  await page.fill("#wf-search", "不会存在的节点名");
  await page.waitForSelector("#wf-no-match");
  await page.fill("#wf-search", "SAM2");
  await page.waitForSelector("#wf-palette-list button");
  await page.click("#wf-palette-toggle");
  assert.equal(await page.getAttribute("#wf-palette-toggle", "aria-expanded"), "false");
  await page.click("#wf-zoom-fit");
  await page.click("#tab-recordings");
  await page.waitForFunction(() => document.getElementById("recording-position").max === "89");
  await page.click("#recording-position");
  const frame = Number(await page.inputValue("#recording-position"));
  assert.ok(frame > 35 && frame < 55);
  await page.click("#tab-train");
  await page.waitForSelector("#training-memory progress");
  assert.equal(await page.textContent("#training-memory strong"), "25%");
  await jump(page, "example_01");
  await page.waitForSelector("#chart svg");
  await page.press("#chart", "Home");
  const initial = await page.textContent("#loss-readout");
  await page.press("#chart", "End");
  assert.notEqual(await page.textContent("#loss-readout"), initial);
  await page.click("#tab-experiments");
  await page.waitForSelector("#xp-plot");
  assert.equal(await page.locator(".xp-marker").count(), 3);
  const first = page.locator(".xp-marker").first();
  const id = await first.getAttribute("data-checkpoint");
  await first.click();
  assert.equal(await page.inputValue("#xp-report"), id);
  await page.waitForSelector("#xp-plot");
  await page.press("#xp-plot", "End");
  assert.equal(await page.inputValue("#xp-scrub"), "89");
  await page.press("#xp-plot", "ArrowLeft");
  assert.equal(await page.inputValue("#xp-scrub"), "88");
  await page.click('[data-average="true"]');
  assert.equal(await page.getAttribute('[data-average="true"]', "aria-pressed"), "true");
});
