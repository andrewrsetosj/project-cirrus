"""closes_for keeps the cached price history current and on one consistent scale.

Yahoo is stubbed out; each test records which (symbol, from-date) pairs were
fetched so the refresh decisions can be asserted directly.
"""
from datetime import datetime, timezone

import pytest


def _day(ts):
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime('%Y-%m-%d')


@pytest.fixture
def yahoo(app_module, monkeypatch):
    """Serve `prices[sym]` (date -> close, or (close, adj)) and `splits[sym]`,
    logging every request."""
    calls, prices, splits = [], {}, {}

    def fake(sym, period1, period2):
        calls.append((sym, _day(period1)))
        out = {}
        for d, v in prices.get(sym, {}).items():
            if d >= _day(period1):
                out[d] = v if isinstance(v, tuple) else (v, v)
        return out, dict(splits.get(sym, {}))

    monkeypatch.setattr(app_module, '_yahoo_closes', fake)
    return calls, prices, splits


def _seed(db, sym, closes):
    conn = db()
    conn.executemany('INSERT INTO market_cache (symbol, date, close, adj_close) VALUES (?, ?, ?, ?)',
                     [(sym, d, *(v if isinstance(v, tuple) else (v, v))) for d, v in closes.items()])
    conn.commit()
    conn.close()


def _mark_splits_checked(db, sym):
    conn = db()
    conn.execute("INSERT INTO kv (key, value) VALUES (?, '1')", (f'splits_checked:{sym}',))
    conn.commit()
    conn.close()


def test_stale_tail_is_fetched_before_serving(app_module, db, yahoo):
    calls, prices, _ = yahoo
    _seed(db, 'WFC', {'2026-09-04': 89.0, '2026-09-08': 90.0})
    prices['WFC'] = {'2026-09-04': 89.0, '2026-09-08': 90.0, '2026-09-09': 91.0, '2026-10-26': 84.0}

    out = app_module.closes_for(['WFC'], '2026-09-04')

    # from the last settled close, not the whole window
    assert calls == [('WFC', '2026-09-04')]
    assert out['WFC'] == {'2026-09-04': 89.0, '2026-09-08': 90.0,
                          '2026-09-09': 91.0, '2026-10-26': 84.0}
    stored = db().execute("SELECT max(date) FROM market_cache WHERE symbol = 'WFC'").fetchone()[0]
    assert stored == '2026-10-26'


def test_intraday_latest_close_is_overwritten_not_treated_as_restated(app_module, db, yahoo):
    calls, prices, _ = yahoo
    _seed(db, 'WFC', {'2026-09-04': 89.0, '2026-09-08': 90.0})       # 9/08 was mid-session
    prices['WFC'] = {'2026-09-04': 89.0, '2026-09-08': 92.5, '2026-09-09': 91.0}

    out = app_module.closes_for(['WFC'], '2026-09-04')

    assert len(calls) == 1
    assert out['WFC']['2026-09-08'] == 92.5


def test_tail_refresh_is_throttled_by_ttl(app_module, db, yahoo):
    calls, prices, _ = yahoo
    _seed(db, 'WFC', {'2026-09-04': 89.0})
    prices['WFC'] = {'2026-09-04': 89.0, '2026-09-05': 90.0}

    app_module.closes_for(['WFC'], '2026-09-04')
    app_module.closes_for(['WFC'], '2026-09-04')

    assert len(calls) == 1


def test_failed_tail_refresh_serves_the_cache(app_module, db, monkeypatch):
    def down(*_):
        raise OSError('offline')
    monkeypatch.setattr(app_module, '_yahoo_closes', down)
    _seed(db, 'WFC', {'2026-09-04': 89.0, '2026-09-08': 90.0})

    out = app_module.closes_for(['WFC'], '2026-09-04')

    assert out['WFC'] == {'2026-09-04': 89.0, '2026-09-08': 90.0}


