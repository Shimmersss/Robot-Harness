// 本地排版，浏览器不向第三方发送报告内容。
const { chromium } = require("playwright-core")
const fs = require("node:fs")
const path = require("node:path")
const assert = require("node:assert/strict")
const folder = process.argv[2]

async function printPaper() {
  const browser = await chromium.launch({channel:"chrome",headless:true})
  try {
    const page = await browser.newPage({viewport:{width:1260,height:1000},deviceScaleFactor:2.5})
    const errors = []
    page.on("pageerror", e=>errors.push(e.message))
    await page.route(/^https?:/, route=>route.abort())
    await page.emulateMedia({media:"print"})
    await page.setContent(fs.readFileSync(path.join(folder,"paper.html"),"utf8"), {waitUntil:"load"})
    await page.evaluate(async()=>{ await document.fonts.ready })
    const result = await page.evaluate(()=>{
      const rows = [...document.querySelectorAll("section")].map(s=>{
        const box=s.querySelector(".copy")
        const foot=s.querySelector("footer")
        const gap=()=>Math.floor(foot.getBoundingClientRect().top-box.getBoundingClientRect().bottom)
        return [s.id,gap(),box.scrollWidth-box.clientWidth,...[...s.querySelectorAll("table")].map(t=>t.scrollWidth-t.clientWidth)]
      })
      return {rows,figs:document.querySelectorAll("figure .graph").length, images:document.querySelectorAll("svg image").length}
    })
    console.log("页码、正文至页脚余量与横向溢出",JSON.stringify(result))
    assert.equal(result.rows.length,18)
    assert.equal(result.figs,13)
    assert.equal(result.images,12)
    if(process.argv.includes("--measure")) return
    for (const [id,gap,...extra] of result.rows) {
      assert(gap>=8 && extra.every(n=>n<=2),id+" 需要调整排版")
    }
    await page.pdf({path:path.join(folder,"paper.pdf"),preferCSSPageSize:true,printBackground:true,
                    displayHeaderFooter:false,outline:true,tagged:true})
    for(const fig of await page.locator("figure").all()) {
      const key=await fig.getAttribute("data-fig")
      await fig.locator(".graph").screenshot({path:path.join(folder,key+".png"),animations:"disabled"})
    }
    assert.deepEqual(errors,[])
  } finally {
    await browser.close()
  }
}
printPaper().catch(err=>{console.error(err);process.exitCode=1})
