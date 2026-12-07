'use strict';

const main = document.querySelector('#main');
const editor = document.querySelector('#editor');
const confirmBox = document.querySelector('#confirm');
const details = document.querySelector('#details');
const names = {overview:'经营概览', purchase:'采购入库', delivery:'送货出库', return:'退货退款',
  payment:'登记收款', statement:'门店对账', journal:'单据明细', catalog:'基础资料', opening:'期初开账'};
const kinds = {purchase:'采购入库', delivery:'送货出库', payment:'收款', return:'退货退款', refund:'补录退款'};
let state, current, renderVersion = 0, sessionVersion = 0, noticeTimer;
let overviewFilters = {}, statementFilters = {}, journalFilters = {};

function esc(value) {
  return String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
}
function money(cents) {
  return '¥' + (Number(cents) / 100).toLocaleString('zh-CN', {minimumFractionDigits:2, maximumFractionDigits:2});
}
function field(label, control) { return '<label class="field"><span>' + esc(label) + '</span>' + control + '</label>'; }
function heading(title, subtitle='') {
  return '<div class="heading"><div><h1>' + esc(title) + '</h1>' + (subtitle ? '<p>' + esc(subtitle) + '</p>' : '') + '</div></div>';
}
function pair(label, value) {
  return '<div class="detail-row"><span>' + esc(label) + '</span><strong>' + esc(value) + '</strong></div>';
}
function options(items, selected, prompt, label = i => i.name) {
  return '<option value="">' + esc(prompt) + '</option>' + items.map(i =>
    '<option value="' + i.id + '"' + (String(i.id) === String(selected) ? ' selected' : '') + '>' + esc(label(i)) + '</option>').join('');
}
function activeStores() { return state.stores.filter(s => !s.archived); }
function storeOptions(id) { return options(activeStores(), id, '请选择超市'); }
function packOptions(id) { return options(state.packs, id, '请选择包装'); }
function storeLabel(s) { return s.name + (s.archived ? '（已停用）' : ''); }
function storeName(id) {
  const store = state.stores.find(s => s.id === id);
  return store ? storeLabel(store) : '全仓';
}
function notify(message) {
  const box = document.querySelector('#notice');
  box.textContent = message;
  clearTimeout(noticeTimer);
  noticeTimer = setTimeout(() => { box.textContent = ''; }, 3500);
}
async function api(path, body) {
  const config = body === undefined ? {} : {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)};
  const version = sessionVersion;
  const res = await fetch('/api/' + path, config);
  if (version !== sessionVersion) throw new Error('会话已变更');
  if (res.status === 401 && path !== 'login') {
    showLogin();
    throw new Error('请重新登录');
  }
  let data;
  try {
    data = path === 'backup' && res.ok ? await res.blob() : await res.json();
  } catch { throw new Error('未收到台账数据，请检查本机服务'); }
  if (version !== sessionVersion) throw new Error('会话已变更');
  if (!res.ok) {
    const wait = res.status === 429 && Number(res.headers.get('Retry-After'));
    const error = new Error((data.error || '读取或保存失败') + (wait ? `（${wait} 秒后可重试）` : ''));
    error.status = res.status;
    error.previous = data.previous;
    throw error;
  }
  return data;
}
function showLogin() {
  ++sessionVersion;
  ++renderVersion;
  state = current = null;
  overviewFilters = {}; statementFilters = {}; journalFilters = {};
  document.body.classList.add('signed-out');
  document.title = '登录 · 鸡蛋进销台账';
  closeNavigation();
  for (const dialog of document.querySelectorAll('dialog[open]')) dialog.close();
  passwordForm.reset();
  for (const id of ['nav','editor-content','confirm-content','detail-content','notice','today']) {
    document.getElementById(id).replaceChildren();
  }
  clearTimeout(noticeTimer);
  delete main.dataset.page;
  main.replaceChildren(document.querySelector('#login-template').content.cloneNode(true));
  const form = main.querySelector('#login-form');
  form.elements.username.focus();
  form.onsubmit = async e => {
    e.preventDefault();
    const button = form.querySelector('button');
    button.disabled = true;
    try {
      await api('login', Object.fromEntries(new FormData(form)));
      ++sessionVersion;
      form.reset();
      await boot();
    } catch (error) {
      form.querySelector('.error').textContent = error.message;
    } finally { button.disabled = false; }
  };
}

