"""Brokerage sync: what is offered, what is held back, and what gets written."""
import pytest

import sync


def txn(kind, date, ticker='', shares=0, cash=0, subtype=None, name='', cash_like=False):
    return {'id': 'x', 'type': kind, 'subtype': subtype or kind, 'date': date, 'ticker': ticker,
            'quantity': -shares if kind == 'sell' else shares, 'cash': cash, 'name': name,
            'price': 0, 'fees': 0, 'cash_like': cash_like}


def hold(ticker, quantity, cash_like=False):
    return {'ticker': ticker, 'quantity': quantity, 'cash_like': cash_like}


def lot(symbol, date, shares, cost, **kw):
    return {'symbol': symbol, 'open_date': date, 'shares': shares, 'total_buy': cost, **kw}


def trade(symbol, opened, closed, shares, cost, proceeds):
    return {**lot(symbol, opened, shares, cost), 'close_date': closed, 'total_sell': proceeds}


def propose(txns, holdings=(), positions=(), trades=(), contributions=(), income=(), **kw):
    return sync.propose(list(txns), list(holdings), list(positions), list(trades),
                        list(contributions), list(income), **kw)


# ── matching ──────────────────────────────────────────────────────────────────

def test_fills_of_one_order_become_one_item():
    out = propose([txn('buy', '2026-12-17', 'COKE', 37, -7867.31), txn('buy', '2026-12-17', 'COKE', 0.574, -122.05)],
                  [hold('COKE', 37.574)])
    [g] = out['items']
    assert (g['shares'], g['amount'], g['selected']) == (37.574, 7989.36, True)
    assert out['holdings'] == []


def test_a_purchase_since_sold_in_pieces_is_recognised():
    out = propose([txn('buy', '2026-12-04', 'ANT', 288.597, -34508.99), txn('sell', '2026-12-04', 'ANT', 288, 34692.19)],
                  [hold('ANT', 0.597)],
                  [lot('ANT', '2026-12-04', 0.597, 71.39)],
                  [trade('ANT', '2026-12-04', '2026-12-04', 288, 34437.60, 34692.19)])
    assert out['items'] == [] and out['recorded'] == 2


def test_an_entry_dated_a_day_off_is_not_offered_again():
    out = propose([txn('buy', '2026-12-01', 'AAPL', 9, -3162.06)], [hold('AAPL', 9)],
                  [lot('AAPL', '2026-12-02', 9, 3162.06)])
    assert out['items'] == []


def test_split_lots_still_match_on_dollars():
    out = propose([txn('buy', '2026-10-13', 'SNDK', 7.386, -10797.22)], [hold('SNDK', 59.088)],
                  [lot('SNDK', '2026-10-13', 59.088, 10797.22, shares_as_of='2026-11-20')],
                  splits={'SNDK': {'2026-11-20': 8.0}})
    assert out['items'] == [] and out['holdings'] == []


def test_two_equal_deposits_need_two_entries():
    out = propose([txn('transfer', '2026-12-01', cash=100), txn('transfer', '2026-12-01', cash=100)],
                  contributions=[{'date': '2026-12-01', 'amount': 100}])
    assert len(out['items']) == 1


# ── classification ────────────────────────────────────────────────────────────

@pytest.mark.parametrize('t, kind', [
    (txn('cash', '2026-08-13', 'CUR:USD', cash=30.24, subtype='deposit', name='APPLE INC REC 08/13/26 PAY 08/13/26'), 'income'),
    (txn('cash', '2026-10-30', 'MSPBNA', cash=0.09, subtype='deposit', name='MORGAN STANLEY PRIVATE BANK NA'), 'income'),
    (txn('cash', '2026-09-10', 'IBM', cash=114.92, subtype='dividend'), 'income'),
    (txn('transfer', '2026-11-30', cash=3161.22, name='ACH DEPOSIT'), 'deposit'),
    (txn('transfer', '2026-07-27', 'AAPL', 112, name='GIFT TFR'), None),
    (txn('cash', '2026-06-03', cash=-23.54, subtype='withdrawal', name='TRANSFER OF ASSETS ACAT RECEIVE (Cash)'), None),
    (txn('buy', '2026-10-14', 'SPAXX', 8894.54, -8894.54, cash_like=True), None),
])
def test_classification(t, kind):
    assert sync.classify(t) == kind


# ── held back ─────────────────────────────────────────────────────────────────

def test_old_sale_never_matches_a_lot_bought_since():
    """The gifted AAPL sold in October must not close the lot bought in December."""
    out = propose([txn('sell', '2026-10-15', 'AAPL', 41, 14125.73)], [hold('AAPL', 50)],
                  [lot('AAPL', '2026-12-02', 50, 17500)])
    [g] = out['items']
    assert g['blocked'] and not g['selected']


def test_missing_fill_is_flagged_and_its_symbol_left_unticked():
    out = propose([txn('buy', '2026-12-18', 'SNDK', 117, -10408.32), txn('buy', '2026-12-18', 'MSFT', 26, -11710.92)],
                  [hold('SNDK', 157), hold('MSFT', 26)])
    assert out['holdings'] == [{'symbol': 'SNDK', 'cirrus': 117, 'broker': 157}]
    assert {g['symbol']: g['selected'] for g in out['items']} == {'SNDK': False, 'MSFT': True}


