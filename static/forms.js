'use strict';

function entryChecked(value, label) {
    if (!Number.isSafeInteger(value)) throw new Error(label + '超出可记账范围');
    return value;
}

function entryCents(raw, label, multiplier) {
    if (raw.length > 64 || !/^(?:\d+(?:\.\d*)?|\.\d+)$/.test(raw)) {
        throw new Error(label + '须为非负十进制金额');
    }
    const [whole, fraction = ''] = raw.split('.');
    const denominator = 10n ** BigInt(fraction.length);
    let numerator = BigInt(whole + fraction) * 100n;
    if (multiplier === undefined && numerator % denominator !== 0n) {
        throw new Error(label + '最多精确到分');
    }
    if (multiplier === 0 && numerator !== 0n) throw new Error('零枚期初库存须填写零成本');
    numerator *= BigInt(multiplier ?? 1);
    return entryChecked(Number((2n * numerator + denominator) / (2n * denominator)), label);
}

function entryProratedCents(qty, totalQty, totalCents) {
    const denominator = BigInt(totalQty);
    return Number((2n * BigInt(totalCents) * BigInt(qty) + denominator) / (2n * denominator));
}

function entryReturnLines(docs, storeId) {
    const used = new Map();
    for (const doc of docs) {
        if (doc.kind !== 'return' || doc.store_id !== storeId || doc.detail.delivery_id === null) continue;
        const key = doc.detail.delivery_id + ':' + doc.detail.line_index;
        used.set(key, (used.get(key) ?? 0) + doc.qty);
    }
    const lines = [];
    for (const doc of docs.slice().reverse()) {
        if (doc.kind !== 'delivery' || doc.store_id !== storeId) continue;
        doc.detail.lines.forEach((line, index) => {
            const key = doc.id + ':' + index;
            const returned = used.get(key) ?? 0;
            const remaining = line.size * line.count - returned;
            lines.push({ key, date: doc.date, name: line.name, delivery_id: doc.id, line_index: index,
                remaining, returned, size: line.size, price: line.price });
        });
    }
    return lines;
}

function entryInteger(raw, label, minimum = 1) {
    const number = Number(raw);
    if (!/^\d{1,16}$/.test(raw) || !Number.isSafeInteger(number) || number < minimum) {
        throw new Error(label + (minimum ? '须填写正整数' : '须填写非负整数'));
    }
    return number;
}

function entryStock() {
    let qty = state.opening.qty;
    let value = state.opening.value;
    for (const doc of state.docs) {
        if (doc.kind === 'purchase' || doc.kind === 'delivery') {
            const sign = doc.kind === 'purchase' ? 1 : -1;
            qty += sign * doc.qty;
            value += sign * doc.value;
        }
    }
    return { qty, value };
}

function entryNumber(name, label, options = {}) {
    const { value = '', min = 0, step = '0.01' } = options;
    const integer = step === 1;
    return field(label, `<input name="${name}" type="number" inputmode="${integer ? 'numeric' : 'decimal'}"
        min="${min}" step="${step}" value="${esc(value)}" required>`);
}

function entryButton(label, action) {
    return `<button type="button" class="secondary" data-entry-action="${action}">${label}</button>`;
}

function entryBalanceFields() {
    const stores = activeStores();
    if (!stores.length) return '<p class="help">有期初欠款的超市，可在此新增并填写金额。</p>';
    return stores.map(s => entryNumber('balance_' + s.id, s.name + '期初欠款（元）', { value: '0' })).join('');
}

function entryPackRow(packId = '', price = '') {
    return `<div class="line-row">
        ${field('包装', '<select name="pack_id" required>' + packOptions(packId) + '</select>')}
        ${entryNumber('price', '成交包价（元）', { value: price })}
        ${entryNumber('count', '包数（包）', { value: 1, min: 1, step: 1 })}
        ${entryButton('移除', 'remove-line')}
    </div>`;
}