def test_cold_cache_fetches_the_full_window(app_module, yahoo):
    calls, prices, _ = yahoo
    prices['PLTR'] = {'2026-09-04': 150.0, '2026-09-08': 155.0}

    out = app_module.closes_for(['PLTR'], '2026-09-04')

    assert calls == [('PLTR', '2026-09-04')]
    assert out['PLTR'] == {'2026-09-04': 150.0, '2026-09-08': 155.0}


def test_split_after_caching_rebuilds_history_on_the_new_scale(app_module, db, yahoo):
    """Rows cached before a 2:1 split are in pre-split terms. Appending post-split
    rows to them would show a 50% crash on the split date."""
    calls, prices, splits = yahoo
    _seed(db, 'X', {'2026-06-01': 100.0, '2026-06-02': 102.0})        # cached pre-split
    _mark_splits_checked(db, 'X')
    # Yahoo now reports every close split-adjusted, plus the split itself
    prices['X'] = {'2026-06-01': 50.0, '2026-06-02': 51.0, '2026-06-03': 26.0}
    splits['X'] = {'2026-06-03': 2.0}

    out = app_module.closes_for(['X'], '2026-06-01')

    assert out['X'] == {'2026-06-01': 50.0, '2026-06-02': 51.0, '2026-06-03': 26.0}
    assert calls[-1] == ('X', '2026-06-01')                           # whole window re-pulled
    assert app_module.splits_for(['X'], '2026-06-01') == {'X': {'2026-06-03': 2.0}}


def test_dividend_after_caching_rebuilds_the_adjusted_series(app_module, db, yahoo):
    """An ex-dividend date rescales every earlier adjusted close; a spliced series
    would show the payout as a loss and the benchmark would lose its dividends."""
    calls, prices, _ = yahoo
    _seed(db, 'SPY', {'2026-06-01': (700.0, 700.0), '2026-06-02': (701.0, 701.0)})
    prices['SPY'] = {'2026-06-01': (700.0, 697.9), '2026-06-02': (701.0, 698.9),
                     '2026-06-03': (699.0, 699.0)}                    # $2.10 dividend went ex 6/03

    out = app_module.closes_for(['SPY'], '2026-06-01', adjusted=True)

    assert out['SPY'] == {'2026-06-01': 697.9, '2026-06-02': 698.9, '2026-06-03': 699.0}
    assert calls[-1] == ('SPY', '2026-06-01')


def test_empty_reply_never_wipes_the_cache(app_module, db, yahoo):
    _, prices, _ = yahoo
    _seed(db, 'X', {'2026-06-01': 100.0, '2026-06-02': 102.0})
    prices['X'] = {}                                                  # anchor missing -> rebuild -> empty

    out = app_module.closes_for(['X'], '2026-06-01')

    assert out['X'] == {'2026-06-01': 100.0, '2026-06-02': 102.0}


def test_apply_splits_discovers_a_new_split_and_restates_the_lot(app_module, client, db, yahoo, make_position):
    """End to end: the cache has pre-split SNDK closes, Yahoo now reports the 8:1;
    one call to apply-splits finds it and restates the open lot."""
    _, prices, splits = yahoo
    lot = make_position(symbol='SNDK', shares='7.386', total_buy='10797.22')
    conn = db()
    conn.execute("UPDATE open_positions SET open_date = '2026-10-13', shares_as_of = NULL")
    conn.commit()
    conn.close()
    _seed(db, 'SNDK', {'2026-10-13': 1461.85, '2026-10-14': 1403.34})
    _mark_splits_checked(db, 'SNDK')
    prices['SNDK'] = {'2026-10-13': 182.73, '2026-10-14': 175.42, '2026-12-08': 87.86}
    splits['SNDK'] = {'2026-11-20': 8.0}

    resp = client.post('/positions/apply-splits')

    assert resp.get_json()['applied'] == [
        {'id': lot['id'], 'symbol': 'SNDK', 'date': '2026-11-20', 'ratio': 8.0}]
    [p] = client.get('/positions').get_json()
    assert p['shares'] == 59.088