def test_day_already_partly_recorded_is_blocked():
    out = propose([txn('buy', '2026-12-18', 'SNDK', 157, -13966.72)], [hold('SNDK', 157)],
                  [lot('SNDK', '2026-12-18', 117, 10408.32)])
    assert 'already has $10,408.32' in out['items'][0]['blocked']


def test_older_than_the_newest_entry_is_listed_but_not_ticked():
    out = propose([txn('transfer', '2026-06-01', cash=50), txn('transfer', '2026-12-10', cash=60)],
                  contributions=[{'date': '2026-11-30', 'amount': 3161.22}])
    assert [(g['amount'], g['selected']) for g in out['items']] == [(50, False), (60, True)]


def test_same_day_round_trip_is_importable():
    out = propose([txn('sell', '2026-12-17', 'ANT', 150, 20839.82), txn('buy', '2026-12-17', 'ANT', 150.336, -20013.48)],
                  [hold('ANT', 0.336)])
    assert [(g['kind'], g['selected']) for g in out['items']] == [('buy', True), ('sell', True)]


# ── endpoint ──────────────────────────────────────────────────────────────────

@pytest.fixture
def plaid(app_module, monkeypatch):
    feed = {'txns': [], 'holdings': []}
    app_module._plaid_tokens['brokerage'] = 'token'
    monkeypatch.setattr(app_module, '_plaid_transactions', lambda token: feed['txns'])
    monkeypatch.setattr(app_module, '_plaid_holdings', lambda token: feed['holdings'])
    return feed


def _import(client, keys, **order):
    return client.post('/plaid/sync', json={'account': 'brokerage', 'items': [{'key': k, **order} for k in keys]})


def _offered(client):
    return client.get('/plaid/sync?account=brokerage').get_json()['items']


def test_import_writes_each_kind_once(client, plaid):
    plaid['txns'] = [
        txn('sell', '2026-12-17', 'ANT', 150, 20839.82), txn('buy', '2026-12-17', 'ANT', 150.336, -20013.48),
        txn('transfer', '2026-12-16', cash=500, name='ACH DEPOSIT'),
        txn('cash', '2026-12-15', cash=5.32, subtype='dividend', name='ALPHABET DIVIDEND')]
    plaid['holdings'] = [hold('ANT', 0.336)]
    keys = [g['key'] for g in _offered(client)]

    assert _import(client, keys).get_json() == {'imported': 4}

    [p] = client.get('/positions?account=brokerage').get_json()
    [t] = client.get('/trades?account=brokerage').get_json()
    assert p['shares'] == 0.336 and t['total_sell'] == 20839.82
    assert round(p['total_buy'] + t['total_buy'], 2) == 20013.48
    assert client.get('/contributions?account=brokerage').get_json()[0]['amount'] == 500
    assert client.get('/income?account=brokerage').get_json()[0]['amount'] == 5.32
    assert _offered(client) == []                                     # nothing left to offer
    assert _import(client, keys).status_code == 409                   # and no second import


def test_viewing_the_proposal_saves_nothing(client, plaid):
    plaid['txns'], plaid['holdings'] = [txn('buy', '2026-12-17', 'COKE', 1, -212)], [hold('COKE', 1)]
    _offered(client)
    assert client.get('/positions').get_json() == []


def test_sale_can_start_from_a_chosen_lot(client, plaid, make_position):
    old = make_position(symbol='X', open_date='2026-01-02', shares='10', total_buy='100', account='brokerage')
    new = make_position(symbol='X', open_date='2026-02-02', shares='10', total_buy='200', account='brokerage')
    plaid['txns'], plaid['holdings'] = [txn('sell', '2026-12-17', 'X', 12, 360)], [hold('X', 8)]
    [g] = _offered(client)

    assert _import(client, [g['key']], order=new['id']).status_code == 200

    assert [p['id'] for p in client.get('/positions').get_json()] == [old['id']]
    assert [(t['open_date'], t['shares']) for t in client.get('/trades').get_json()] == [
        ('2026-02-02', 10), ('2026-01-02', 2)]


def test_a_failed_import_saves_none_of_it(client, plaid):
    plaid['txns'] = [txn('buy', '2026-12-16', 'X', 5, -50), txn('sell', '2026-12-17', 'X', 5, 60)]
    sell = next(g for g in _offered(client) if g['kind'] == 'sell')
    buy  = next(g for g in _offered(client) if g['kind'] == 'buy')
    resp = client.post('/plaid/sync', json={'account': 'brokerage', 'items': [
        {'key': buy['key']}, {'key': sell['key'], 'order': 999}]})

    assert resp.status_code == 400
    assert client.get('/positions').get_json() == [] and client.get('/trades').get_json() == []


def test_the_other_account_is_never_touched(client, plaid, make_position):
    make_position(symbol='X', open_date='2026-01-02', shares='10', total_buy='100', account='ira')
    plaid['txns'] = [txn('sell', '2026-12-17', 'X', 5, 60)]
    assert _offered(client)[0]['blocked']


def test_ignored_item_stays_ignored_until_restored(client, plaid):
    plaid['txns'], plaid['holdings'] = [txn('buy', '2026-12-17', 'X', 5, -50)], [hold('X', 5)]
    key = _offered(client)[0]['key']

    client.post('/plaid/sync/ignore', json={'account': 'brokerage', 'key': key})
    assert _offered(client)[0]['ignored'] is True
    assert _import(client, [key]).status_code == 409

    client.post('/plaid/sync/ignore', json={'account': 'brokerage', 'key': key, 'ignored': False})
    assert _offered(client)[0]['selected'] is True