function entryFormBody(page, dateField) {
    if (page === 'opening') {
        return `<div class="fields">${dateField}${entryNumber('qty', '期初库存（枚）', { step: 1 })}
            ${field('成本录入方式', '<select name="mode"><option value="total">按库存总成本</option><option value="average">按每枚平均成本</option></select>')}
            <div id="entry-cost">${entryNumber('cost', '期初库存总成本（元）')}</div></div>
            <section class="segment"><div class="section-head"><h2>各店期初欠款</h2>${entryButton('新增超市', 'add-store')}</div>
            <div class="fields" id="entry-balances">${entryBalanceFields()}</div><div id="stale-balances" role="alert"></div></section>`;
    }
    if (page === 'purchase') {
        return `<div class="fields">${entryNumber('boxes', '采购箱数（箱）', { step: 1, min: 1 })}
            ${entryNumber('box_price', '每箱进价（元）')}${entryNumber('freight', '采购运费（元）', { value: 0 })}</div>
            <p class="help">每箱按 360 枚入库，采购运费计入库存成本。</p>`;
    }
    if (page === 'delivery') {
        return `<section class="segment"><div class="section-head"><h2>送货明细</h2>${entryButton('新增包装', 'add-pack')}</div>
            <p class="help">成交包价仅对本单生效，不影响基础资料中的默认售价。</p>
            <div id="entry-lines">${entryPackRow()}</div>${entryButton('添加包装行', 'add-line')}</section>
            <div class="fields">${entryNumber('freight', '整单送货运费（元）', { value: 0 })}</div>`;
    }
    if (page === 'payment') return `<div class="fields">${entryNumber('amount', '实收金额（元）', { min: '0.01' })}</div>`;
    return `<div class="fields">${field('退货来源', '<select name="source_mode"><option value="line">开账后的原送货明细</option><option value="history">开账前的历史送货</option></select>')}</div>
        <div id="entry-source"></div>
        <div class="fields">${entryNumber('qty', '实际销毁枚数（枚）', { min: 1, step: 1 })}
        ${entryNumber('refund', '实际退款金额（元）')}</div>
        <p class="help" id="refund-help"></p>`;
}

const entryPages = {
    opening: ['开账', '按启用日的盘点数和各店欠款建立期初余额。', '启用日期', '期初盘点', '开账'],
    purchase: ['采购入库', '按采购业务日记录整箱进货和采购运费。', '采购日期', '采购信息', '采购单'],
    delivery: ['送货出库', '选择一家超市，可在同一张单中添加多种包装。', '送货日期', '送货信息', '送货单'],
    payment: ['登记收款', '按实际收款日登记，多收的金额转为该店预收款。', '实际收款日期', '收款信息', '收款单'],
    return: ['退货退款', '登记销毁枚数和已退给超市的金额，退款计入当期支出。', '退款日期', '退货信息', '退货退款单'],
};

