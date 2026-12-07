"""本机鸡蛋账本。金额以分、数量以枚保存，按确认顺序结转成本。"""

import datetime as dt
import json
import re
import sqlite3
from contextlib import closing
from fractions import Fraction

import db as database
from periods import normalize_rule, parse_day, period_for


# 网页端的整数也须能精确表示。
MAX_INTEGER = 2**53 - 1


class SubmissionConflict(ValueError):
    """同次提交已成功，返回原记录供界面核对。"""

    def __init__(self, previous):
        super().__init__("上次提交已保存，本次修改未另行入账")
        self.previous = previous


def initialize(path):
    database.initialize(path)


def _encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def snapshot(path):
    with closing(database.connect(path)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        opening = db.execute("SELECT date, qty, value, balances, posted_at FROM opening").fetchone()
        balances = json.loads(opening["balances"]) if opening else {}
        packs = [dict(row) for row in db.execute("SELECT * FROM packs ORDER BY id")]
        docs = [dict(row, detail=json.loads(row["detail"])) for row in
                db.execute("SELECT * FROM docs ORDER BY id")]
        used_stores = {doc["store_id"] for doc in docs}
        stores = [dict(row, rules=json.loads(row["rules"]), archived=bool(row["archived"]),
                       can_delete=row["id"] not in used_stores and balances.get(str(row["id"]), 0) == 0)
                  for row in db.execute("SELECT * FROM stores ORDER BY id")]
        return {"opening": dict(opening, balances=balances) if opening else None,
                "stores": stores, "packs": packs, "docs": docs}


def _integer(value, label, minimum=1):
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,16}", value):
        value = int(value)
    if type(value) is not int or not minimum <= value <= MAX_INTEGER:
        raise ValueError(f"{label}须为{minimum}至{MAX_INTEGER}的整数")
    return value


def _text(value, label):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"请填写{label}")
    return value.strip()


def _cost(value, label, multiplier=None):
    if type(value) is int:
        value = str(value)
    if not isinstance(value, str) or len(value) > 64 or not re.fullmatch(r"(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)", value):
        raise ValueError(f"{label}须为非负十进制金额")
    cents = Fraction(value) * 100
    if multiplier is None:
        if cents.denominator != 1:
            raise ValueError(f"{label}最多精确到分")
    else:
        if multiplier == 0 and cents != 0:
            raise ValueError("零枚期初库存须填写零成本")
        cents *= multiplier
    rounded = (2 * cents.numerator + cents.denominator) // (2 * cents.denominator)
    return _integer(rounded, label, 0)


def _date(value, today):
    parse_day(value)
    if value > today:
        raise ValueError("业务日期不能晚于今天")
    return value


def _store(db, value, *, require_active=False):
    store_id = _integer(value, "超市编号")
    row = db.execute("SELECT id, rules, archived FROM stores WHERE id=?", (store_id,)).fetchone()
    if not row:
        raise ValueError("超市不存在")
    if require_active and row["archived"]:
        raise ValueError("该超市已停用，如需补录单据请先重新启用")
    return row


def _list(value, label):
    if not isinstance(value, list) or any(not isinstance(row, dict) for row in value):
        raise ValueError(f"{label}格式无效")
    return value


def _delete_store(db, store_id):
    key = str(store_id)
    opening = db.execute("SELECT balances FROM opening").fetchone()
    balances = json.loads(opening["balances"]) if opening else {}
    if balances.get(key, 0) != 0 or db.execute("SELECT 1 FROM docs WHERE store_id=? LIMIT 1", (store_id,)).fetchone():
        raise ValueError("该超市已有业务记录或期初欠款，不能删除，可改为停用")
    if key in balances:
        del balances[key]
        db.execute("UPDATE opening SET balances=? WHERE id=1", (_encode(balances),))
    db.execute("DELETE FROM stores WHERE id=?", (store_id,))


