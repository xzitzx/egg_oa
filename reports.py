"""查询同一份已确认台账，库存按入账日，往来与经营按业务日。"""
from periods import parse_day, period_for


def overview(state, start, end, store_id=None):
    if parse_day(start) > parse_day(end):
        raise ValueError('开始日期不能晚于截止日')
    opening = state['opening']
    has_opening = bool(opening and opening['date'] <= end)
    qty = opening['qty'] if has_opening else 0
    value = opening['value'] if has_opening else 0
    rows = {}
    fields = ('sales', 'cost', 'freight', 'refunds', 'profit', 'payments', 'waste')
    for store in state['stores']:
        if store_id is None or store['id'] == store_id:
            initial = opening['balances'].get(str(store['id']), 0) if has_opening else 0
            rows[store['id']] = dict.fromkeys(fields, 0)
            rows[store['id']].update(id=store['id'], name=store['name'], balance=initial)
    if store_id is not None and store_id not in rows:
        raise ValueError('找不到所选超市')
    inventory_docs, balance_docs, business_docs = [], [], []
    for doc in state['docs']:
        kind = doc['kind']
        if kind in ('purchase', 'delivery') and doc['posted_at'][:10] <= end:
            sign = 1 if kind == 'purchase' else -1
            qty += sign * doc['qty']
            value += sign * doc['value']
            inventory_docs.append(doc['id'])
        row = rows.get(doc['store_id'])
        if row is None or doc['date'] > end:
            continue
        if kind in ('delivery', 'payment'):
            row['balance'] += doc['amount'] if kind == 'delivery' else -doc['amount']
            balance_docs.append(doc['id'])
        if doc['date'] < start:
            continue
        business_docs.append(doc['id'])
        if kind == 'delivery':
            row['sales'] += doc['amount']
            row['cost'] += doc['value']
            row['freight'] += doc['freight']
        elif kind == 'payment':
            row['payments'] += doc['amount']
        elif kind in ('return', 'refund'):
            row['waste'] += doc['qty']
            row['refunds'] += doc['amount']
    for row in rows.values():
        row['profit'] = row['sales'] - row['cost'] - row['freight'] - row['refunds']
    return dict(qty=qty, value=value, due=sum(max(0, row['balance']) for row in rows.values()),
                credit=sum(max(0, -row['balance']) for row in rows.values()), rows=list(rows.values()),
                totals={key: sum(row[key] for row in rows.values()) for key in fields},
                inventory_docs=inventory_docs, balance_docs=balance_docs, business_docs=business_docs,
                has_opening=has_opening)


def statement(state, store_id, day):
    store = next((s for s in state['stores'] if s['id'] == store_id), None)
    if not store or not state['opening']:
        raise ValueError('请先开账并选择超市')
    opening = state['opening']
    start, end = period_for(store['rules'], day, opening['date'])
    balance = opening['balances'].get(str(store_id), 0)
    sales = payments = refunds = 0
    documents = []
    for doc in state['docs']:
        if doc['store_id'] != store_id or doc['date'] > end:
            continue
        if doc['date'] < start:
            if doc['kind'] == 'delivery':
                balance += doc['amount']
            elif doc['kind'] == 'payment':
                balance -= doc['amount']
            continue
        documents.append(doc['id'])
        if doc['kind'] == 'delivery':
            sales += doc['amount']
        elif doc['kind'] == 'payment':
            payments += doc['amount']
        elif doc['kind'] in ('return', 'refund'):
            refunds += doc['amount']
    return dict(start=start, end=end, opening=balance, sales=sales, payments=payments, refunds=refunds,
                closing=balance + sales - payments, docs=documents)