async function submitOnce(kind, payload) {
  const key = 'ledger.pending.' + kind;
  const token = sessionStorage.getItem(key) || crypto.randomUUID();
  sessionStorage.setItem(key, token);
  try {
    const result = await api(kind, {...payload, token});
    sessionStorage.removeItem(key);
    return result;
  } catch (error) {
    if (error.status === 409 && error.previous) {
      sessionStorage.removeItem(key);
      return {...error.previous, recovered:true};
    }
    if (error.status === 400) sessionStorage.removeItem(key);
    throw error;
  }
}
async function afterSave(dialog, onSuccess, result) {
  try {
    await refreshState();
    dialog.close();
    nav();
    if (onSuccess) onSuccess(result);
  } catch (error) {
    if (dialog.open) dialog.close();
    if (state) showError(new Error('已保存，刷新台账时出错。' + error.message));
  }
}
async function refreshState() {
  const latest = await api('state');
  if (!latest.supports_refunds || !latest.supports_delivery_prices) throw new Error('请在旧台账的终端按 Ctrl+C，重新双击「启动台账.command」，然后重新读取台账。');
  state = latest;
  for (const filters of [overviewFilters, statementFilters, journalFilters]) {
    if (filters.store && !state.stores.some(s => s.id === Number(filters.store))) delete filters.store;
  }
  displayToday();
}
function displayToday() {
  document.querySelector('#today').textContent = new Intl.DateTimeFormat('zh-CN', {year:'numeric',month:'long',day:'numeric',weekday:'short'})
    .format(new Date(state.today + 'T12:00:00'));
}
function updateDay() {
  if (!state) return;
  const now = new Date();
  const today = [now.getFullYear(), String(now.getMonth()+1).padStart(2,'0'), String(now.getDate()).padStart(2,'0')].join('-');
  if (today === state.today) return;
  const input = main.querySelector('#entry-form input[name=date]');
  if (input) {
    input.max = today;
    if (input.value === state.today && !input.dataset.edited) {
      input.value = today;
      input.dispatchEvent(new Event('input', {bubbles:true}));
    }
  }
  state.today = today;
  displayToday();
}
function showError(error) {
  main.innerHTML = heading('未能读取台账') + '<div class="panel"><p class="error"></p><button id="retry">重新读取</button></div>';
  main.querySelector('.error').textContent = error.message;
  main.querySelector('#retry').onclick = () => boot();
}
function go(page) {
  if (location.hash.slice(1) === page) renderPage();
  else location.hash = page;
}
function nav() {
  const groups = state.opening ? [
    ['', ['overview']],
    ['业务登记', ['purchase','delivery','return','payment']],
    ['查询与设置', ['statement','journal','catalog']]
  ] : [['', ['opening','catalog']]];
  document.querySelector('#nav').innerHTML = groups.map(([label, links]) =>
    (label ? '<span class="nav-label">' + label + '</span>' : '') + links.map(id =>
      '<a href="#' + id + '"' + (id === current ? ' aria-current="page"' : '') +
      '><i class="symbol" data-icon="' + id + '" aria-hidden="true"></i>' + names[id] + '</a>').join('')).join('');
}
async function renderPage() {
  if (!state) return;
  updateDay();
  const version = ++renderVersion;
  let page = location.hash.slice(1);
  if (!Object.hasOwn(names, page) || (page === 'opening' && state.opening)) page = 'overview';
  if (!state.opening && page !== 'catalog') page = 'opening';
  current = page;
  main.dataset.page = page;
  nav();
  document.title = names[page] + ' · 鸡蛋进销台账';
  try {
    if (page === 'catalog') renderCatalog();
    else if (page === 'journal') renderJournal();
    else if (page === 'overview') await renderOverview(version);
    else if (page === 'statement') await renderStatement(version);
    else renderEntry(page);
  } catch (e) { if (version === renderVersion) showError(e); }
}
async function boot() {
  const version = sessionVersion;
  try {
    await refreshState();
    if (version !== sessionVersion) return;
    document.body.classList.remove('signed-out');
    await renderPage();
  } catch (error) { if (version === sessionVersion) showError(error); }
}