def _next_catalog_id(db, kind):
    table = {"pack": "packs", "store": "stores"}[kind]
    highest = db.execute(f"SELECT COALESCE(MAX(id), 0) FROM {table}").fetchone()[0]
    # 删除回执与目录写入在同一写事务内持久化，防止旧表单指向新资料。
    prefix = f'["{kind}_delete",'
    receipts = db.execute("SELECT result FROM requests WHERE substr(payload, 1, ?) = ?", (len(prefix), prefix))
    for row in receipts:
        highest = max(highest, json.loads(row["result"])["id"])
    return _integer(highest + 1, "资料编号")


def _catalog(db, kind, data, today):
    if kind == "pack_delete":
        pack_id = _integer(data.get("id"), "包装编号")
        if not db.execute("DELETE FROM packs WHERE id=?", (pack_id,)).rowcount:
            raise ValueError("包装不存在")
        return pack_id

    if kind in ("store_delete", "store_archive") or (kind == "store" and data.get("id") is not None):
        store_id = _store(db, data.get("id"))["id"]
        if kind == "store_delete":
            _delete_store(db, store_id)
        elif kind == "store_archive":
            if type(data.get("archived")) is not bool:
                raise ValueError("停用状态须为布尔值")
            db.execute("UPDATE stores SET archived=? WHERE id=?", (int(data["archived"]), store_id))
        else:
            name = _text(data.get("name"), "超市名称")
            db.execute("UPDATE stores SET name=? WHERE id=?", (name, store_id))
        return store_id

    if kind == "pack":
        name = _text(data.get("name"), "包装名称")
        size = _integer(data.get("size"), "每包枚数")
        price = _cost(data.get("price"), "每包售价")
        if data.get("id") is None:
            return db.execute("INSERT INTO packs (id,name,size,price) VALUES (?,?,?,?)",
                              (_next_catalog_id(db, kind), name, size, price)).lastrowid
        pack_id = _integer(data["id"], "包装编号")
        cur = db.execute("UPDATE packs SET name=?,size=?,price=? WHERE id=?", (name, size, price, pack_id))
        if not cur.rowcount:
            raise ValueError("包装不存在")
        return pack_id

    if not isinstance(data.get("rule"), dict):
        raise ValueError("请填写超市结算规则")
    rule = normalize_rule(data["rule"])
    effective = "0001-01-01"
    if kind == "store":
        name = _text(data.get("name"), "超市名称")
        rules = _encode([dict(rule, effective=effective)])
        return db.execute("INSERT INTO stores (id,name,rules) VALUES (?,?,?)",
                          (_next_catalog_id(db, kind), name, rules)).lastrowid

    store = _store(db, data.get("store_id"))
    rules = json.loads(store["rules"])
    opening = db.execute("SELECT date FROM opening").fetchone()
    if opening:
        _, end = period_for(rules, today, opening["date"])
        if end == dt.date.max.isoformat():
            raise ValueError("当前结算期间已达日期上限，无法安排下一期")
        effective = (dt.date.fromisoformat(end) + dt.timedelta(days=1)).isoformat()
    rules = [r for r in rules if r["effective"] < effective]
    rules.append(dict(rule, effective=effective))
    db.execute("UPDATE stores SET rules=? WHERE id=?", (_encode(rules), store["id"]))
    return store["id"]


def _open(db, data, day, posted):
    if db.execute("SELECT 1 FROM opening").fetchone():
        raise ValueError("账本已开账")
    qty = _integer(data.get("qty"), "期初枚数", 0)
    if data.get("mode") not in ("total", "average"):
        raise ValueError("请选择期初成本输入方式")
    value = _cost(data.get("cost"), "期初成本", qty if data["mode"] == "average" else None)
    if qty == 0 and value:
        raise ValueError("零枚期初库存须填写零成本")
    balances = {}
    for line in _list(data.get("balances", []), "期初欠款"):
        amount = _cost(line.get("amount"), "期初欠款")
        key = str(_store(db, line.get("store_id"), require_active=amount != 0)["id"])
        if key in balances:
            raise ValueError("同一超市只能录入一笔期初欠款")
        balances[key] = amount
    db.execute("INSERT INTO opening (id,date,posted_at,qty,value,balances) VALUES (1,?,?,?,?,?)",
               (day, posted, qty, value, _encode(balances)))
    return 1


