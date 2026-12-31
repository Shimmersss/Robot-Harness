/* 只在本机隔离的 Chrome 实例里加载离线报告。 */
const {chromium}=require("playwright-core")
const {pathToFileURL}=require('node:url')
const path=require('node:path')
const assert=require('node:assert/strict')
const fs=require('node:fs')
const folder=path.resolve(process.argv[2])
async function main(){
 const browser=await chromium.launch({channel:'chrome',headless:true,args:['--disable-background-networking','--no-proxy-server']})
 try{
  const errors=[]
  const page=await browser.newPage()
  page.on('pageerror',e=>errors.push(String(e)))
  page.on('requestfailed',r=>errors.push('资源缺失 '+r.url().split('/').pop()))
  await page.route(/^https?:/,r=>r.abort())
  await page.goto(pathToFileURL(path.join(folder,'report.html')).href)
  for(const [width,height] of [[1360,960],[390,844]]){
    await page.setViewportSize({width,height})
    await page.reload()
    await page.evaluate(()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done))))
    const size=await page.evaluate(async()=>{
      await document.fonts.ready
      await Promise.all([...document.images].map(x=>x.decode()))
      return {doc:document.documentElement.scrollWidth,sections:document.querySelectorAll('section').length,
        tables:document.querySelectorAll('table').length,interactive:!!document.querySelector('#explorer')}
    })
    console.log(width,size)
    assert.equal(size.doc,width)
    assert.equal(size.sections,12)
    const ref=page.locator('#reference')
    if(await page.locator('.origins').count()){
      await page.locator('#profiles summary').click()
      const matrix=await page.locator('#profiles details tbody tr').evaluateAll(rows=>rows.map(r=>Array.from(r.cells,c=>c.textContent)))
      assert.deepEqual(matrix.map(row=>Number(row[1])),[256,512,256])
      for(const [j,row] of matrix.entries()){
        for(const i of [2,3]){
          const vals=row[i].split(' / ').map(Number)
          assert.equal(vals.reduce((a,b)=>a+b,0),Number(row[1]))
          assert.equal(vals[0],Number(await page.locator('.origin-line').nth(i-2).locator('span').nth(j).textContent()))
        }
      }
      assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth),width)
      await page.locator('#profiles summary').click()
    }
    if(await page.locator('.pairrow').count()){
      assert.equal(await page.locator('.pairrow a').count(),14)
      assert.equal(await page.locator('.pairrow .gain').count(),6)
      assert.equal(await page.locator('.pairrow .loss').count(),1)
    }
    if(await ref.count() && await page.locator('#reference option[value=ppo_lora]').count()){
      await ref.selectOption('ppo_head')
      const cell=page.locator('.casemap [data-name=ppo_lora] a[data-g=fresh][data-i="43"]')
      assert.match(await cell.getAttribute('href'),/a=ppo_head&b=ppo_lora&g=fresh&i=43/)
      assert.equal(await cell.textContent(),'—')
      assert.equal(await page.locator('.casemap .ref a[href]').count(),0)
      await ref.selectOption('full')
    }
    await page.locator('#unit [value=rate]').click()
    const cells=page.locator('td .cell[data-n]')
    if(await cells.count()){
      assert.match(await cells.first().innerText(),/%/)
      await page.locator('#unit [value=diff]').click()
      assert.match(await page.locator('#uhelp').innerText(),/百分点/)
    }
    await page.locator('#unit [value=n]').click()
    if(size.interactive){
      await page.selectOption('#cond','fresh')
      await page.selectOption('#metric','released')
      await page.locator('#ids button').last().click()
      await page.locator('#moment').evaluate(el=>{el.value=el.max;el.dispatchEvent(new Event('input'))})
      assert.equal(await page.locator('#ids button.active').count(),1)
      assert.match(await page.locator('#inspect').innerText(),/初态 49/)
      const link=page.locator('#watchpair:visible')
      if(await link.count()) assert.match(await link.getAttribute('href'),/g=fresh&i=49&key=released/)
      await page.evaluate(async()=>Promise.all(Array.from(document.images,i=>i.decode())))
    }
    if(process.argv.includes('--preview')){
      await page.evaluate(()=>window.scrollTo({top:0,behavior:'instant'}))
      await page.evaluate(()=>new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done))))
      await page.screenshot({path:path.join(folder,'staging','screen-'+width+'.png')})
    }
  }
  await page.setViewportSize({width:1250,height:950})
  await page.emulateMedia({media:'print'})
  if(process.argv.includes('--pdf')){
    const file=path.join(folder,'report.pdf')
    await page.pdf({path:file,preferCSSPageSize:true,printBackground:true,displayHeaderFooter:true,
       headerTemplate:'<span></span>',footerTemplate:'<div style="width:100%;padding:0 15mm;font:9px Arial;color:#5c7773;display:flex;justify-content:space-between"><span>LIBERO　 /　 SmolVLA　 ·　 Google Colab</span><span><span class="pageNumber"></span>　/　<span class="totalPages"></span></span></div>'})
    console.log('PDF',fs.statSync(file).size)
    if(process.argv.includes('--book')){
      const staging=path.join(folder,'staging')
      await page.setViewportSize({width:794,height:1123})
      await page.goto(pathToFileURL(path.join(staging,'front.html')).href)
      const cover=await page.evaluate(async()=>{
        await document.fonts.ready
        await Promise.all([...document.images].map(i=>i.decode()))
        return {end:document.querySelector('footer').getBoundingClientRect().bottom,
          links:[...document.querySelectorAll('[data-page]')].map(n=>{
            const r=n.getBoundingClientRect()
            return [+n.dataset.page,r.x,r.y,r.width,r.height]
          })}
      })
      console.log('导读页底边', Math.round(cover.end))
      assert.ok(cover.end<1100)
      fs.writeFileSync(path.join(staging,'front.json'),JSON.stringify(cover.links))
      await page.pdf({path:path.join(staging,'front.pdf'),preferCSSPageSize:true,printBackground:true})
    }
  }
  assert.deepEqual(errors,[])
 } finally{await browser.close()}
}
main().catch(e=>{console.error(e);process.exitCode=1})
