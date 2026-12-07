// 在独立 Chrome 配置目录内操作正常网页。只通过页面控件录入和读取业务数据。
const {spawn} = require('node:child_process');
const fs = require('node:fs');
const path = require('node:path');
const {setTimeout: delay} = require('node:timers/promises');
const [chrome, folder, port, stage, opening, ship, today] = process.argv.slice(2);
const root = 'http://127.0.0.1:' + port;
const profile = path.join(folder, 'chrome-' + stage);

async function flow(stage, opening, ship, today) {
  const $ = (s) => document.querySelector(s);
  async function until(check, message) {
    const end = Date.now() + 6500;
    while (Date.now() < end) {
      if (check()) return;
      await new Promise(r => setTimeout(r, 30));
    }
    throw new Error(message + '\n' + document.body.innerText);
  }
  function check(value, message) {if (!value) throw new Error(message + '\n' + document.body.innerText);}
  function fill(name, value, scope='main', index=0) {
    const input=document.querySelectorAll(scope+' [name="'+name+'"]')[index];
    check(input,'缺少控件 '+name);
    input.value=String(value);
    input.dispatchEvent(new Event('input',{bubbles:true}));
    input.dispatchEvent(new Event('change',{bubbles:true}));
  }
  async function nav(id, title) {
    $('nav a[href="#'+id+'"]').click();
    await until(()=>$('h1')?.textContent===title,'未打开 '+title);
  }
  function click(scope,text) {
    const button=[...document.querySelectorAll(scope+' button')].find(b=>b.textContent.trim()===text);
    check(button,'缺少按钮 '+text); button.click();
  }
  async function save() {
    click('#editor','保存');
    await until(()=>!$('#editor').open,'资料未保存');
  }
  async function post(label) {
    click('main',label);
    await until(()=>$('#confirm').open,'未出现确认预览');
    click('#confirm','确认入账');
    await until(()=>!$('#confirm').open,'未能入账');
  }
  async function report(from,to) {
    const previous=$('#report');
    fill('from',from);fill('to',to);
    click('main','查询');
    await until(()=>$('#report')!==previous && $('#report .kpi'),'报表未显示');
  }
  function kpi(label) {
    return [...document.querySelectorAll('.kpi')].find(x=>x.querySelector('span').textContent===label)?.querySelector('strong').textContent;
  }
  function dimensions(el) { return el.offsetWidth+'×'+el.offsetHeight; }
  if (stage==='legacy') {
    await until(()=>$('nav a[href="#return"]'),'未载入导航');
    await nav('return','退货退款');
    const old=$('main [data-doc]');
    check(old?.textContent.includes('退货销毁'),'未列出待补退款旧单');
    const number=old.dataset.doc;
    old.click();
    fill('date',today,'#old-refund');fill('refund','1.25','#old-refund');
    click('#old-refund','核对退款');click('#confirm','确认入账');
    await until(()=>!$('#details').open && !$('main [data-doc]'),'补录后旧单仍待处理');
    await nav('journal','单据明细');
    $('main [data-doc="'+number+'"]').click();
    check($('#details').textContent.includes('¥1.25') && !$('#old-refund'),'原单未关联实退金额');
    return;
  }
  if (stage==='entry') {
    await until(()=>$('h1')?.textContent==='开账','空库未显示开账');
    const standard=dimensions($('[name=mode]'));
    fill('date',opening);fill('qty',180);fill('mode','average');fill('cost','0.40');
    for (const [i,name,balance] of [[1,'甲店',120],[2,'乙店',40]]) {
      click('main','新增超市');fill('name',name,'#editor');fill('days',i===1?'15,31':'31','#editor');
      check(dimensions($('#editor select'))===standard,'弹窗的结算选择框尺寸不一致');
      await save();fill('balance_'+i,balance);
    }
    check($('#entry-preview').textContent.includes('¥160.00'),'期初欠款预览有误');
    await post('核对开账');
    await until(()=>$('h1')?.textContent==='经营概览','开账后未进入经营概览');
    await nav('catalog','基础资料');
    for (const [size,price] of [[10,10],[20,18],[30,27],[24,22]]) {
      click('main','新增包装');fill('name',size+'枚装','#editor');fill('size',size,'#editor');fill('price',price,'#editor');await save();
    }
    await nav('purchase','采购入库');
    fill('date',ship);fill('boxes',1);fill('box_price',234);fill('freight',18);
    await post('核对采购单');
    await nav('delivery','送货出库');
    check([...document.querySelectorAll('main select')].every(el=>dimensions(el)===standard),'包装和超市选择框尺寸不一致');
    check($('[name=pack_id]').options.length===5,'四种包装未全部可选');
    fill('date',ship);fill('store_id',1);fill('pack_id',2);fill('count',2);
    click('main','添加包装行');fill('pack_id',1,'main',1);
    click('main','添加包装行');fill('pack_id',3,'main',2);fill('freight',5);
    check($('#entry-preview').textContent.includes('¥48.00') && $('#entry-preview').textContent.includes('80 枚'),'混装成本预览有误');
    await post('核对送货单');
    await nav('return','退货退款');
    const sizes=[...document.querySelectorAll('#entry-form select')].map(dimensions);
    check(sizes.length===3 && sizes.every(size=>size===standard),'退货选择框尺寸不一致 '+JSON.stringify(sizes));
    fill('source_mode','history');
    check(!$('[name=refund]').checkValidity(),'历史来源允许漏填实退金额');
    fill('source_mode','line');
    fill('date',today);fill('store_id',1);fill('origin','2:0');fill('qty',20);
    check($('#entry-preview').textContent.includes('¥18.00'),'未带出原单退款金额');
    fill('refund','16.80');
    check($('#entry-preview .preview-total strong').textContent==='¥16.80','无法改填实退金额');
    fill('refund','');
    await post('核对退货退款单');
    await nav('payment','登记收款');
    fill('date',today);fill('store_id',1);fill('amount',50);await post('核对收款单');
  }
  if ($('h1')?.textContent!=='经营概览') {
    await until(()=>$('nav a[href="#overview"]'),'未载入已开账的导航');
    await nav('overview','经营概览');
  }
  await until(()=>$('#report .kpi'),'未显示经营概览');
  await report(opening,today);
  check(kpi('全仓结存')==='460' && kpi('库存价值')==='¥276.00','库存不符');
  check(kpi('门店欠款合计')==='¥183.00' && kpi('期间配送后利润')==='¥2.00','欠款或利润不符');
  const row=[...document.querySelectorAll('#report tr')].find(r=>r.cells[0].textContent==='甲店');
  check(row && [...row.cells].map(c=>c.textContent).join('|')==='甲店|¥143.00|¥73.00|¥48.00|¥5.00|¥18.00|¥2.00|¥50.00|20','门店汇总不符');
  if (stage==='restart') {
    // Another window confirms a receipt after this page has loaded.
    const nativeFetch = window.fetch.bind(window);
    const receipt = await nativeFetch('/api/payment',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({store_id:2,date:today,amount:'1.11',token:crypto.randomUUID()})});
    const receiptId=(await receipt.json()).id;
    await report(opening,today);
    check($('#report').querySelector('[data-doc="'+receiptId+'"]'),'来源明细缺少另一窗口刚确认的收款');
    await nav('payment','登记收款');
    const RealDate = Date;
    const simulatedDay = new RealDate(today+'T12:00:00');
    window.Date = class extends RealDate {
      constructor(...args) { super(...(args.length ? args : [simulatedDay.getTime()])); }
    };
    try {
      simulatedDay.setDate(simulatedDay.getDate()+1);
      window.dispatchEvent(new Event('focus'));
      const dateInput=$('main input[name=date]');
      check(dateInput.value>today && dateInput.max===dateInput.value,'隔夜后默认业务日未更新');
      fill('date',ship);
      simulatedDay.setDate(simulatedDay.getDate()+1);
      window.dispatchEvent(new Event('focus'));
      check(dateInput.value===ship,'手工补录日被覆盖');
    } finally {
      window.Date = RealDate;
      window.dispatchEvent(new Event('focus'));
    }
    fill('date',today);fill('store_id',2);fill('amount','1.23');
    // The original write reaches SQLite, but its acknowledgement does not reach the page.
    click('main','核对收款单');
    window.fetch=async function(url, config) {
      const response=await nativeFetch(url,config);
      if(String(url).endsWith('/api/payment') && config?.method==='POST') {
        window.fetch=nativeFetch;
        throw Error('模拟回执丢失');
      }
      return response;
    };
    click('#confirm','确认入账');
    await until(()=>$('#confirm .error').textContent.includes('回执'),'未捕获回执丢失');
    click('#confirm','返回修改');
    fill('amount','1.230');
    await post('核对收款单');
    await until(()=>$('#details').open && $('#details').textContent.includes('¥1.23'),'未提供上次入账的原单');
    $('#details .dialog-x').click();
    const latest=await(await nativeFetch('/api/state')).json();
    check(latest.docs.filter(d=>d.kind==='payment' && d.store_id===2 && d.amount===123).length===1,'重试后重复收款');
    await nav('overview','经营概览');
    await report(opening,today);
    return;
  }
  await report(opening,opening);
  check(kpi('全仓结存')==='180' && kpi('门店欠款合计')==='¥160.00','期初数据不符');
  await report(opening,ship);
  check(kpi('全仓结存')==='180' && kpi('期间配送后利润')==='¥20.00' && kpi('门店欠款合计')==='¥233.00','跨月补录归期错误');
  await nav('statement','门店对账');
  fill('store',1);fill('day',today);
  click('main','查询账期');
  await until(()=>kpi('期末往来')==='¥143.00','期末应收不符');
  check($('#statement-result').innerText.includes('¥18.00'),'对账单缺少本期退款');
  await nav('journal','单据明细');
  click('main','送货出库 #2');
  check($('#details').innerText.includes(ship) && $('#details').innerText.includes(today) && $('#details').innerText.includes('¥48.00'),'历史单据有误');
}

