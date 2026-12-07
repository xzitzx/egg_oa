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
  function catalogRow(name) {
    const row=[...document.querySelectorAll('main tbody tr')].find(r=>r.cells[0].textContent===name);
    check(row,'缺少资料行 '+name);
    return row;
  }
  function rowAction(name,action) {
    const button=[...catalogRow(name).querySelectorAll('button')].find(b=>b.textContent===action);
    check(button,'缺少操作 '+name+' '+action); button.click();
  }
  async function confirmAction(name,action) {
    rowAction(name,action);
    check($('#confirm').open,'资料变更缺少确认');
    click('#confirm','确认'+action);
    await until(()=>!$('#confirm').open,'资料操作未保存 '+action);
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
    await nav('catalog','基础资料');await confirmAction('苏果旗舰店','停用');
    await nav('return','退货退款');
    check(!$('main [data-doc]'),'停用门店仍出现在待补录退款列表');
    await nav('journal','单据明细');$('main [data-doc="'+number+'"]').click();
    check($('#details').textContent.includes('苏果旗舰店（已停用）') && !$('#old-refund'),'停用门店详情仍提供补录退款表单');
    $('#details .dialog-x').click();
    await nav('catalog','基础资料');await confirmAction('苏果旗舰店','重新启用');
    await nav('return','退货退款');$('main [data-doc="'+number+'"]').click();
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
    const fetchState=window.fetch.bind(window);
    window.fetch=async (...args)=>{
      const response=await fetchState(...args);
      if (args[0]!=='/api/state') return response;
      const previous=await response.json();delete previous.supports_delivery_prices;
      return Response.json(previous);
    };
    try {
      await boot();
      check(!$('main form') && $('main').innerText.includes('重新'),'旧服务仍允许新版表单录入');
    } finally { window.fetch=fetchState; }
    await boot();
    const standard=dimensions($('[name=mode]'));
    fill('date',opening);fill('qty',180);fill('mode','average');fill('cost','0.40');
    for (const [i,name,balance] of [[1,'甲店',120],[2,'乙店',40],[3,'停业旧店',88]]) {
      click('main','新增超市');fill('name',name,'#editor');fill('days',i===1?'15,31':'31','#editor');
      check(dimensions($('#editor select'))===standard,'弹窗的结算选择框尺寸不一致');
      await save();fill('balance_'+i,balance);
    }
    // 另一窗口停用超市；行内新增超市刷新资料时，不能保留已失效的欠款输入。
    const archivedStore=await fetch('/api/store_archive',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({id:3,archived:true,token:crypto.randomUUID()})});
    check(archivedStore.ok,'未能设置停用超市');
    click('main','新增超市');fill('name','测试店','#editor');await save();
    check(!$('[name=balance_3]') && $('main').innerText.includes('88 元'),'失效的非零期初欠款被静默丢弃');
    click('main','核对开账');check(!$('#confirm').open,'未核实失效欠款仍能开账');
    click('main','确认不计入上述欠款');
    check($('#entry-preview').textContent.includes('¥160.00'),'开账丢失有效欠款');
    await post('核对开账');
    await until(()=>$('h1')?.textContent==='经营概览','开账后未进入经营概览');
    await nav('catalog','基础资料');
    for (const [size,price] of [[10,10],[20,19.50],[30,27],[24,22]]) {
      click('main','新增包装');fill('name',size+'枚装','#editor');fill('size',size,'#editor');fill('price',price,'#editor');await save();
    }
    await nav('purchase','采购入库');
    fill('date',ship);fill('boxes',1);fill('box_price',234);fill('freight',18);
    await post('核对采购单');
    await nav('delivery','送货出库');
    check([...document.querySelectorAll('main select')].every(el=>dimensions(el)===standard),'包装和超市选择框尺寸不一致');
    check($('[name=pack_id]').options.length===5,'四种包装未全部可选');
    fill('date',ship);fill('store_id',1);fill('pack_id',2);fill('count',2);
    check($('[name=price]')?.value==='19.50','送货行未带出默认价');
    fill('price','18.00');
    check($('#entry-preview .preview-total strong').textContent==='¥36.00','改价后未重算两包货款');
    click('main','添加包装行');
    click('main','新增包装');fill('name','试用包装','#editor');fill('size',5,'#editor');fill('price','2.25','#editor');await save();
    const second=$('#entry-lines').children[1];
    check(second.querySelector('[name=price]').value==='2.25' && $('[name=price]').value==='18.00','新增包装时未按行带价');
    fill('pack_id','','main',1);
    check(second.querySelector('[name=price]').value==='', '清空包装未清空成交价');
    fill('pack_id',1,'main',1);
    click('main','添加包装行');fill('pack_id',3,'main',2);fill('freight',5);
    check($('#entry-preview').textContent.includes('¥48.00') && $('#entry-preview').textContent.includes('80 枚'),'混装成本预览有误');
    await post('核对送货单');
    fill('pack_id',2);
    check($('[name=price]').value==='19.50','临时成交价改变了下一张送货单的默认价');
    await nav('catalog','基础资料');
    check(catalogRow('20枚装').innerText.includes('¥19.50'),'目录价被单次送货覆盖');
    rowAction('20枚装','删除');
    check($('#confirm').innerText.includes('历史送货单'),'未提示删除不影响历史送货单');
    $('#confirm .dialog-x').click();
    await confirmAction('20枚装','删除');
    await nav('delivery','送货出库');
    check(![...$('[name=pack_id]').options].some(o=>o.text==='20枚装'),'删除的包装仍可选择');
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
  const storeName=stage==='entry'?'甲店':'苏果旗舰店';
  const row=[...document.querySelectorAll('#report tr')].find(r=>r.cells[0].textContent===storeName);
  check(row && [...row.cells].map(c=>c.textContent).join('|')===storeName+'|¥143.00|¥73.00|¥48.00|¥5.00|¥18.00|¥2.00|¥50.00|20','门店汇总不符');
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
  await nav('catalog','基础资料');
  await confirmAction('测试店','删除');
  check(!$('main').innerText.includes('测试店'),'空超市未删除');
  rowAction('甲店','改名');
  check(!$('#editor select'),'改名不应编辑结算规则');
  fill('name','苏果旗舰店','#editor');await save();
  await confirmAction('苏果旗舰店','停用');
  check(catalogRow('苏果旗舰店').innerText.includes('已停用') && !catalogRow('苏果旗舰店').innerText.includes('设置周期'),'停用状态或操作错误');
  for (const [page,title] of [['delivery','送货出库'],['payment','登记收款'],['return','退货退款']]) {
    await nav(page,title);
    check([...$('[name=store_id]').options].map(o=>o.text).join('|')==='请选择超市|乙店','停用或已删除超市仍可录入 '+page);
  }
  const archived='苏果旗舰店（已停用）';
  await nav('overview','经营概览');await report(opening,today);
  check([...document.querySelectorAll('#report tr')].some(r=>r.cells[0].textContent===archived && r.cells[1].textContent==='¥143.00'),'停用后经营概览丢失名称、状态或余额');
  await nav('statement','门店对账');
  check($('[name=store]').value==='2' && $('[name=store] option[value="1"]').text===archived, '门店对账未默认选择启用超市或未列出停用超市');
  fill('store',1);fill('day',today);
  click('main','查询账期');
  await until(()=>kpi('期末往来')==='¥143.00','期末应收不符');
  check($('#statement-result').innerText.includes('¥18.00'),'对账单缺少本期退款');
  await nav('journal','单据明细');
  check($('[name=store] option[value="1"]').text===archived,'单据明细未标注停用');
  fill('store',1);click('main','筛选');
  click('main','送货出库 #2');
  const detail=$('#details').innerText;
  check([ship,today,archived,'¥48.00','20枚装','¥18.00'].every(text=>detail.includes(text)),'历史单据未保留门店、包装、成交价或成本');
  $('#details .dialog-x').click();
  await nav('catalog','基础资料');await confirmAction('苏果旗舰店','重新启用');
  await nav('delivery','送货出库');
  check($('[name=store_id] option[value="1"]').text==='苏果旗舰店','重新启用后仍不能选择超市');
  // 改名已保存但回执丢失，下一次新增不能把旧操作的 id 当成新超市。
  await nav('catalog','基础资料');rowAction('乙店','改名');fill('name','乙分店','#editor');
  const realFetch=window.fetch.bind(window);
  window.fetch=async (...args)=>{
    const response=await realFetch(...args);
    if(args[0]==='/api/store') {window.fetch=realFetch;throw Error('模拟改名回执丢失');}
    return response;
  };
  click('#editor','保存');await until(()=>$('#editor .error').innerText.includes('回执'),'未模拟改名回执丢失');
  click('#editor','取消');await nav('delivery','送货出库');
  fill('pack_id',5);click('main','添加包装行');fill('pack_id',1,'main',1);
  check((await realFetch('/api/pack_delete',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({id:5,token:crypto.randomUUID()})})).ok,'未能模拟另一窗口删除包装');
  click('main','新增超市');fill('name','本次未保存的门店','#editor');await save();
  check($('[name=store_id]').value==='', '冲突后自动选中了错误门店');
  fill('store_id',1);click('main','核对送货单');
  check(!$('#confirm').open && $('#entry-error').innerText.includes('包装'),'已删除的包装被静默略过');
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
      if (page==='delivery' && !await evaluate(`(()=>{
        const row=document.querySelector('.line-row');
        const [pack,price,count,remove]=Array.from(row.children,el=>el.getBoundingClientRect());
        const narrow=row.clientWidth<=600;
        return (narrow?pack.bottom<=price.top:pack.bottom===price.bottom) &&
          price.bottom===count.bottom && count.bottom===remove.bottom &&
          price.right<=count.left && count.right<=remove.left && remove.right<=row.getBoundingClientRect().right+1;
      })()`)) throw Error(width+'px 送货行未按容器宽度排版');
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
    let debugPort;
    for(let i=0;i<150;i++) {
      if(child.exitCode!==null) throw Error('Chrome 启动失败 '+child.exitCode);
      // Chrome 会先创建空文件，再写入调试端口和 WebSocket 路径。
      const match=fs.existsSync(active) && /^(\d+)\n/.exec(fs.readFileSync(active,'utf8'));
      if(match) { debugPort=match[1]; break; }
      await delay(80);
    }
    if(!debugPort) throw Error('未读到 Chrome 调试端口');
    let target;
    for(let i=0;!target&&i<100;i++) {
      const pages=await(await fetch('http://127.0.0.1:'+debugPort+'/json/list')).json();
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