def _stock(db, opening):
    # 按入账顺序抵消进出，避免索引按种类分组扫描时整数 SUM 中途溢出。
    qty, value = db.execute("""
        SELECT COALESCE(SUM(CASE kind WHEN 'purchase' THEN qty ELSE -qty END),0),
               COALESCE(SUM(CASE kind WHEN 'purchase' THEN value ELSE -value END),0)
        FROM docs NOT INDEXED WHERE kind IN ('purchase','delivery')
    """).fetchone()
    return opening["qty"] + qty, opening["value"] + value


def _delivery(db, data, stock_qty, stock_value):
    qty = amount = 0
    lines = []
    for item in _list(data.get("lines"), "送货明细"):
        pack_id = _integer(item.get("pack_id"), "包装编号")
        count = _integer(item.get("count"), "包数")
        pack = db.execute("SELECT * FROM packs WHERE id=?", (pack_id,)).fetchone()
        if not pack:
            raise ValueError("包装不存在")
        if item.get("price") is None:
            price = pack["price"]
            preview_fields = ("price", "size")
        else:
            price = _cost(item["price"], "成交包价")
            preview_fields = ("size",)
        for field in preview_fields:
            key = "expected_" + field
            if key in item and _integer(item[key], "预览规格或售价", 0) != pack[field]:
                raise ValueError("包装规格或售价已有修改，请重新核对送货单")
        qty += pack["size"] * count
        amount += price * count
        lines.append({"pack_id": pack_id, "name": pack["name"], "size": pack["size"],
                      "price": price, "count": count})
    if not lines:
        raise ValueError("至少选择一行送货包装")
    if qty > stock_qty:
        raise ValueError(f"本单需要 {qty} 枚，可用 {stock_qty} 枚")
    _integer(amount, "送货总额", 0)
    value = (2 * stock_value * qty + stock_qty) // (2 * stock_qty)
    return qty, value, amount, {"lines": lines}


def _return_entry(db, data, store_id, day, qty):
    refund = data.get("refund")
    if data.get("delivery_id") is None:
        if data.get("line_index") is not None:
            raise ValueError("请同时选择原送货单和明细行")
        source = _text(data.get("source"), "开账前历史来源")
        return _cost(refund, "实际退款金额"), {"delivery_id": None, "line_index": None,
                                          "source": source, "refund_basis": "actual"}
    if data.get("source"):
        raise ValueError("每笔销毁只能选择一种来源")
    delivery_id = _integer(data["delivery_id"], "送货单编号")
    index = _integer(data.get("line_index"), "送货行号", 0)
    doc = db.execute("SELECT date,detail FROM docs WHERE kind='delivery' AND id=? AND store_id=?",
                     (delivery_id, store_id)).fetchone()
    if not doc:
        raise ValueError("请选择该超市的原送货单")
    if day < doc["date"]:
        raise ValueError("退款日期不能早于原送货日")
    lines = json.loads(doc["detail"])["lines"]
    if index >= len(lines):
        raise ValueError("原送货明细行不存在")
    line = lines[index]
    returned = 0
    for prior in db.execute("SELECT qty,detail FROM docs WHERE kind='return' AND store_id=?", (store_id,)):
        detail = json.loads(prior["detail"])
        if detail["delivery_id"] == delivery_id and detail["line_index"] == index:
            returned += prior["qty"]
    available = line["size"] * line["count"] - returned
    if qty > available:
        raise ValueError(f"该行最多可登记 {available} 枚")
    detail = {"delivery_id": delivery_id, "line_index": index, "source": None, "refund_basis": "actual"}
    if refund == "original":
        def cumulative(eggs):
            return (2 * eggs * line["price"] + line["size"]) // (2 * line["size"])

        amount = cumulative(returned + qty) - cumulative(returned)
        if "quoted_refund" in data and _integer(data["quoted_refund"], "核对金额", 0) != amount:
            raise ValueError("按原单折算的退款金额已变化，请刷新并重新核对")
        detail["refund_basis"] = "original"
    else:
        amount = _cost(refund, "实际退款金额")
    return amount, detail


