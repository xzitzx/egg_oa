const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

const scriptPath = path.join(__dirname, '../static/forms.js');
const context = vm.createContext({});
if (fs.existsSync(scriptPath)) vm.runInContext(fs.readFileSync(scriptPath, 'utf8'), context);

test('期初均价先乘总枚数，合计四舍五入到分', () => {
    assert.equal(typeof context.entryCents, 'function');
    assert.equal(context.entryCents('0.335', '成本', 3), 101);
    assert.equal(context.entryCents('.0049', '成本', 2), 1);
    assert.equal(context.entryCents('1.005', '成本', 1), 101);
    assert.throws(() => context.entryCents('0.005', '成本', 0), /零成本/);
    assert.throws(() => context.entryCents('0.001', '运费'), /分/);
});

test('按实际库存计算整单出库成本并在最后一枚结清', () => {
    assert.equal(typeof context.entryProratedCents, 'function');
    assert.equal(context.entryProratedCents(80, 540, 32400), 4800);
    assert.equal(context.entryProratedCents(1, 3, 100), 33);
    assert.equal(context.entryProratedCents(1, 2, 67), 34);
    assert.equal(context.entryProratedCents(1, 1, 33), 33);
});

test('可登记销毁的份额按超市、原单和明细行区分', () => {
    assert.equal(typeof context.entryReturnLines, 'function');
    const line = { name: '十枚装', size: 10, count: 2, price: 1000, pack_id: 2 };
    const docs = [
        { id: 3, kind: 'delivery', date: '2025-03-14', store_id: 1, detail: { lines: [line, line] } },
        { id: 4, kind: 'delivery', date: '2025-03-14', store_id: 2, detail: { lines: [line] } },
        { id: 5, kind: 'return', store_id: 1, qty: 6, detail: { delivery_id: 3, line_index: 0 } },
        { id: 6, kind: 'return', store_id: 1, qty: 4, detail: { delivery_id: 3, line_index: 0 } },
        { id: 7, kind: 'return', store_id: 1, qty: 3, detail: { delivery_id: null, line_index: null, source: '历史' } },
    ];
    const rows = context.entryReturnLines(docs, 1);
    assert.deepEqual(Array.from(rows, r => [r.delivery_id, r.line_index, r.remaining]), [[3, 0, 10], [3, 1, 20]]);
});
