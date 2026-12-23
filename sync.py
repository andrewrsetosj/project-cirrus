"""Work out which brokerage transactions Cirrus does not have yet.

Pure functions over plain dicts, like analytics.py: app.py fetches the rows and
Plaid's data, hands them in, and writes only what the user approves.

Brokerage feeds are not complete (E*TRADE via Plaid has been seen to drop fills),
and what Cirrus holds was typed in by hand, so nothing here trusts either side:
trades are matched on dollars, and the result is checked against the share counts
the brokerage says are held.
"""
import re
from collections import defaultdict
from datetime import date

MONEY_TOL = 0.05      # fills are rounded one by one, hand entries once
SHARE_TOL = 0.0005
DATE_SLACK = 4        # days a hand-entered date may be off and still be the same event

# E*TRADE reports dividends and interest as plain cash deposits; the wording is
# all that sets them apart from money the user moved in.
_INCOME = re.compile(r'\bREC \d|\bPAY \d|PRIVATE BANK|DIVIDEND|INTEREST', re.I)


def classify(t):
    """'buy', 'sell', 'income', 'deposit', or None for what Cirrus doesn't track."""
    kind, ticker = t['type'], t['ticker']
    if kind in ('buy', 'sell'):
        # sweeping cash in and out of a money-market fund is not a trade
        return kind if ticker and not t.get('cash_like') else None
    if abs(t['cash']) < 0.005:
        return None
    # An account moving between brokerages is neither money in nor money out, and
    # its cash leg is not reported with a dependable sign.
    if 'TRANSFER OF ASSETS' in t['name'].upper():
        return None
    if kind == 'transfer':
        return None if ticker else 'deposit'
    if kind == 'cash':
        if t['subtype'] in ('dividend', 'interest') or _INCOME.search(t['name']):
            return 'income'
        if t['subtype'] in ('deposit', 'withdrawal', 'contribution'):
            return 'deposit'
    return None


def _days_apart(a, b):
    return abs((date.fromisoformat(a) - date.fromisoformat(b)).days)


def _group(txns):
    """One item per cash movement, and one per symbol, side and day for trades:
    an order fills in pieces, and Cirrus records the order."""
    trades, cash = {}, []
    for t in txns:
        kind = classify(t)
        if kind in ('buy', 'sell'):
            g = trades.setdefault((kind, t['date'], t['ticker']), {
                'kind': kind, 'date': t['date'], 'symbol': t['ticker'],
                'shares': 0.0, 'amount': 0.0, 'name': ''})
            g['shares'] = round(g['shares'] + abs(t['quantity']), 8)
            g['amount'] = round(g['amount'] + abs(t['cash']), 2)
        elif kind:
            cash.append({'kind': kind, 'date': t['date'], 'symbol': '', 'shares': 0.0,
                         'amount': round(t['cash'], 2), 'name': t['name']})
    items, seen = list(trades.values()) + cash, defaultdict(int)
    for g in items:
        key = f"{g['kind']}|{g['date']}|{g['symbol']}|{g['amount']:.2f}"
        seen[key] += 1
        g['key'] = key if seen[key] == 1 else f'{key}#{seen[key]}'
    return items


def _recorded(positions, trades, contributions, income):
    """[(kind, symbol, date, amount)] already in Cirrus. Lots sold in pieces sum
    back to the original purchase; dollars, unlike shares, survive a split."""
    day = defaultdict(float)
    for lot in list(positions) + list(trades):
        day['buy', lot['symbol'], lot['open_date']] += lot['total_buy']
    for t in trades:
        day['sell', t['symbol'], t['close_date']] += t['total_sell']
    out = [(*k, v) for k, v in day.items()]
    out += [('deposit', '', c['date'], c['amount']) for c in contributions]
    out += [('income', '', e['date'], e['amount']) for e in income]
    return out


