import concurrent.futures
import datetime as dt
import sqlite3
import tempfile
import threading
import unittest
import uuid
from pathlib import Path

import ledger
from reports import overview, statement


class LedgerTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "ledger.db"
        ledger.initialize(self.path)
        self.today = dt.date.today().isoformat()
        self.first = (dt.date.today() - dt.timedelta(days=62)).isoformat()
        self.store = self.write("store", name="甲店", rule={"type": "month", "days": [31]})["id"]

    def write(self, kind, **fields):
        fields.setdefault("token", uuid.uuid4().hex)
        return ledger.mutate(self.path, kind, fields)

    def state(self):
        return ledger.snapshot(self.path)

    def opening(self, qty, cost, **fields):
        fields.setdefault("mode", "total")
        fields.setdefault("balances", [])
        return self.write("opening", date=self.first, qty=qty, cost=cost, **fields)

    def pack(self, size, price):
        return self.write("pack", name=f"{size} 枚装", size=size, price=price)["id"]

    def deliver(self, pack, count=1, **fields):
        fields.setdefault("date", self.today)
        return self.write("delivery", store_id=self.store, lines=[{"pack_id": pack, "count": count}],
                          freight="0", **fields)

    def test_one_opening_persists_and_can_retry_after_later_transactions(self):
        self.assertIsNone(self.state()["opening"])
        with self.assertRaises(ValueError):
            self.write("purchase", date=self.today, boxes=1, box_price="1", freight="0")
        balances = [{"store_id": self.store, "amount": "120"}]
        args = dict(mode="average", balances=balances, token="固定开账")
        original = self.opening(3, ".335", **args)
        self.write("payment", date=self.today, store_id=self.store, amount="140")
        ledger.initialize(self.path)
        self.assertEqual(original, self.opening(3, ".335", **args))
        with self.assertRaises(ValueError):
            self.opening(4, "1")
        state = self.state()
        self.assertEqual((3, 101, {str(self.store): 12000}), (
            state["opening"]["qty"], state["opening"]["value"], state["opening"]["balances"]))
        self.assertEqual([("payment", 14000)], [(d["kind"], d["amount"]) for d in state["docs"]])

    def test_mixed_delivery_and_restock_keep_original_cost_and_trade_snapshot(self):
        self.opening(180, "72")
        self.write("purchase", date=self.today, boxes=1, box_price="234", freight="18")
        packs = [self.pack(n, p) for n, p in [(20, "18"), (10, "10"), (30, "27")]]
        lines = [{"pack_id": i, "count": n} for i, n in zip(packs, (2, 1, 1))]
        self.write("delivery", date=self.today, store_id=self.store, lines=lines, freight="5")
        self.write("pack", id=packs[0], name="新包装", size=22, price="19")
        self.write("purchase", date=self.first, boxes=1, box_price="170", freight="10")
        self.deliver(packs[1], 10, date=self.first)
        docs = self.state()["docs"]
        self.assertEqual((360, 23400, 1800, 25200), tuple(docs[0][k] for k in ("qty", "amount", "freight", "value")))
        self.assertEqual((80, 7300, 500, 4800), tuple(docs[1][k] for k in ("qty", "amount", "freight", "value")))
        self.assertEqual({"pack_id": packs[0], "name": "20 枚装", "size": 20, "price": 1800, "count": 2},
                         docs[1]["detail"]["lines"][0])
        self.assertEqual((100, 5561, self.first, self.today),
                         (docs[3]["qty"], docs[3]["value"], docs[3]["date"], docs[3]["posted_at"][:10]))

    def test_large_turnover_can_keep_posting_after_1025_stock_cycles(self):
        self.opening(0, "0")
        pack = self.pack(360, "1")
        # 每轮成本都是合法的 2**53 - 1 分，净库存归零，但同类累计会超过 64 位。
        for _ in range(1025):
            self.write("purchase", date=self.today, boxes=1, box_price="90071992547409.91")
            self.deliver(pack)
        self.write("purchase", date=self.today, boxes=1, box_price="0.03")
        self.deliver(pack)
        docs = self.state()["docs"]
        self.assertEqual(len(docs), 2052)
        self.assertEqual(docs[-1]["value"], 3)

    def test_last_delivery_absorbs_rounding(self):
        self.opening(3, "1")
        pack = self.pack(1, "1")
        for _ in range(3):
            self.deliver(pack)
        with self.assertRaises(ValueError):
            self.deliver(pack)
        self.assertEqual([33, 34, 33], [d["value"] for d in self.state()["docs"]])

    def test_stale_preview_and_insufficient_inventory_leave_no_document(self):
        self.opening(29, "29")
        p20, p10 = self.pack(20, "18"), self.pack(10, "10")
        lines = [{"pack_id": p20, "count": 1}, {"pack_id": p10, "count": 1}]
        args = dict(date=self.today, store_id=self.store, freight="0")
        with self.assertRaisesRegex(ValueError, "30.*29"):
            self.write("delivery", lines=lines, **args)
        for changed in ({"expected_price": 1700}, {"expected_size": 10}):
            with self.assertRaises(ValueError):
                self.write("delivery", lines=[dict(lines[0], **changed)], **args)
        self.assertEqual([], self.state()["docs"])

    def test_return_validates_line_store_remaining_and_dates(self):
        self.opening(20, "10")
        pack = self.pack(20, "18")
        delivery = self.deliver(pack)["id"]
        b = self.write("store", name="乙店", rule={"type": "month", "days": [15]})["id"]
        args = dict(date=self.today, store_id=self.store, delivery_id=delivery, line_index=0, refund="original")
        self.write("return", qty=6, **args)
        with self.assertRaisesRegex(ValueError, "14"):
            self.write("return", qty=15, **args)
        for invalid in ({"store_id": b}, {"line_index": 1}, {"date": self.first}, {"source": "旧单"}):
            with self.assertRaises(ValueError):
                self.write("return", qty=1, **dict(args, **invalid))
        self.write("payment", date=self.today, store_id=self.store, amount="18")
        self.write("return", qty=4, **args)
        self.write("return", qty=3, date=self.today, store_id=b, source="开账前的手写单", refund="2.70")
        docs = self.state()["docs"]
        self.assertEqual([6, 4, 3], [d["qty"] for d in docs if d["kind"] == "return"])
        self.assertEqual("开账前的手写单", docs[-1]["detail"]["source"])
        self.assertEqual([540, 360, 270], [d["amount"] for d in docs if d["kind"] == "return"])
        self.assertEqual((270, 0, 0), tuple(docs[-1][k] for k in ("amount", "value", "freight")))

    def test_refund_uses_snapshot_and_rounds_split_returns_to_original_price(self):
        self.opening(3, "0.60")
        pack = self.pack(3, "1")
        delivery = self.deliver(pack)["id"]
        self.write("pack", id=pack, name="三枚装", size=3, price="2")
        args = dict(store_id=self.store, date=self.today, qty=1, delivery_id=delivery, line_index=0)
        first = self.write("return", refund="original", token="退款重试", **args)
        self.assertEqual(first, self.write("return", refund="original", token="退款重试", **args))
        with self.assertRaisesRegex(ValueError, "重新核对"):
            self.write("return", refund="original", quoted_refund=33, **args)
        self.write("return", refund="original", **args)
        self.write("return", refund="original", **args)
        self.assertEqual([33, 34, 33], [d["amount"] for d in self.state()["docs"] if d["kind"] == "return"])

    def test_actual_refund_override_and_missing_historical_amount(self):
        self.opening(10, "2")
        delivery = self.deliver(self.pack(10, "5"))["id"]
        args = dict(store_id=self.store, date=self.today, qty=2)
        for invalid in (None, "original", "-1", "1.001"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.write("return", source="纸质单", refund=invalid, **args)
        self.write("return", delivery_id=delivery, line_index=0, refund="0.95", **args)
        self.assertEqual(self.state()["docs"][-1]["amount"], 95)

    def test_supplement_legacy_disposal_once_without_recounting_eggs(self):
        self.opening(20, "10")
        with sqlite3.connect(self.path) as db:
            old = db.execute("""INSERT INTO docs(kind,date,posted_at,store_id,qty,value,amount,freight,detail)
                VALUES ('return',?,?,?,3,0,0,0,'{"source":"旧单","delivery_id":null,"line_index":null}')""",
                (self.first, self.first, self.store)).lastrowid
        args = dict(date=self.today, store_id=self.store, return_id=old, refund="1.25")
        saved = self.write("refund", token="历史实退", **args)
        self.assertEqual(saved, self.write("refund", token="历史实退", **args))
        with self.assertRaisesRegex(ValueError, "已登记"):
            self.write("refund", **args)
        new = self.write("return", qty=1, store_id=self.store, source="另一张单", date=self.today, refund="0")
        with self.assertRaises(ValueError):
            self.write("refund", **dict(args, return_id=new["id"]))
        state = self.state()
        self.assertEqual(0, state["docs"][0]["amount"])
        result = overview(state, self.first, self.today)
        self.assertEqual((4, 125, -125), tuple(result["totals"][k] for k in ("waste", "refunds", "profit")))
        self.assertEqual((20, 1000, 0), tuple(result[k] for k in ("qty", "value", "due")))
        self.assertEqual(0, overview(state, self.first, self.first)["totals"]["refunds"])
        current = statement(state, self.store, self.today)
        self.assertEqual((125, 0), (current["refunds"], current["closing"]))

    def test_rejects_invalid_numbers_dates_and_duplicate_balances_atomically(self):
        for qty, cost, mode in [(0, ".01", "total"), (0, "1", "average"), (1, "", "total"),
                                (1, "NaN", "total"), (1, "1e10000", "average"), (1, ".001", "total"),
                                (True, "1", "total"), (2**64, "0", "total")]:
            with self.subTest(qty=qty, cost=cost), self.assertRaises(ValueError):
                self.opening(qty, cost, mode=mode)
        balance = {"store_id": self.store, "amount": "1"}
        with self.assertRaises(ValueError):
            self.opening(1, "1", balances=[balance, balance])
        self.opening(0, "0")
        for day in ("2000-01-01", "2001-02-29", "2999-01-01"):
            with self.assertRaises(ValueError):
                self.write("payment", date=day, store_id=self.store, amount="12")
        for boxes in (0, -1, 1.5, True, 2**62):
            with self.assertRaises(ValueError):
                self.write("purchase", date=self.today, boxes=boxes, box_price="1", freight="0")
        self.assertEqual([], self.state()["docs"])

    def test_concurrent_clients_cannot_sell_last_pack_twice(self):
        self.opening(10, "1")
        pack = self.pack(10, "5")
        start = threading.Barrier(2)
        def attempt():
            start.wait(timeout=5)
            try:
                return self.deliver(pack)
            except ValueError:
                return None
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            outcomes = [f.result() for f in [pool.submit(attempt), pool.submit(attempt)]]
        self.assertEqual(1, sum(v is not None for v in outcomes))
        self.assertEqual([500], [d["amount"] for d in self.state()["docs"]])

    def test_retried_document_cannot_double_post_or_change_payload(self):
        self.opening(1, "0")
        pack = self.pack(1, "1")
        result = self.deliver(pack, token="同一单")
        self.assertEqual(result, self.deliver(pack, token="同一单"))
        with self.assertRaises(ValueError):
            self.deliver(pack, count=2, token="同一单")
        self.assertEqual(1, len(self.state()["docs"]))

    def test_rule_takes_effect_after_current_period_and_preserves_history(self):
        self.opening(0, "0")
        rule = {"type": "month", "days": [15, 31]}
        self.write("rule", store_id=self.store, rule=rule)
        rules = self.state()["stores"][0]["rules"]
        today = dt.date.today()
        expected = (today.replace(day=28) + dt.timedelta(days=4)).replace(day=1)
        self.assertEqual(["0001-01-01", expected.isoformat()], [r["effective"] for r in rules])
        self.assertEqual([[31], [15, 31]], [r["days"] for r in rules])

    def test_maximum_calendar_period_has_no_successor(self):
        self.write("rule", store_id=self.store, rule={"type": "interval", "days": 3652059, "anchor": self.today})
        self.opening(0, "0")
        with self.assertRaises(ValueError):
            self.write("rule", store_id=self.store, rule={"type": "month", "days": [15]})
        self.assertEqual(1, len(self.state()["stores"][0]["rules"]))

    def test_concurrent_returns_cannot_exceed_same_line(self):
        self.opening(10, "1")
        delivery = self.deliver(self.pack(10, "5"))["id"]
        start = threading.Barrier(2)
        def attempt():
            start.wait(timeout=5)
            try:
                return self.write("return", date=self.today, store_id=self.store, qty=6,
                                  delivery_id=delivery, line_index=0, refund="original")
            except ValueError:
                return None
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            outcomes = [f.result() for f in [pool.submit(attempt), pool.submit(attempt)]]
        self.assertEqual(1, sum(v is not None for v in outcomes))
        self.assertEqual([6], [d["qty"] for d in self.state()["docs"] if d["kind"] == "return"])