def _document(db, kind, data, day, posted):
    opening = db.execute("SELECT date,qty,value FROM opening").fetchone()
    if not opening:
        raise ValueError("请先确认开账")
    if day < opening["date"]:
        raise ValueError("业务日期不能早于启用日")
    store_id = None if kind == "purchase" else _store(db, data.get("store_id"), require_active=True)["id"]
    qty = value = amount = freight = 0
    detail = {}
    if kind in ("purchase", "delivery"):
        freight = _cost(data.get("freight", "0"), "运费")
        stock_qty, stock_value = _stock(db, opening)
        if kind == "purchase":
            boxes = _integer(data.get("boxes"), "采购箱数")
            price = _cost(data.get("box_price"), "每箱进价")
            qty = boxes * 360
            amount = boxes * price
            value = amount + freight
            _integer(stock_qty + qty, "入库后枚数")
            _integer(stock_value + value, "入库后价值", 0)
            detail = {"boxes": boxes, "box_price": price}
        else:
            qty, value, amount, detail = _delivery(db, data, stock_qty, stock_value)
    elif kind == "payment":
        amount = _cost(data.get("amount"), "实收金额")
        if not amount:
            raise ValueError("实收金额须大于零")
    elif kind == "return":
        qty = _integer(data.get("qty"), "销毁枚数")
        amount, detail = _return_entry(db, data, store_id, day, qty)
    elif kind == "refund":
        return_id = _integer(data.get("return_id"), "原销毁单编号")
        old = db.execute("SELECT date,detail FROM docs WHERE id=? AND kind='return' AND store_id=?",
                         (return_id, store_id)).fetchone()
        if not old or "refund_basis" in json.loads(old["detail"]):
            raise ValueError("请选择该店一张尚未登记退款的旧销毁单")
        if day < old["date"]:
            raise ValueError("退款日期不能早于原销毁日期")
        refunds = db.execute("SELECT detail FROM docs WHERE kind='refund' AND store_id=?", (store_id,))
        if any(json.loads(row["detail"])["return_id"] == return_id for row in refunds):
            raise ValueError("该销毁单已登记退款")
        amount = _cost(data.get("refund"), "实际退款金额")
        detail = {"return_id": return_id}
    return db.execute("""
        INSERT INTO docs (kind,date,posted_at,store_id,qty,value,amount,freight,detail)
        VALUES (?,?,?,?,?,?,?,?,?)
    """, (kind, day, posted, store_id, qty, value, amount, freight, _encode(detail))).lastrowid


def mutate(path, kind, data):
    if not isinstance(data, dict):
        raise ValueError("提交内容格式无效")
    token = _text(data.get("token"), "提交标识")
    payload = _encode([kind, data])
    with closing(database.connect(path)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN IMMEDIATE")
        previous = db.execute("SELECT payload,result FROM requests WHERE token=?", (token,)).fetchone()
        if previous:
            if previous["payload"] != payload:
                raise SubmissionConflict(json.loads(previous["result"]))
            return json.loads(previous["result"])
        posted = dt.datetime.now().astimezone().isoformat()
        today = posted[:10]
        if kind in ("store", "store_delete", "store_archive", "pack", "pack_delete", "rule"):
            record_id = _catalog(db, kind, data, today)
        elif kind in ("opening", "purchase", "delivery", "payment", "return", "refund"):
            day = _date(data.get("date"), today)
            if kind == "opening":
                record_id = _open(db, data, day, posted)
            else:
                record_id = _document(db, kind, data, day, posted)
        else:
            raise ValueError("业务类型无效")
        result = {"id": record_id}
        db.execute("INSERT INTO requests (token,payload,result) VALUES (?,?,?)", (token, payload, _encode(result)))
        return result