function review(kind, payload, title, rows, onSuccess, confirmLabel = '确认入账') {
  const box = document.querySelector('#confirm-content');
  box.innerHTML = '<h2>' + esc(title) + '</h2>' + rows.map(([k,v]) => pair(k,v)).join('') +
    '<p class="error" role="alert"></p><div class="actions"><button type="button" class="secondary" id="revise">返回修改</button>' +
    '<button type="button" id="post">' + esc(confirmLabel) + '</button></div>';
  const post = box.querySelector('#post');
  const close = confirmBox.querySelector('.dialog-x');
  const revise = box.querySelector('#revise');
  let posting = false;
  confirmBox.oncancel = e => { if (posting) e.preventDefault(); };
  revise.onclick = () => confirmBox.close();
  post.onclick = async () => {
    if (posting) return;
    posting = post.disabled = revise.disabled = close.disabled = true;
    box.querySelector('.error').textContent = '';
    try {
      const result = await submitOnce(kind, payload);
      notify(result.recovered ? '上次提交已保存，本次修改未另行入账。记录 #' + result.id : '已保存');
      await afterSave(confirmBox, onSuccess, result);
      if (result.recovered && state && (kind === 'opening' || Object.hasOwn(kinds, kind))) {
        openDetails(kind === 'opening' ? null : result.id);
      }
    } catch (e) { if (state && box.contains(post)) box.querySelector('.error').textContent = e.message; }
    finally { posting = post.disabled = revise.disabled = close.disabled = false; }
  };
  confirmBox.showModal();
}
function ruleText(rule) {
  return rule.type === 'interval' ? '自 ' + rule.anchor + ' 起每 ' + rule.days + ' 天' :
    '每月 ' + rule.days.map(n => n === 31 ? '月末' : n + ' 日').join('、');
}
function currentRule(store) {
  return store.rules.filter(r => r.effective <= state.today).at(-1) || store.rules[0];
}
function table(headers, rows, empty) {
  if (!rows.length) return '<p class="empty">' + esc(empty) + '</p>';
  return '<div class="scroll"><table><thead><tr>' + headers.map(h => '<th scope="col">' + esc(h) + '</th>').join('') +
    '</tr></thead><tbody>' + rows.map(r => '<tr>' + r.map(c => '<td>' + c + '</td>').join('') + '</tr>').join('') + '</tbody></table></div>';
}
function renderCatalog() {
  const button = (op,id,label) => `<button class="link" data-op="${op}" data-id="${id}">${label}</button>`;
  main.innerHTML = heading('基础资料','维护包装默认售价、超市档案和结算周期。') +
    '<section class="panel"><div class="section-head"><h2>包装目录</h2><button id="add-pack">新增包装</button></div>' +
    table(['包装名称','每包枚数','默认包价','操作'], state.packs.map(p => [esc(p.name),p.size+' 枚',money(p.price),
      button('pack',p.id,'编辑包装')+button('pack_delete',p.id,'删除')]), '还没有包装，请先录入一种常用规格。') + '</section>' +
    '<section class="panel"><div class="section-head"><h2>超市档案</h2><button id="add-store">新增超市</button></div>' +
    table(['超市','现行结算周期','下期调整','状态','操作'],state.stores.map(s => {
      const next=s.rules.find(r => r.effective > state.today);
      const actions=button('store',s.id,'改名')+(s.archived ? button('store_archive',s.id,'重新启用') :
        button('rule',s.id,'设置周期')+(s.can_delete ? button('store_delete',s.id,'删除') : button('store_archive',s.id,'停用')));
      return [esc(s.name),esc(ruleText(currentRule(s))),next?esc(next.effective+' 起 · '+ruleText(next)):'无',
        s.archived?'已停用':'启用中',actions];
    }), '还没有超市，可先录入门店和结算周期。') + '</section>';
  main.querySelector('#add-pack').onclick = () => editCatalog('pack',null,renderCatalog);
  main.querySelector('#add-store').onclick = () => editCatalog('store',null,renderCatalog);
  main.querySelectorAll('[data-op]').forEach(b => b.onclick = () => {
    const op=b.dataset.op, id=Number(b.dataset.id);
    if (['pack','store','rule'].includes(op)) return editCatalog(op,id,renderCatalog);
    const isPack=op==='pack_delete';
    const item=(isPack?state.packs:state.stores).find(x=>x.id===id);
    const payload={id};
    let message=isPack?'不影响历史送货单和按原单折算的退货。':'删除后将从超市档案与筛选列表中移除。';
    if (op==='store_archive') {
      payload.archived=!item.archived;
      message=payload.archived?'停用后不能录入新单据，历史单据与余额仍可查询。':'重新启用后可继续录入业务单据。';
    }
    const label='确认'+b.textContent;
    review(op,payload,label+(isPack?'包装':'超市'),[[isPack?'包装':'超市',item.name],['说明',message]],renderCatalog,label);
  });
}
function editCatalog(kind, id, onSaved) {
  const pack = state.packs.find(p => p.id === id);
  const store = state.stores.find(s => s.id === id);
  const rule = kind === 'rule' ? store.rules.at(-1) : {type:'month',days:[31]};
  const rename = kind === 'store' && id != null;
  const title = kind === 'pack' ? (id ? '编辑包装' : '新增包装') : kind === 'rule' ? '设置结算周期' : rename ? '修改超市名称' : '新增超市';
  const text = (name,val='') => '<input name="'+name+'" required maxlength="128" value="'+esc(val)+'">';
  const panel = document.querySelector('#editor-content');
  panel.innerHTML = '<h2>'+title+'</h2><form id="catalog-form"><div class="stack">'+(kind === 'pack' ?
    field('包装名称', text('name',pack?.name)) +
    field('每包枚数','<input type="number" step="1" min="1" name="size" required value="'+(pack?.size || '')+'">') +
    field('每包售价（元）','<input type="number" step="0.01" min="0" name="price" required value="'+(pack?(pack.price/100).toFixed(2):'')+'">') :
    rename ? field('超市名称',text('name',store.name)) :
    (kind === 'store' ? field('超市名称',text('name')) : pair('超市',store.name)) +
    field('结算方式','<select name="ruleType"><option value="month">按每月结算日</option><option value="interval">按间隔天数</option></select>') +
    '<div id="rule-inputs" class="stack"></div>') +
    '</div><p class="error" role="alert"></p><div class="actions"><button type="button" class="secondary" id="cancel-editor">取消</button><button type="submit">保存</button></div></form>';
  const form = panel.querySelector('form');
  function ruleInputs() {
    const monthly = form.elements.ruleType.value === 'month';
    panel.querySelector('#rule-inputs').innerHTML = monthly ?
      field('每月结算日', '<input name="days" required placeholder="例如 15,31" value="'+(rule.type==='month'?rule.days.join(','):'31')+'">') +
      '<p class="help">多天用逗号隔开，31 代表月末。例如半月结可填 15,31。</p>' :
      field('起始日','<input type="date" name="anchor" required value="'+esc(rule.anchor||state.today)+'">') +
      field('间隔天数','<input type="number" min="1" step="1" name="interval" required value="'+(rule.type==='interval'?rule.days:10)+'">');
  }
  if (form.elements.ruleType) {
    form.elements.ruleType.value = rule.type;
    ruleInputs();
    form.elements.ruleType.onchange = ruleInputs;
  }
  form.querySelector('#cancel-editor').onclick = () => editor.close();
  form.onsubmit = async event => {
    event.preventDefault();
    const values = Object.fromEntries(new FormData(form));
    let body;
    if (kind === 'pack') body = {name:values.name,size:values.size,price:values.price,...(id?{id}:{})};
    else if (rename) body = {id,name:values.name};
    else {
      const selected = values.ruleType === 'month' ?
        {type:'month',days:values.days.trim().split(/[,，、\s]+/).map(Number)} :
        {type:'interval',days:Number(values.interval),anchor:values.anchor};
      body = kind === 'store' ? {name:values.name,rule:selected} : {store_id:id,rule:selected};
    }
    const controls=editor.querySelectorAll('button');
    controls.forEach(button => { button.disabled = true; });
    editor.oncancel = event => event.preventDefault();
    try {
      const result = await submitOnce(kind,body);
      notify(result.recovered ? '已找到上次保存的资料，本次修改未另行保存。' : '资料已保存');
      await afterSave(editor,onSaved,result.recovered ? null : result.id);
    } catch(e) { form.querySelector('.error').textContent=e.message; }
    finally {
      controls.forEach(button => { button.disabled = false; });
      editor.oncancel = null;
    }
  };
  editor.showModal();
}