def _match(items, recorded):
    """Pair items with what Cirrus has, same day first and then nearby days.
    Returns the unpaired items and the unpaired records."""
    left = list(recorded)
    for slack in (0, DATE_SLACK):
        unpaired = []
        for g in items:
            hits = [r for r in left if r[0] == g['kind'] and r[1] == g['symbol']
                    and abs(r[3] - g['amount']) <= MONEY_TOL and _days_apart(r[2], g['date']) <= slack]
            if hits:
                left.remove(min(hits, key=lambda r: _days_apart(r[2], g['date'])))
            else:
                unpaired.append(g)
        items = unpaired
    return items, left


def _order(g):
    """Chronological, buys first within a day so a same-day sale finds its lot."""
    return g['date'], g['kind'] == 'sell', g['symbol']


def _split_factor(splits, symbol, date):
    factor = 1.0
    for day, ratio in (splits.get(symbol) or {}).items():
        if day > date:
            factor *= ratio
    return factor


def propose(txns, holdings, positions, trades, contributions, income, ignored=(), splits=None):
    """What to offer for import.

    Each item carries `blocked` (why it cannot be imported, or None) and
    `selected` (whether to tick it by default). `holdings` lists symbols whose
    share count would not equal the brokerage's after importing; their trades
    start unticked, because some transaction is missing or wrong.
    """
    splits = splits or {}
    grouped = _group(txns)
    items, left = _match(grouped, _recorded(positions, trades, contributions, income))
    items.sort(key=_order)

    # Anything older than the newest entry of its kind was probably left out on
    # purpose, so it is listed but never ticked.
    newest = {
        'trade':   max([p['open_date'] for p in positions] + [t['close_date'] for t in trades], default=''),
        'deposit': max([c['date'] for c in contributions], default=''),
        'income':  max([e['date'] for e in income], default=''),
    }
    same_day = {(r[0], r[1], r[2]): r[3] for r in left if r[0] in ('buy', 'sell')}

    lots = defaultdict(list)      # symbol -> [[open_date, shares in today's terms]]
    for p in sorted(positions, key=lambda p: p['open_date']):
        factor = _split_factor(splits, p['symbol'], p.get('shares_as_of') or p['open_date'])
        lots[p['symbol']].append([p['open_date'], p['shares'] * factor])

    for g in items:
        g['ignored'] = g['key'] in ignored
        g['blocked'] = None
        is_trade = g['kind'] in ('buy', 'sell')
        recent = g['date'] >= newest['trade' if is_trade else g['kind']]
        if is_trade:
            have   = same_day.get((g['kind'], g['symbol'], g['date']))
            factor = _split_factor(splits, g['symbol'], g['date'])
            held   = [lot for lot in lots[g['symbol']] if lot[0] <= g['date']]
            if have is not None:
                g['blocked'] = f"Cirrus already has ${have:,.2f} for this day; fix it by hand"
            elif g['kind'] == 'sell' and factor != 1:
                g['blocked'] = 'the stock has split since; enter it by hand'
            elif g['kind'] == 'sell' and g['shares'] - sum(lot[1] for lot in held) > SHARE_TOL:
                g['blocked'] = 'Cirrus had no lot this large to sell on that date'
            elif recent and not g['ignored']:
                if g['kind'] == 'buy':
                    lots[g['symbol']].append([g['date'], g['shares'] * factor])
                else:
                    need = g['shares']
                    for lot in held:
                        take = min(need, lot[1])
                        lot[1] -= take
                        need   -= take
        g['selected'] = recent and not g['blocked'] and not g['ignored']

    broker = defaultdict(float)
    for h in holdings:
        if h['ticker'] and not h.get('cash_like'):
            broker[h['ticker']] += h['quantity']
    off = []
    for symbol in sorted(set(broker) | set(lots)):
        expected = sum(lot[1] for lot in lots[symbol])
        if abs(expected - broker[symbol]) > SHARE_TOL:
            off.append({'symbol': symbol, 'cirrus': round(expected, 4), 'broker': round(broker[symbol], 4)})
    unsure = {h['symbol'] for h in off}
    for g in items:
        if g['symbol'] in unsure:
            g['selected'] = False

    return {'items': items, 'holdings': off, 'recorded': len(grouped) - len(items)}