async function checkCompactNavigation(call) {
  await call('Emulation.setDeviceMetricsOverride',{width:375,height:812,deviceScaleFactor:1,mobile:true});
  await call('Emulation.setEmulatedMedia',{features:[{name:'prefers-color-scheme',value:'dark'}]});
  const evaluate = async expression => {
    const response = await call('Runtime.evaluate',{expression,returnByValue:true});
    if (response.exceptionDetails) throw Error(response.exceptionDetails.text);
    return response.result.value;
  };
  const toggle = "document.querySelector('#nav-toggle')";
  if (!await evaluate(toggle + ".offsetWidth > 0 && document.documentElement.scrollWidth <= innerWidth")) {
    throw Error('窄屏导航不可见或页面横向溢出');
  }
  await evaluate(toggle + '.focus()');
  async function key(name, code) {
    for (const type of ['keyDown','keyUp']) {
      const text = type === 'keyDown' && name === 'Enter' ? '\r' : undefined;
      await call('Input.dispatchKeyEvent',{type,key:name,code:name,text,windowsVirtualKeyCode:code});
    }
  }
  await key('Enter',13);
  if (!await evaluate("document.querySelector('#nav a').offsetWidth > 0")) throw Error('键盘未能展开导航');
  await key('Escape',27);
  if (!await evaluate("document.activeElement === " + toggle + " && !document.querySelector('#nav a').offsetWidth")) {
    throw Error('收起导航后焦点错误');
  }
  if (!await evaluate("getComputedStyle(document.documentElement).colorScheme === 'dark'")) throw Error('未跟随系统深色外观');
  for (const width of [320,375,900,1100]) {
    await call('Emulation.setDeviceMetricsOverride',{width,height:812,deviceScaleFactor:1,mobile:true});
    let standard;
    for (const page of ['return','delivery','journal','overview']) {
      await evaluate('location.hash='+JSON.stringify(page));
      let count=0;
      for (let i=0;i<100 && !count;i++) {
        count=await evaluate('document.querySelectorAll("main[data-page='+page+'] select").length');
        if (!count) await delay(30);
      }
      if (!count) throw Error('未加载页面 '+page);
      if (page==='return') await evaluate(`{const store=document.querySelector('[name=store_id]');store.value='1';
        store.dispatchEvent(new Event('change',{bubbles:true}));
        document.querySelector('[name=origin]').selectedIndex=1;}`);
      const sizes=await evaluate("Array.from(document.querySelectorAll('main select'),e=>[e.offsetWidth,e.offsetHeight].join('×'))");
      standard??=sizes[0];
      if (sizes.some(size=>size!==standard) || !await evaluate('document.documentElement.scrollWidth<=innerWidth')) {
        throw Error(width+'px '+page+' 选择框尺寸或页面宽度异常 '+sizes);
      }
    }
  }
  await call('Emulation.setDeviceMetricsOverride',{width:375,height:812,deviceScaleFactor:1,mobile:true});
}