function kpi(label, value, unit='', accent=false) {
  return '<div class="kpi'+(accent?' accent':'')+'"><span>'+esc(label)+'</span><div class="kpi-value"><strong>'+
    esc(value)+'</strong>'+(unit?'<small>'+esc(unit)+'</small>':'')+'</div></div>';
}
function dateInput(name, value) {
  return '<input required type="date" name="'+name+'" value="'+esc(value)+'">';
}
function filterStores(id, prompt='全部超市') { return options(state.stores,id,prompt,storeLabel); }
function documentLabel(d) { return d.kind==='return' && !d.detail.refund_basis?'退货销毁':kinds[d.kind]; }
function docButton(doc) {
  return '<button type="button" class="link" data-doc="'+doc.id+'">'+esc(documentLabel(doc))+' #'+doc.id+'</button>';
}
function refundFor(returnId) { return state.docs.find(d=>d.kind==='refund' && d.detail.return_id===returnId); }
function documentAmount(d) {
  if (d.kind==='return' && !d.detail.refund_basis) {
    const refund=refundFor(d.id);
    return refund?'见退款单 #'+refund.id:'待补录退款';
  }
  return money(d.amount && (d.kind==='refund' || d.kind==='return')?-d.amount:d.amount);
}
function docTable(ids, empty='本次查询没有业务单据。') {
  const selected = new Set(ids);
  const rows = state.docs.filter(d => selected.has(d.id)).reverse().map(d => [
    docButton(d),esc(d.date),esc(storeName(d.store_id)),d.qty?d.qty+' 枚':'',
    documentAmount(d),esc(d.posted_at.slice(0,10))
  ]);
  return table(['单据','业务日','超市 / 仓库','数量','货款 / 收退款','入账日'],rows,empty);
}
function openingButton() {
  return '<button class="link" type="button" data-opening>查看期初记录</button>';
}
function bindDetails() {
  main.querySelectorAll('[data-doc]').forEach(b=>b.onclick=()=>openDetails(Number(b.dataset.doc)));
  main.querySelectorAll('[data-opening]').forEach(b=>b.onclick=()=>openDetails(null));
}
function openDetails(id) {
  const content = document.querySelector('#detail-content');
  if (id === null) {
    const op=state.opening;
    content.innerHTML='<h2>期初记录</h2>'+pair('启用日',op.date)+pair('入账时间',op.posted_at.slice(0,19).replace('T',' '))+
      pair('期初库存',op.qty+' 枚')+pair('期初库存成本',money(op.value))+'<h3 class="segment">各店期初欠款</h3>'+
      Object.entries(op.balances).map(([key,val])=>pair(storeName(Number(key)),money(val))).join('');
  } else {
    const d=state.docs.find(x=>x.id===id);
    if (!d) { notify('找不到此单据，请刷新页面'); return; }
    let body=pair('业务日',d.date)+pair('入账时间',d.posted_at.slice(0,19).replace('T',' '));
    if (d.store_id) body+=pair('超市',storeName(d.store_id));
    if (d.kind==='purchase') body+=pair('采购箱数',d.detail.boxes+' 箱')+pair('每箱进价',money(d.detail.box_price))+
      pair('入库枚数',d.qty+' 枚')+pair('采购货款',money(d.amount))+pair('采购运费',money(d.freight))+pair('入库成本',money(d.value));
    if (d.kind==='delivery') body+=table(['包装','每包枚数','成交包价','包数'],d.detail.lines.map(l=>[esc(l.name),l.size,money(l.price),l.count]),'')+
      pair('送货枚数',d.qty+' 枚')+pair('销售额',money(d.amount))+pair('出库成本',money(d.value))+
      pair('送货运费',money(d.freight))+pair('退款前利润',money(d.amount-d.value-d.freight));
    if (d.kind==='payment') body+=pair('实际收款',money(d.amount));
    if (d.kind==='refund') body+=pair('原销毁单','#'+d.detail.return_id)+pair('实际退款',money(d.amount));
    if (d.kind==='return') {
      const supplement=!d.detail.refund_basis && refundFor(d.id);
      const paid=d.detail.refund_basis?d.amount:supplement?.amount;
      body+=pair('销毁数量',d.qty+' 枚')+pair('实际退款',paid===undefined?'待补录':money(paid));
      if (supplement) body+=pair('退款单','#'+supplement.id)+pair('退款日期',supplement.date);
      if (d.detail.refund_basis) body+=pair('金额来源',d.detail.refund_basis==='original'?'按原送货价折算':'手工录入实退金额');
      if (d.detail.delivery_id) {
        const original=state.docs.find(x=>x.id===d.detail.delivery_id);
        const line=original.detail.lines[d.detail.line_index];
        const total=state.docs.filter(x=>x.kind==='return' && x.detail.delivery_id===original.id && x.detail.line_index===d.detail.line_index)
          .reduce((sum,x)=>sum+x.qty,0);
        body+=pair('原送货明细','#'+original.id+' · '+line.name)+pair('该行累计销毁',total+' 枚')+
          pair('该行剩余可登记',(line.size*line.count-total)+' 枚');
      } else body+=pair('开账前来源',d.detail.source);
      if (!d.detail.refund_basis && !supplement && !state.stores.find(s=>s.id===d.store_id)?.archived) {
        body+='<form id="old-refund" class="segment"><h3>补录实际退款</h3><div class="fields">'+
          field('退款日期','<input type="date" name="date" min="'+esc(d.date)+'" max="'+esc(state.today)+'" required>')+
          entryNumber('refund','实际退款金额（元）')+'</div><p class="error" role="alert"></p><button>核对退款</button></form>';
      }
    }
    content.innerHTML='<h2>'+esc(documentLabel(d))+' #'+d.id+'</h2>'+body;
    const form=content.querySelector('#old-refund');
    if (form) form.onsubmit=event=>{
      event.preventDefault();
      const {date,refund}=Object.fromEntries(new FormData(form));
      let cents;
      try { cents=entryCents(refund,'实退金额'); }
      catch (error) { form.querySelector('.error').textContent=error.message; return; }
      const rows=[['原销毁单','#'+d.id],['超市',storeName(d.store_id)],['退款日期',date],['本次实退',money(cents)]];
      review('refund',{store_id:d.store_id,return_id:d.id,date,refund},'核对补录退款',rows,()=>{
        details.close();
        renderPage();
      });
    };
  }
  details.showModal();
}
function balanceText(value) {return value<0?'预收 '+money(-value):money(value);}
function metricBars(totals) {
  const items=[['销售额',totals.sales],['出库成本',totals.cost],['送货运费',totals.freight],['退货退款',totals.refunds]];
  const max=Math.max(1,...items.map(item=>item[1]));
  return '<div class="bars">'+items.map(([label,value])=>'<label><span>'+label+'</span><meter min="0" max="'+max+
    '" value="'+value+'"></meter><b>'+money(value)+'</b></label>').join('')+'</div>';
}
async function renderOverview(version) {
  const defaultFrom = state.today.slice(0,8)+'01';
  const {from=defaultFrom,to=state.today,store=''}=overviewFilters;
  main.innerHTML=heading('经营概览','按截止日查库存和欠款，按业务期间核对收入与利润。')+
    '<form class="panel toolbar" id="overview-filter">'+field('期间开始',dateInput('from',from))+
    field('期间截止',dateInput('to',to))+field('超市','<select name="store">'+filterStores(store)+'</select>')+
    '<button>查询</button></form><div id="report" role="region" aria-label="经营报表">正在读取…</div>';
  const form=main.querySelector('form');
  form.onsubmit=e=>{e.preventDefault();overviewFilters=Object.fromEntries(new FormData(form));renderPage();};
  const report=main.querySelector('#report');
  let r;
  try {r=await api('overview?'+new URLSearchParams({from,to,store}));}
  catch(e){if(version===renderVersion)report.textContent=e.message;return;}
  if(version!==renderVersion)return;
  state=r.snapshot;
  displayToday();
  const t=r.totals;
  report.innerHTML='<div class="grid-kpi">'+kpi('全仓结存',r.qty.toLocaleString('zh-CN'),'枚',true)+
    kpi('库存价值',money(r.value))+kpi('门店欠款合计',money(r.due))+kpi('期间配送后利润',money(t.profit))+'</div>'+
    '<div class="split"><section class="panel"><div class="section-head"><h2>收入与支出</h2></div>'+metricBars(t)+
    '<p class="help">配送后利润 = 销售额 − 出库成本 − 送货运费 − 退货退款</p></section>'+
    '<section class="panel"><h2>收款与退货</h2>'+pair('期间实收',money(t.payments))+pair('截止日门店预收',money(r.credit))+
    pair('期间实退',money(t.refunds))+pair('期间退货销毁',t.waste+' 枚')+'</section></div>'+
    '<section class="panel"><div class="section-head"><h2>分店经营</h2></div>'+
    table(['超市','截止日余额','销售额','出库成本','送货运费','退货退款','配送后利润','实收','销毁枚数'],
      r.rows.map(row=>[esc(storeName(row.id)),esc(balanceText(row.balance)),money(row.sales),money(row.cost),money(row.freight),
        money(row.refunds),money(row.profit),money(row.payments),row.waste]),'未找到超市。')+'</section>'+
    '<section class="panel"><h2>指标来源</h2><details open><summary>期间经营单据</summary>'+docTable(r.business_docs)+'</details>'+
    '<details><summary>库存明细 · 截至入账日</summary>'+(r.has_opening?openingButton():'')+docTable(r.inventory_docs)+'</details>'+
    '<details><summary>欠款明细 · 截至业务日</summary>'+(r.has_opening?openingButton():'')+docTable(r.balance_docs)+'</details></section>';
  bindDetails();
}

