import unittest

from periods import period_for, normalize_rule
from reports import overview, statement


def example():
    def doc(i, kind, day, store_id, qty, value, amount, freight=0, posted=None):
        return dict(id=i, kind=kind, date=day, posted_at=(posted or day) + 'T12:00:00',
                    store_id=store_id, qty=qty, value=value, amount=amount, freight=freight, detail={})
    return {
        'opening': {'date': '2026-03-01', 'qty': 180, 'value': 7200, 'balances': {'1': 12000, '2': 4000}},
        'stores': [{'id': i, 'name': n, 'rules': [{'type': 'month', 'days': [15, 31], 'effective': '0001-01-01'}]}
                   for i, n in [(1, '甲店'), (2, '乙店')]],
        'docs': [doc(1, 'purchase', '2026-03-02', None, 360, 25200, 23400, 1800),
                 doc(2, 'delivery', '2026-03-15', 1, 80, 4800, 7300, 500, '2026-03-16'),
                 doc(3, 'payment', '2026-03-16', 1, 0, 0, 5000),
                 doc(4, 'return', '2026-03-16', 1, 20, 0, 1800)]
    }


class Periods(unittest.TestCase):
    def test_short_month_and_changes(self):
        rules = [{'type': 'month', 'days': [15, 30, 31], 'effective': '0001-01-01'},
                 {'type': 'interval', 'days': 10, 'anchor': '2024-03-03', 'effective': '2024-03-01'}]
        for day, expected in [('2024-02-15', ('2024-02-11','2024-02-15')),
                              ('2024-02-25', ('2024-02-16','2024-02-29')),
                              ('2024-03-01', ('2024-03-01','2024-03-02')),
                              ('2024-03-12', ('2024-03-03','2024-03-12')),
                              ('2024-03-13', ('2024-03-13','2024-03-22'))]:
            with self.subTest(day=day):
                self.assertEqual(period_for(rules, day, '2024-02-11'), expected)

    def test_invalid_rules(self):
        for rule in ({'type':'month','days':[]}, {'type':'month','days':[32]},
                     {'type':'interval','days':0,'anchor':'2024-03-01'}):
            with self.assertRaises(ValueError):
                normalize_rule(rule)


class Reports(unittest.TestCase):
    def test_inventory_by_posting_receivables_by_business_date(self):
        result = overview(example(), '2026-03-01', '2026-03-15', 1)
        self.assertEqual((result['qty'], result['value'], result['due']), (540, 32400, 19300))
        self.assertEqual(result['totals']['profit'], 2000)
        self.assertEqual(result['inventory_docs'], [1])
        self.assertEqual(result['business_docs'], [2])

    def test_sample_and_later_period(self):
        result = overview(example(), '2026-03-01', '2026-03-31')
        self.assertEqual((result['qty'], result['value'], result['due']), (460, 27600, 18300))
        self.assertEqual(result['totals'], dict(sales=7300, cost=4800, freight=500, refunds=1800, profit=200,
                                               payments=5000, waste=20))
        next_day = overview(example(), '2026-03-16', '2026-03-16')
        self.assertEqual(next_day['totals']['profit'], -1800)
        self.assertEqual(next_day['totals']['waste'], 20)

    def test_legacy_disposal_has_no_unrecorded_cash_refund(self):
        data = example()
        data['docs'][-1]['amount'] = 0
        result = overview(data, '2026-03-01', '2026-03-31', 1)
        self.assertEqual((result['totals']['profit'], result['totals']['refunds']), (2000, 0))

    def test_credit_separate_and_statement_rollover(self):
        data = example()
        first = statement(data, 1, '2026-03-15')
        second = statement(data, 1, '2026-03-16')
        self.assertEqual((first['opening'], first['closing'], second['opening'], second['closing']),
                         (12000, 19300, 19300, 14300))
        self.assertEqual((first['refunds'], second['refunds']), (0, 1800))
        self.assertEqual(second['docs'], [3, 4])
        data['docs'][2]['amount'] = 21300
        result = overview(data, '2026-03-01', '2026-03-31')
        self.assertEqual((result['due'], result['credit']), (4000, 2000))


if __name__ == '__main__':
    unittest.main()
