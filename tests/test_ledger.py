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

    def test_trade_price_is_per_line_and_original_return_survives_pack_deletion(self):
        self.opening(180, "72")
        pack = self.pack(30, "15.50")
        args = dict(date=self.today, store_id=self.store)
        def line(count, **fields):
            return dict(pack_id=pack, count=count, expected_size=30, **fields)
        delivery = self.write("delivery", lines=[line(2, price="14.00", expected_price=1200),
                                                  line(1, price="15.00"), line(1, price=0)], **args)["id"]
        self.write("delivery", lines=[line(1), line(1, price=None, expected_price=1550)], **args)
        state = self.state()
        self.assertEqual(state["packs"][0]["price"], 1550)
        first, second = state["docs"]
        self.assertEqual([d["amount"] for d in (first, second)], [4300, 3100])
        self.assertEqual([l["price"] for l in first["detail"]["lines"]], [1400, 1500, 0])
        self.assertEqual([l["price"] for l in second["detail"]["lines"]], [1550, 1550])
        self.write("pack_delete", id=pack)
        self.write("return", delivery_id=delivery, line_index=1, qty=10, refund="original", quoted_refund=500, **args)
        self.write("return", delivery_id=delivery, line_index=2, qty=30, refund="original", **args)
        self.assertEqual([d["amount"] for d in self.state()["docs"][-2:]], [500, 0])

    def test_invalid_line_prices_totals_and_stale_previews_are_atomic(self):
        self.opening(30, "5")
        pack = self.pack(1, "2.00")
        args = dict(store_id=self.store, date=self.today)
        line = dict(pack_id=pack, count=1)
        before = self.state()
        cases = [({"price": v}, "成交包价") for v in ("-0.01", "", "两元", "1.001", True, 1.25, "90071992547409.92")]
        cases += [({"price": "90071992547409.91"}, "送货总额"),
                  ({"expected_size": 2, "price": "1"}, "规格"),
                  ({"expected_size": False, "price": "1"}, "规格"),
                  ({"expected_price": 199}, "售价"), ({"expected_price": 199, "price": None}, "售价")]
        for fields, reason in cases:
            with self.subTest(fields=fields), self.assertRaisesRegex(ValueError, reason):
                self.write("delivery", lines=[line, dict(line, **fields)], **args)
        self.assertEqual(self.state(), before)
        self.write("delivery", lines=[dict(line, price="90071992547409.91")], **args)
        self.assertEqual(self.state()["docs"][0]["amount"], 9007199254740991)

    def test_archived_store_accepts_only_zero_opening_balance(self):
        other = self.write("store", name="乙店", rule={"type": "month", "days": [31]})["id"]
        self.write("store_archive", id=self.store, archived=True)
        def balances(store_id, amount):
            return [{"store_id": other, "amount": "1.23"}, {"store_id": store_id, "amount": amount}]
        with self.assertRaisesRegex(ValueError, "重新启用"):
            self.opening(0, "0", balances=balances(self.store, ".01"), token="期初")
        with self.assertRaisesRegex(ValueError, "超市不存在"):
            self.opening(0, "0", balances=balances(999, "0"), token="期初")
        self.assertIsNone(self.state()["opening"])
        self.opening(0, "0", balances=balances(self.store, "0.00"), token="期初")
        self.assertEqual(self.state()["opening"]["balances"], {str(self.store): 0, str(other): 123})

    def test_archive_blocks_all_new_documents_but_allows_replay_and_reactivation(self):
        self.opening(90, "36")
        pack = self.pack(30, "15.50")
        first = self.deliver(pack, token="已送达")
        old = self.legacy_disposal()
        self.write("store_archive", id=self.store, archived=True)
        before = self.state()
        self.assertEqual(self.deliver(pack, token="已送达"), first)
        args = dict(store_id=self.store, date=self.today)
        actions = [("delivery", dict(lines=[dict(pack_id=pack, count=1)])), ("payment", dict(amount="1.25")),
                   ("return", dict(qty=10, delivery_id=first["id"], line_index=0, refund="original")),
                   ("return", dict(qty=1, source="旧单", refund="0")), ("refund", dict(return_id=old, refund="1"))]
        for i, (action, fields) in enumerate(actions):
            with self.subTest(action=action, fields=fields), self.assertRaisesRegex(ValueError, "该超市已停用，如需补录单据请先重新启用"):
                self.write(action, **args, **fields, token=f"单据{i}")
        self.assertEqual(self.state(), before)
        self.write("store_archive", id=self.store, archived=False)
        for i, (action, fields) in enumerate(actions):
            self.write(action, **args, **fields, token=f"单据{i}")
        self.assertEqual([d["kind"] for d in self.state()["docs"][2:]], [action for action, _ in actions])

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

    def legacy_disposal(self):
        with sqlite3.connect(self.path) as db:
            return db.execute("""INSERT INTO docs(kind,date,posted_at,store_id,qty,value,amount,freight,detail)
                VALUES ('return',?,?,?,3,0,0,0,'{"source":"旧单","delivery_id":null,"line_index":null}')""",
                (self.first, self.first, self.store)).lastrowid

    def test_supplement_legacy_disposal_once_without_recounting_eggs(self):
        self.opening(20, "10")
        args = dict(date=self.today, store_id=self.store, return_id=self.legacy_disposal(), refund="1.25")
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

    def test_rename_changes_only_name_even_when_archived(self):
        self.opening(30, "12")
        delivery = self.deliver(self.pack(30, "143"))["id"]
        self.write("rule", store_id=self.store, rule={"type": "month", "days": [15]})
        self.write("store_archive", id=self.store, archived=True)
        before = self.state()
        payload = dict(id=self.store, name=" 苏果旗舰店 ", rule={}, archived=False, token="改名")
        self.assertEqual(self.write("store", **payload), {"id": self.store})
        state = self.state()
        self.assertEqual(state["stores"], [dict(before["stores"][0], name="苏果旗舰店")])
        self.assertIs(state["stores"][0]["archived"], True)
        self.assertIs(state["stores"][0]["can_delete"], False)
        self.assertEqual(state["docs"], before["docs"])
        row, = overview(state, self.first, self.today)["rows"]
        self.assertEqual((row["name"], row["balance"]), ("苏果旗舰店", 14300))
        self.assertEqual(statement(state, self.store, self.today)["docs"], [delivery])
        self.write("store", id=self.store, name="最新名称")
        self.assertEqual(self.write("store", **payload), {"id": self.store})
        with self.assertRaises(ledger.SubmissionConflict):
            self.write("store", **dict(payload, name="另一次修改"))
        self.assertEqual(self.state()["stores"][0]["name"], "最新名称")

    def test_null_store_id_keeps_create_semantics(self):
        created = self.write("store", id=None, name="乙店", rule={"type": "month", "days": [15]})
        self.assertNotEqual(created["id"], self.store)
        self.assertEqual(self.state()["stores"][-1]["name"], "乙店")

    def test_catalog_ids_names_and_archive_flag_are_validated(self):
        before = self.state()
        for store_id in (None, True, 0, -1, 999):
            for action, fields in (("store", {"name": "乙店"}),
                                   ("store_archive", {"archived": True}), ("store_delete", {}), ("pack_delete", {})):
                with self.subTest(action=action, id=store_id), self.assertRaises(ValueError):
                    self.write(action, id=store_id, **fields)
        for name in (None, "", "  "):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "超市名称"):
                self.write("store", id=self.store, name=name)
        for fields in ({}, {"archived": None}, {"archived": 0}, {"archived": 1}, {"archived": "false"}):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                self.write("store_archive", id=self.store, **fields)
        self.assertEqual(self.state(), before)

    def test_delete_store_rechecks_history_and_cleans_only_its_zero_balance(self):
        store, = self.state()["stores"]
        self.assertIs(store.get("can_delete"), True)
        self.assertIs(store.get("archived"), False)
        def create(name):
            return self.write("store", name=name, rule={"type": "month", "days": [31]})["id"]
        empty = create("未开账店")
        self.write("store_delete", id=empty)
        empty, unused, owing, used = (create(name) for name in ("零元店", "无期初店", "欠款店", "已记账店"))
        self.opening(0, "0", balances=[{"store_id": i, "amount": val} for i, val in
                                      ((empty, "0"), (self.store, "0"), (owing, ".01"))])
        self.write("return", date=self.today, store_id=used, qty=1, source="旧单", refund="0")
        state = self.state()
        self.assertEqual({s["id"] for s in state["stores"] if s["can_delete"]}, {empty, unused, self.store})
        for store_id in (owing, used):
            with self.subTest(id=store_id), self.assertRaisesRegex(ValueError, "该超市已有业务记录或期初欠款，不能删除，可改为停用"):
                self.write("store_delete", id=store_id)
        self.assertEqual(self.state(), state)
        for store_id in (empty, unused):
            args = dict(id=store_id, token=f"删除{store_id}")
            self.assertEqual(self.write("store_delete", **args), {"id": store_id})
            self.assertEqual(self.write("store_delete", **args), {"id": store_id})
        after = self.state()
        self.assertEqual(after["opening"], dict(state["opening"], balances={str(self.store): 0, str(owing): 1}))
        self.assertEqual(after["stores"], [s for s in state["stores"] if s["id"] not in (empty, unused)])
        self.assertEqual(after["docs"], state["docs"])

    def test_delete_pack_leaves_history_reports_and_original_returns_intact(self):
        self.opening(30, "12")
        pack = self.pack(30, "15.50")
        delivery = self.deliver(pack)["id"]
        before = self.state()
        args = dict(id=pack, token="删除包装")
        self.assertEqual(self.write("pack_delete", **args), {"id": pack})
        self.assertEqual(self.write("pack_delete", **args), {"id": pack})
        after = self.state()
        self.assertEqual(after, dict(before, packs=[]))
        self.assertEqual(overview(after, self.first, self.today), overview(before, self.first, self.today))
        with self.assertRaisesRegex(ValueError, "包装不存在"):
            self.write("pack_delete", id=pack)
        with self.assertRaisesRegex(ValueError, "包装不存在"):
            self.deliver(pack)
        self.write("return", store_id=self.store, date=self.today, qty=10, delivery_id=delivery,
                   line_index=0, refund="original")
        self.assertEqual(self.state()["docs"][-1]["amount"], 517)

    def test_deleted_store_ids_cannot_route_stale_payments_to_new_stores(self):
        rule = {"type": "month", "days": [31]}
        retired = self.write("store", name="旧店", rule=rule)["id"]
        self.write("store_delete", id=retired)
        self.write("store_delete", id=self.store)
        ledger.initialize(self.path)
        replacement = self.write("store", name="新店", rule=rule)["id"]
        self.assertEqual(replacement, retired + 1)
        self.opening(0, "0")
        for old_id in (self.store, retired):
            with self.assertRaisesRegex(ValueError, "超市不存在"):
                self.write("payment", date=self.today, store_id=old_id, amount="1")
        self.assertEqual(self.state()["docs"], [])

    def test_deleted_pack_ids_cannot_route_stale_deliveries_to_new_packs(self):
        pack = self.pack(30, "15.50")
        self.write("pack_delete", id=pack)
        self.assertEqual(self.pack(30, "15.50"), pack + 1)
        self.opening(30, "12")
        with self.assertRaisesRegex(ValueError, "包装不存在"):
            self.deliver(pack)
        self.assertEqual(self.state()["docs"], [])

    def test_delete_store_racing_first_payment_preserves_referential_integrity(self):
        self.opening(0, "0")
        start = threading.Barrier(2)
        def attempt(action, **fields):
            start.wait(timeout=5)
            try:
                self.write(action, **fields)
                return None
            except ValueError as error:
                return str(error)
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            deletion = pool.submit(attempt, "store_delete", id=self.store)
            payment = pool.submit(attempt, "payment", store_id=self.store, date=self.today, amount="1")
            deleted_error, paid_error = deletion.result(), payment.result()
        state = self.state()
        if deleted_error is None:
            self.assertIn("超市不存在", paid_error)
            self.assertEqual((state["stores"], state["docs"]), ([], []))
        else:
            self.assertIn("停用", deleted_error)
            self.assertIsNone(paid_error)
            self.assertIs(state["stores"][0]["can_delete"], False)
            self.assertEqual([d["store_id"] for d in state["docs"]], [self.store])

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