async function renderStatement(version) {
  const {store=activeStores()[0]?.id ?? state.stores[0]?.id ?? '',day=state.today}=statementFilters;
  main.innerHTML=heading('门店对账','选择门店与期间内任意一天，核对送货、收款、退款和结转余额。')+
    '<form class="panel toolbar">'+field('超市','<select name="store" required>'+filterStores(store,'请选择超市')+'</select>')+
    field('查询日期',dateInput('day',day))+'<button>查询账期</button></form><div id="statement-result"></div>';
  const form=main.querySelector('form');
  form.onsubmit=e=>{e.preventDefault();statementFilters=Object.fromEntries(new FormData(form));renderPage();};
  const result=main.querySelector('#statement-result');
  if (!store) {result.innerHTML='<p class="empty">请先在基础资料中新增超市。</p>';return;}
  let r;
  try {r=await api('statement?'+new URLSearchParams({store,day}));}
  catch(e){if(version===renderVersion)result.textContent=e.message;return;}
  if(version!==renderVersion)return;
  state=r.snapshot;
  displayToday();
  result.innerHTML='<section class="panel"><div class="section-head"><h2>'+esc(storeName(Number(store)))+'</h2><span class="pill">'+
    esc(r.start)+' 至 '+esc(r.end)+'</span></div><div class="grid-kpi nospace">'+kpi('期初往来',balanceText(r.opening))+
    kpi('本期送货',money(r.sales))+kpi('本期收款',money(r.payments))+kpi('期末往来',balanceText(r.closing),'',true)+'</div></section>'+
    '<section class="panel"><h2>本期往来明细</h2>'+pair('本期实退（已直接退给超市）',money(r.refunds))+
    docTable(r.docs)+'<div class="table-footer">'+openingButton()+'</div></section>';
  bindDetails();
}