async function run() {
  const child = spawn(chrome, ['--headless=new','--disable-gpu','--disable-background-networking','--no-first-run',
    '--no-default-browser-check','--remote-debugging-port=0','--window-size=1420,1000','--user-data-dir='+profile,root],{stdio:'ignore'});
  let socket;
  try {
    const active=path.join(profile,'DevToolsActivePort');
    for(let i=0;!fs.existsSync(active)&&i<150;i++) {
      if(child.exitCode!==null) throw Error('Chrome 启动失败 '+child.exitCode);
      await delay(80);
    }
    const port=fs.readFileSync(active,'utf8').split('\n')[0];
    let target;
    for(let i=0;!target&&i<100;i++) {
      const pages=await(await fetch('http://127.0.0.1:'+port+'/json/list')).json();
      target=pages.find(t=>t.type==='page' && t.url.startsWith(root)); if(!target)await delay(50);
    }
    if(!target)throw Error('无法连接验收页面');
    socket=new WebSocket(target.webSocketDebuggerUrl);
    await new Promise((resolve,reject)=>{socket.onopen=resolve;socket.onerror=reject;});
    let sequence=0;
    const pending=new Map();
    socket.onmessage=e=>{const m=JSON.parse(e.data);const reply=pending.get(m.id);if(reply){pending.delete(m.id);m.error?reply.reject(Error(m.error.message)):reply.resolve(m.result);}};
    function call(method,params) {
      const id=++sequence;
      return new Promise((resolve,reject)=>{pending.set(id,{resolve,reject});socket.send(JSON.stringify({id,method,params}));});
    }
    async function evaluate(expression) {
      const r=await call('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true});
      if(r.exceptionDetails)throw Error(r.exceptionDetails.exception?.description || r.exceptionDetails.text);
      return r.result.value;
    }
    async function waitFor(expression, message) {
      for(let i=0;i<120;i++) { if(await evaluate(expression))return; await delay(50); }
      throw Error(message);
    }
    const onlyLogin="!!document.querySelector('#login-form') && !document.querySelector('#nav a,.kpi') && !document.querySelector('aside').offsetWidth && !document.querySelector('header').offsetWidth";
    await waitFor(onlyLogin,'未登录时未呈现纯登录页');
    for(const width of [320,375]) {
      await call('Emulation.setDeviceMetricsOverride',{width,height:812,deviceScaleFactor:1,mobile:true});
      if(!await evaluate('document.documentElement.scrollWidth<=innerWidth'))throw Error('登录页横向溢出 '+width);
    }
    await call('Emulation.clearDeviceMetricsOverride');
    async function login(password) {
      await evaluate(`{const f=document.querySelector('#login-form'); f.elements.username.value='clerk'; f.elements.password.value=${JSON.stringify(password)}; f.requestSubmit()}`);
      await waitFor("!!document.querySelector('nav a')",'登录后未显示台账');
    }
    await login('browser-test-password');
    await call('Emulation.setEmulatedMedia',{features:[{name:'prefers-color-scheme',value:'light'}]});
    async function capture(suffix) {
      const file = process.env.EGG_BROWSER_SCREENSHOT;
      if (!file) return;
      await call('Runtime.evaluate',{expression:`new Promise(resolve => {
        const notice = document.querySelector('#notice');
        if (!notice.textContent) return resolve();
        const watch = new MutationObserver(() => {
          if (!notice.textContent) { watch.disconnect(); resolve(); }
        });
        watch.observe(notice,{childList:true});
      })`,awaitPromise:true});
      const shot = await call('Page.captureScreenshot',{format:'png'});
      const output = suffix ? path.join(path.dirname(file),path.parse(file).name + '-' + suffix + '.png') : file;
      fs.writeFileSync(output,Buffer.from(shot.data,'base64'));
    }
    if (stage === 'entry') await capture('opening');
    const args=[stage,opening,ship,today].map(JSON.stringify).join(',');
    const result=await call('Runtime.evaluate',{expression:'('+flow.toString()+')('+args+')',awaitPromise:true,returnByValue:true});
    if(result.exceptionDetails)throw Error(result.exceptionDetails.exception?.description||result.exceptionDetails.text);
    if (stage === 'restart') {
      await capture('');
      await checkCompactNavigation(call);
      await capture('mobile-dark');
    }
    if(stage==='legacy') {
      const downloads=path.join(folder,'downloads'); fs.mkdirSync(downloads);
      await call('Browser.setDownloadBehavior',{behavior:'allow',downloadPath:downloads});
      await evaluate("document.querySelector('#download-backup').click()");
      let file;
      for(let i=0;i<120&&!file;i++){ file=fs.readdirSync(downloads).find(n=>n.endsWith('.sqlite3')); if(!file) await delay(50); }
      if(!file || fs.readFileSync(path.join(downloads,file)).toString('ascii',0,15)!=='SQLite format 3')throw Error('备份按钮未下载 SQLite 文件');
      await evaluate(`{document.querySelector('#change-password').click(); const f=document.querySelector('#password-form'); f.elements.current_password.value='browser-test-password'; f.elements.new_password.value='new-browser-password'; f.requestSubmit()}`);
      await waitFor("!document.querySelector('#password-dialog').open",'改密未完成');
      await evaluate("document.querySelector('#logout').click()");
      await waitFor(onlyLogin,'退出后仍显示台账');
      await login('new-browser-password');
      // 留住一份有效会话下读取的真实快照，等 401 清屏后才交还给页面。
      await evaluate(`new Promise(ready=>{const original=window.fetch; window.fetch=async (...args)=>{
        const response=await original(...args); window.fetch=original;
        await new Promise(release=>{window.releaseOldState=release; ready()}); return response;
      }; window.oldBoot=boot()})`);
      await evaluate(`fetch('/api/logout',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'}).then(()=>document.querySelector('#download-backup').click())`);
      await waitFor(onlyLogin + " && state == null && !document.querySelector('#detail-content').textContent",'下载返回 401 未清空内存或详情');
      await evaluate('window.releaseOldState(); window.oldBoot');
      if(!await evaluate(onlyLogin + ' && state == null'))throw Error('迟到的状态响应恢复了旧账本');
    }
  } finally {
    if(socket)socket.close();
    child.kill('SIGTERM');
    await Promise.race([new Promise(r=>child.once('exit',r)),delay(1500)]);
  }
}
run().catch(e=>{console.error(e);process.exitCode=1;});
