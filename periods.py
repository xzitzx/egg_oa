"""按超市规则计算指定业务日所属的闭区间。"""
from calendar import monthrange
from datetime import date, timedelta


def parse_day(value):
    try:
        result = date.fromisoformat(value)
    except (ValueError, TypeError):
        raise ValueError('请输入有效的年月日') from None
    if result.isoformat() != value:
        raise ValueError('日期格式应为 YYYY-MM-DD')
    return result


def normalize_rule(rule):
    if not isinstance(rule, dict):
        raise ValueError('请选择结算周期')
    days = rule.get('days')
    if rule.get('type') == 'month':
        if not isinstance(days, list) or not days or any(type(n) is not int or not 1 <= n <= 31 for n in days):
            raise ValueError('每月结算日应为 1 至 31 日，31 表示月末')
        return {'type': 'month', 'days': sorted(set(days))}
    if rule.get('type') == 'interval':
        if type(days) is not int or not 1 <= days <= date.max.toordinal():
            raise ValueError('结算间隔须为有效的正整数天数')
        anchor = parse_day(rule.get('anchor'))
        return {'type': 'interval', 'days': days, 'anchor': anchor.isoformat()}
    raise ValueError('请选择按月结算或按间隔天数结算')


def period_for(rules, day_string, opening_date):
    day = parse_day(day_string)
    start = parse_day(opening_date)
    if day < start:
        raise ValueError('所选日期早于启用日')
    applicable = [r for r in rules if r['effective'] <= day_string]
    if not applicable:
        raise ValueError('该超市在此日期尚无结算规则')
    rule = max(applicable, key=lambda item: item['effective'])
    start = max(start, parse_day(rule['effective']))
    future = [parse_day(r['effective']) for r in rules if r['effective'] > day_string]
    last = min(future) - timedelta(days=1) if future else date.max
    if rule['type'] == 'interval':
        anchor = parse_day(rule['anchor'])
        if day < anchor:
            end = anchor - timedelta(days=1)
        else:
            period_start = day - timedelta(days=(day - anchor).days % rule['days'])
            start = max(start, period_start)
            end = date.fromordinal(min(date.max.toordinal(), period_start.toordinal() + rule['days'] - 1))
    else:
        stops = []
        current_month = (day.year - 1) * 12 + day.month - 1
        for month_index in range(max(0, current_month - 1), min(9999 * 12, current_month + 2)):
            year_index, month_offset = divmod(month_index, 12)
            year, month = year_index + 1, month_offset + 1
            days_in_month = monthrange(year, month)[1]
            stops.extend(date(year, month, min(n, days_in_month)) for n in rule['days'])
        past = [stop for stop in stops if stop < day]
        if past:
            start = max(start, max(past) + timedelta(days=1))
        end = min((stop for stop in stops if stop >= day), default=date.max)
    return start.isoformat(), min(last, end).isoformat()