function renderJournal() {
  const {kind='',store='',from='',to=''}=journalFilters;
  const choices=Object.entries(kinds).map(([value,label])=>'<option value="'+value+'"'+(kind===value?' selected':'')+'>'+label+'</option>').join('');
  const filtered=state.docs.filter(d=>(!kind || d.kind===kind) && (!store || d.store_id===Number(store)) &&
    (!from || d.date>=from) && (!to || d.date<=to)).map(d=>d.id);
  main.innerHTML=heading('单据明细','按业务日查询每笔采购、送货、收款与退货退款记录。')+
    '<form class="panel toolbar">'+field('单据类型','<select name="kind"><option value="">全部类型</option>'+choices+'</select>')+
    field('超市','<select name="store">'+filterStores(store)+'</select>')+
    field('起始日','<input type="date" name="from" value="'+esc(from)+'">')+
    field('截止日','<input type="date" name="to" value="'+esc(to)+'">')+'<button>筛选</button></form>'+
    '<section class="panel"><div class="section-head"><h2>业务流水</h2>'+openingButton()+'</div>'+docTable(filtered,'没有符合条件的业务记录。')+'</section>';
  const form=main.querySelector('form');
  form.onsubmit=e=>{e.preventDefault();const next=Object.fromEntries(new FormData(form));
    if (next.from && next.to && next.from>next.to) {notify('起始日不能晚于截止日');return;}
    journalFilters=next;renderJournal();};
  bindDetails();
}