function renderEntry(page) {
    const [title, subtitle, dateLabel, section, docName] = entryPages[page];
    const hasStore = ['delivery', 'payment', 'return'].includes(page);
    const dates = `<input type="date" name="date" value="${esc(state.today)}" max="${esc(state.today)}"
        ${state.opening ? 'min="' + esc(state.opening.date) + '"' : ''} required>`;
    const store = field('超市', '<select name="store_id" required>' + storeOptions() + '</select>');
    const dateField = field(dateLabel, dates);
    main.innerHTML = heading(title, subtitle) + `<div class="split entry-layout">
        <form class="panel" name="entry" id="entry-form"><div class="section-head"><h2>${section}</h2>
        ${hasStore ? entryButton('新增超市', 'add-store') : ''}</div>
        ${page === 'opening' ? '' : `<div class="fields">${dateField}${hasStore ? store : ''}</div>`}
        ${entryFormBody(page, dateField)}<div class="actions"><button type="submit">核对${docName}</button></div></form>
        <section class="panel summary" aria-label="录入预览"><h2>${page === 'opening' ? '开账汇总' : '本单汇总'}</h2>
        <div id="entry-preview"></div><p class="error" role="alert" id="entry-error"></p></section></div>`;

    if (page === 'return') {
        const activeIds = new Set(activeStores().map(s => s.id));
        const pending = state.docs.filter(d => d.kind === 'return' && activeIds.has(d.store_id) && !d.detail.refund_basis && !refundFor(d.id));
        if (pending.length) {
            main.insertAdjacentHTML('beforeend', '<section class="panel"><h2>旧销毁单待补退款</h2>'+
                '<p class="help">打开原单，填写实际退款日期和金额。</p>'+docTable(pending.map(d => d.id))+'</section>');
            bindDetails();
        }
    }
    const form = main.querySelector('#entry-form');
    const read = name => form.elements.namedItem(name).value;
    const preview = main.querySelector('#entry-preview');
    const errorBox = main.querySelector('#entry-error');
    let origins = [];
    const staleBalances = new Map();

    function showSource() {
        const container = form.querySelector('#entry-source');
        const historical = read('source_mode') === 'history';
        const refund = form.elements.refund;
        refund.value = '';
        refund.placeholder = '';
        refund.required = historical;
        refund.setAttribute('aria-describedby', 'refund-help');
        form.querySelector('#refund-help').textContent = historical
            ? '请填写实退金额。现金退款单独记账，门店货款照原单结算。'
            : '留空按原送货价和退货枚数折算，也可填写实退金额。门店货款照原单结算。';
        if (historical) {
            if (!container.querySelector('[name="source"]')) {
                container.innerHTML = field('历史来源说明', '<input type="text" name="source" placeholder="例如：开账前的送货日期、纸单号" required>');
            }
            return;
        }
        origins = entryReturnLines(state.docs, Number(read('store_id')));
        const options = origins.map(line => {
            const label = `${line.date} · 送货单 #${line.delivery_id} 第 ${line.line_index + 1} 行 · ${line.name} · 剩余 ${line.remaining} 枚`;
            return `<option value="${esc(line.key)}" ${line.remaining ? '' : 'disabled'}>${esc(label)}</option>`;
        });
        const prompt = read('store_id') && !origins.some(line => line.remaining) ? '该店暂无可登记的原送货明细' : '请选择原送货明细';
        container.innerHTML = field('原送货明细', '<select name="origin" required><option value="">' + prompt + '</option>' + options.join('') + '</select>');
    }

    function collect() {
        const payload = { date: read('date') };
        const rows = [[dateLabel, payload.date]];
        let primary;
        let problem = '';
        const currentStore = hasStore && state.stores.find(s => s.id === Number(read('store_id')));
        if (currentStore) {
            payload.store_id = currentStore.id;
            rows.push(['超市', currentStore.name]);
        }
        if (page === 'opening') {
            const qty = entryInteger(read('qty') || '0', '期初枚数', 0);
            const mode = read('mode');
            const cost = read('cost') || '0';
            const value = entryCents(cost, '期初成本', mode === 'average' ? qty : undefined);
            if (!qty && value) problem = '零枚期初库存须填写零成本';
            if (staleBalances.size) problem = '请先核对已停用或已删除超市的期初欠款。';
            const stores = activeStores();
            const balances = stores.map(s => ({ store_id: s.id, amount: read('balance_' + s.id) || '0' }));
            let due = 0;
            primary = ['期初库存', qty + ' 枚'];
            rows.push(primary, ['库存总成本', money(value)],
                ['折算每枚成本', qty ? '约 ' + (value / 100 / qty).toFixed(4) + ' 元' : '无库存']);
            balances.forEach((b, i) => {
                const cents = entryCents(b.amount, '期初欠款');
                due = entryChecked(due + cents, '欠款合计');
                rows.push([stores[i].name + '期初欠款', money(cents)]);
            });
            rows.push(['期初欠款合计', money(due)]);
            Object.assign(payload, { qty, mode, cost, balances });
        }
        if (page === 'purchase') {
            const boxes = read('boxes') ? entryInteger(read('boxes'), '采购箱数') : 0;
            const price = read('box_price') || '0';
            const freight = read('freight') || '0';
            const goods = entryChecked(boxes * entryCents(price, '每箱进价'), '采购货款');
            const charge = entryCents(freight, '采购运费');
            const qty = entryChecked(boxes * 360, '入库枚数');
            primary = ['入库总成本', money(entryChecked(goods + charge, '入库成本'))];
            rows.push(['采购箱数', boxes + ' 箱'], ['入库枚数', qty + ' 枚'], ['采购货款', money(goods)],
                ['采购运费', money(charge)], primary);
            Object.assign(payload, { boxes, box_price: price, freight });
        }
        if (page === 'delivery') {
            let qty = 0;
            let sales = 0;
            const lines = [];
            for (const row of form.querySelectorAll('.line-row')) {
                const packId = row.querySelector('[name="pack_id"]').value;
                const pack = state.packs.find(p => p.id === Number(packId));
                if (packId && !pack) throw new Error('所选包装已删除，请重新选择包装或移除该行。');
                const raw = row.querySelector('[name="count"]').value;
                if (!pack || !raw) continue;
                const count = entryInteger(raw, '包数');
                const eggs = entryChecked(count * pack.size, '送货枚数');
                const price = row.querySelector('[name="price"]').value;
                const unitPrice = entryCents(price, '成交包价');
                const amount = entryChecked(count * unitPrice, '送货货款');
                qty = entryChecked(qty + eggs, '送货枚数');
                sales = entryChecked(sales + amount, '送货总额');
                rows.push([pack.name, `${count} 包 × ${pack.size} 枚，${money(unitPrice)}/包，小计 ${money(amount)}`]);
                lines.push({ pack_id: pack.id, count, price, expected_size: pack.size });
            }
            const stock = entryStock();
            const freight = read('freight') || '0';
            primary = ['送货货款', money(sales)];
            rows.push(['可用库存', stock.qty + ' 枚'], ['送出合计', qty + ' 枚'], primary,
                ['整单送货运费', money(entryCents(freight, '送货运费'))]);
            if (qty > stock.qty) problem = `本单需要 ${qty} 枚，可用 ${stock.qty} 枚`;
            else if (qty) rows.push(['预计出库成本', money(entryProratedCents(qty, stock.qty, stock.value))]);
            Object.assign(payload, { freight, lines });
        }
        if (page === 'payment') {
            payload.amount = read('amount') || '0';
            const amount = entryCents(payload.amount, '实收金额');
            primary = ['本次实收', money(amount)];
            rows.push(primary);
            if (read('amount') && !amount) problem = '实收金额须大于零';
            if (currentStore) {
                let balance = state.opening.balances[currentStore.id] ?? 0;
                for (const d of state.docs) {
                    if (d.store_id !== currentStore.id) continue;
                    if (d.kind === 'delivery') balance += d.amount;
                    if (d.kind === 'payment') balance -= d.amount;
                }
                rows.push([balance < 0 ? '当前预收' : '当前欠款', money(Math.abs(balance))],
                    [balance < amount ? '收款后预收' : '收款后欠款', money(Math.abs(balance - amount))]);
            }
        }
        if (page === 'return') {
            const qty = read('qty') ? entryInteger(read('qty'), '销毁枚数') : 0;
            payload.qty = qty;
            let suggested;
            if (read('source_mode') === 'history') {
                payload.source = read('source').trim();
                rows.push(['历史来源', payload.source || '待填写']);
                if (read('source') && !payload.source) problem = '请填写历史来源说明';
            } else {
                const line = origins.find(item => item.key === read('origin'));
                if (line) {
                    Object.assign(payload, { delivery_id: line.delivery_id, line_index: line.line_index });
                    rows.push(['原送货明细', `${line.date} · #${line.delivery_id} 第 ${line.line_index + 1} 行 · ${line.name}`],
                        ['本次登记前可退', line.remaining + ' 枚']);
                    if (qty > line.remaining) problem = `该行最多可登记 ${line.remaining} 枚`;
                    if (payload.date < line.date) problem = '退款日期不能早于原送货日';
                    if (qty && qty <= line.remaining) {
                        suggested = entryProratedCents(line.returned + qty, line.size, line.price)
                            - entryProratedCents(line.returned, line.size, line.price);
                        rows.push(['按原单折算', money(suggested)]);
                    }
                }
            }
            form.elements.refund.placeholder = suggested === undefined ? '' : (suggested / 100).toFixed(2);
            let cents = suggested;
            if (read('refund') !== '') {
                payload.refund = read('refund');
                cents = entryCents(payload.refund, '实际退款金额');
            } else if (suggested !== undefined) {
                payload.refund = 'original';
                payload.quoted_refund = suggested;
            }
            primary = ['本次实退', cents === undefined ? '待填写' : money(cents)];
            rows.push(['本次销毁', qty + ' 枚'], primary);
        }
        return { payload, rows, primary, problem };
    }

    function update() {
        try {
            const result = collect();
            const primary = result.primary;
            const highlight = `<div class="preview-total"><span>${esc(primary[0])}</span>
                <strong>${esc(primary[1])}</strong><i class="shell-pair" aria-hidden="true"></i></div>`;
            preview.innerHTML = highlight + result.rows.filter(row => row !== primary).map(row => pair(...row)).join('');
            errorBox.textContent = result.problem;
            return result.problem ? null : result;
        } catch (error) {
            preview.replaceChildren();
            errorBox.textContent = error.message;
            return null;
        }
    }

    function addCatalog(kind) {
        const collection = kind === 'store' ? 'stores' : 'packs';
        editCatalog(kind, null, savedId => {
            if (!form.isConnected) return;
            const added = state[collection].find(item => item.id === savedId);
            if (page === 'opening') {
                for (const input of form.querySelectorAll('[name^="balance_"]')) {
                    staleBalances.set(input.name, {label:input.labels[0].textContent, value:input.value});
                }
                form.querySelector('#entry-balances').innerHTML = entryBalanceFields();
                for (const [name, draft] of staleBalances) {
                    const input = form.elements.namedItem(name);
                    if (input) input.value = draft.value;
                    if (input || !Number(draft.value)) staleBalances.delete(name);
                }
                form.querySelector('#stale-balances').innerHTML = staleBalances.size ?
                    '<p>以下超市已停用或删除。若仍有欠款，请先恢复超市再开账。</p>' +
                    Array.from(staleBalances.values(), draft => pair(draft.label, draft.value + ' 元')).join('') +
                    entryButton('确认不计入上述欠款', 'discard-balances') : '';
                if (added) form.elements.namedItem('balance_' + added.id)?.focus();
            } else if (kind === 'store') {
                const select = form.elements.namedItem('store_id');
                select.innerHTML = storeOptions(added?.id);
                if (page === 'return') showSource();
            } else {
                const selects = Array.from(form.querySelectorAll('[name="pack_id"]'));
                const target = selects.find(select => !select.value);
                for (const select of selects) select.innerHTML = packOptions(select === target ? added?.id : Number(select.value));
                if (added) {
                    const price = (added.price / 100).toFixed(2);
                    if (target) target.closest('.line-row').querySelector('[name="price"]').value = price;
                    else form.querySelector('#entry-lines').insertAdjacentHTML('beforeend', entryPackRow(added.id, price));
                }
            }
            update();
        });
    }
    form.addEventListener('click', event => {
        const button = event.target.closest('[data-entry-action]');
        if (!button) return;
        const action = button.dataset.entryAction;
        if (action === 'add-store' || action === 'add-pack') return addCatalog(action === 'add-store' ? 'store' : 'pack');
        const lines = form.querySelector('#entry-lines');
        if (action === 'discard-balances') {
            staleBalances.clear();
            form.querySelector('#stale-balances').replaceChildren();
        } else if (action === 'add-line') {
            lines.insertAdjacentHTML('beforeend', entryPackRow());
            lines.lastElementChild.querySelector('select').focus();
        } else if (action === 'remove-line') {
            button.closest('.line-row').remove();
            if (!lines.children.length) lines.insertAdjacentHTML('beforeend', entryPackRow());
        }
        update();
    });
    form.addEventListener('input', event => {
        if (!['source_mode', 'store_id', 'mode'].includes(event.target.name)) update();
    });
    form.addEventListener('change', event => {
        if (event.target.name === 'pack_id') {
            const pack = state.packs.find(p => p.id === Number(event.target.value));
            event.target.closest('.line-row').querySelector('[name="price"]').value = pack ? (pack.price / 100).toFixed(2) : '';
        }
        if (event.target.name === 'mode') {
            const average = read('mode') === 'average';
            form.querySelector('#entry-cost').innerHTML = entryNumber('cost', average ? '每枚平均成本（元）' : '期初库存总成本（元）',
                { step: average ? 'any' : '0.01' });
        }
        if (page === 'return' && ['source_mode', 'store_id'].includes(event.target.name)) showSource();
        if (page === 'return' && event.target.name === 'origin') form.elements.refund.value = '';
        update();
    });
    form.addEventListener('submit', event => {
        event.preventDefault();
        const result = update();
        if (result) review(page, result.payload, '核对' + docName, result.rows,
            () => page === 'opening' ? go('overview') : renderEntry(page));
    });
    if (page === 'return') showSource();
    update();
}