const passwordDialog = document.querySelector('#password-dialog');
const passwordForm = document.querySelector('#password-form');
passwordDialog.onclose = () => { passwordForm.reset(); passwordForm.querySelector('.error').textContent = ''; };
document.querySelector('#change-password').onclick = () => passwordDialog.showModal();
passwordForm.onsubmit = async e => {
  e.preventDefault();
  const button = passwordForm.querySelector('button');
  button.disabled = true;
  try {
    await api('password', Object.fromEntries(new FormData(passwordForm)));
    passwordDialog.close();
    notify('密码已修改，其他设备需要重新登录。');
  } catch (error) { if (state) passwordForm.querySelector('.error').textContent = error.message; }
  finally { button.disabled = false; }
};
document.querySelector('#logout').onclick = async () => {
  try { await api('logout', {}); showLogin(); }
  catch (error) { if (state) notify(error.message); }
};
document.querySelector('#download-backup').onclick = async e => {
  const button = e.currentTarget;
  button.disabled = true;
  try {
    const blob = await api('backup');
    const link = document.createElement('a');
    link.href = URL.createObjectURL(blob);
    link.download = 'egg-ledger-' + new Date().toISOString().replace(/[:.]/g, '') + '.sqlite3';
    document.body.append(link); link.click(); link.remove();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  } catch (error) { if (state) notify(error.message); }
  finally { button.disabled = false; }
};

const navToggle = document.querySelector('#nav-toggle');
function closeNavigation() {
  navToggle.setAttribute('aria-expanded','false');
}
navToggle.onclick = () => {
  const expanded = navToggle.getAttribute('aria-expanded') === 'true';
  navToggle.setAttribute('aria-expanded', String(!expanded));
};
document.addEventListener('click', event => {
  if (!event.target.closest('aside') || event.target.closest('#nav a')) closeNavigation();
});
document.addEventListener('keydown', event => {
  if (event.key === 'Escape' && navToggle.getAttribute('aria-expanded') === 'true') {
    closeNavigation();
    navToggle.focus();
  }
});
document.querySelectorAll('.dialog-x').forEach(b=>b.onclick=()=>b.closest('dialog').close());
window.addEventListener('hashchange',async()=>{
  await boot();
  main.focus({preventScroll:true});
  window.scrollTo(0,0);
});
main.addEventListener('change', e => {
  if (e.target.matches('#entry-form input[name=date]')) e.target.dataset.edited = 'true';
});
window.addEventListener('focus', updateDay);
setInterval(updateDay, 60000);
boot();
