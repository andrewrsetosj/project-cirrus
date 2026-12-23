"""Request validation, account isolation, and the external-API edges."""
from types import SimpleNamespace


# ── input validation ──────────────────────────────────────────────────────────

def test_non_numeric_amount_is_a_400_not_a_crash(client):
    resp = client.post('/trades', json={
        'symbol': 'X', 'open_date': '2026-01-02', 'close_date': '2026-01-05',
        'shares': '10', 'total_buy': 'abc', 'total_sell': '110'})
    assert resp.status_code == 400
    assert resp.get_json()['error'] == 'total_buy must be a number'


def test_nan_is_rejected(client):
    resp = client.post('/contributions', json={'date': '2026-01-02', 'amount': 'nan'})
    assert resp.status_code == 400


# ── account isolation ─────────────────────────────────────────────────────────

def test_sell_without_account_refuses_to_span_two_accounts(make_position, sell_symbol, client):
    make_position(symbol='PANW', account='ira', shares='5', total_buy='1000')
    make_position(symbol='PANW', account='brokerage', shares='5', total_buy='1000')

    resp = sell_symbol(symbol='PANW', shares='7', total_sell='1500')

    assert resp.status_code == 400
    assert 'more than one account' in resp.get_json()['error']
    assert client.get('/trades').get_json() == []                     # nothing booked


def test_sell_with_account_only_touches_that_account(make_position, sell_symbol, client):
    make_position(symbol='PANW', account='ira', shares='5', total_buy='1000')
    make_position(symbol='PANW', account='brokerage', shares='5', total_buy='1000')

    resp = sell_symbol(symbol='PANW', shares='5', total_sell='1500', account='brokerage')

    assert resp.status_code == 201
    assert [t['account'] for t in resp.get_json()] == ['brokerage']
    left = client.get('/positions').get_json()
    assert [p['account'] for p in left] == ['ira']


# ── /market/history ───────────────────────────────────────────────────────────

def test_history_cache_is_keyed_by_the_requested_symbols(client, app_module, monkeypatch):
    monkeypatch.setattr(app_module, '_history_batch',
                        lambda syms: {s: {'week_pct': 1.0} for s in syms})

    a = client.get('/market/history?symbols=AAPL').get_json()
    b = client.get('/market/history?symbols=MSFT').get_json()

    assert set(a) == {'AAPL'}
    assert set(b) == {'MSFT'}


# ── Plaid ─────────────────────────────────────────────────────────────────────

def test_plaid_transactions_page_past_the_first_batch(client, app_module, monkeypatch):
    total = 1203
    def txn(i):
        return {'investment_transaction_id': f't{i}', 'type': 'buy', 'security_id': 's1',
                'date': '2026-01-02', 'quantity': 1, 'amount': 10, 'price': 10, 'fees': 0}
    requests = []

    def get(req):
        requests.append(req)
        offset, count = req.options.offset, req.options.count
        page = [txn(i) for i in range(offset, min(offset + count, total))]
        return SimpleNamespace(to_dict=lambda: {
            'investment_transactions': page,
            'securities': [{'security_id': 's1', 'ticker_symbol': 'AAPL', 'name': 'Apple'}],
            'total_investment_transactions': total})

    app_module._plaid_tokens['ira'] = 'token'
    monkeypatch.setattr(app_module._plaid, 'investments_transactions_get', get)

    resp = client.get('/plaid/investment-transactions')

    assert resp.status_code == 200
    assert len(resp.get_json()) == total
    assert [r.options.offset for r in requests] == [0, 500, 1000]
    span = requests[0].end_date - requests[0].start_date
    assert span.days <= 730                                           # Plaid's history limit


def _kv(db):
    conn = db()
    rows = {r['key']: r['value'] for r in conn.execute("SELECT key, value FROM kv WHERE key LIKE 'plaid%'")}
    conn.close()
    return rows


def _connect_existing_fidelity(app_module, db):
    conn = db()
    conn.execute("INSERT INTO kv (key, value) VALUES ('plaid_access_token', 'fidelity-token')")
    conn.commit()
    conn.close()
    app_module._init_plaid_tokens()


def _stub_exchange(app_module, monkeypatch, token):
    calls = []
    def exchange(req):
        calls.append(req)
        return SimpleNamespace(to_dict=lambda: {'access_token': token})
    monkeypatch.setattr(app_module._plaid, 'item_public_token_exchange', exchange)
    return calls


def test_linking_the_brokerage_keeps_the_existing_fidelity_connection(client, app_module, db, monkeypatch):
    _connect_existing_fidelity(app_module, db)
    _stub_exchange(app_module, monkeypatch, 'etrade-token')

    resp = client.post('/plaid/exchange', json={'public_token': 'p', 'account': 'brokerage'})

    assert resp.status_code == 200
    assert _kv(db) == {'plaid_access_token': 'fidelity-token',
                       'plaid_access_token:brokerage': 'etrade-token'}
    app_module._plaid_tokens.clear()                                  # as after a restart
    app_module._init_plaid_tokens()
    assert app_module._plaid_tokens == {'ira': 'fidelity-token', 'brokerage': 'etrade-token'}


def test_a_connected_account_is_never_overwritten(client, app_module, db, monkeypatch):
    _connect_existing_fidelity(app_module, db)
    calls = _stub_exchange(app_module, monkeypatch, 'other-token')

    resp = client.post('/plaid/exchange', json={'public_token': 'p'})  # no account = IRA

    assert resp.status_code == 409
    assert calls == []
    assert _kv(db) == {'plaid_access_token': 'fidelity-token'}


def test_link_token_repairs_a_connected_account_and_creates_a_new_one(client, app_module, db, monkeypatch):
    _connect_existing_fidelity(app_module, db)
    reqs = []
    def create(req):
        reqs.append(req.to_dict())
        return SimpleNamespace(to_dict=lambda: {'link_token': 'lt'})
    monkeypatch.setattr(app_module._plaid, 'link_token_create', create)

    assert client.post('/plaid/link-token', json={'account': 'ira'}).get_json()['update'] is True
    assert client.post('/plaid/link-token', json={'account': 'brokerage'}).get_json()['update'] is False
    assert reqs[0]['access_token'] == 'fidelity-token' and 'products' not in reqs[0]
    assert reqs[1]['products'] == ['investments'] and 'access_token' not in reqs[1]


def test_activity_reads_the_requested_account_and_keeps_cash_rows(client, app_module, monkeypatch):
    app_module._plaid_tokens.update(ira='fidelity-token', brokerage='etrade-token')
    seen = []
    def get(req):
        seen.append(req.access_token)
        return SimpleNamespace(to_dict=lambda: {
            'investment_transactions': [
                {'investment_transaction_id': 'a', 'type': 'buy', 'subtype': 'buy', 'security_id': 's1',
                 'date': '2026-12-01', 'quantity': 2, 'amount': 200, 'price': 100, 'fees': 0},
                {'investment_transaction_id': 'b', 'type': 'cash', 'subtype': 'deposit', 'security_id': None,
                 'date': '2026-12-02', 'quantity': 0, 'amount': -500, 'price': 0, 'fees': 0}],
            'securities': [{'security_id': 's1', 'ticker_symbol': 'AAPL', 'name': 'Apple'}],
            'total_investment_transactions': 2})
    monkeypatch.setattr(app_module._plaid, 'investments_transactions_get', get)

    rows = client.get('/plaid/activity?account=brokerage').get_json()

    assert seen == ['etrade-token']
    assert [(r['type'], r['ticker'], r['cash']) for r in rows] == [('cash', '', 500), ('buy', 'AAPL', -200)]


def test_plaid_routes_refuse_the_combined_view(client):
    assert client.get('/plaid/activity?account=all').status_code == 400
    assert client.get('/plaid/activity?account=brokerage').get_json()['error'] == 'not connected'


def test_plaid_error_codes_become_readable(client, app_module, monkeypatch):
    app_module._plaid_tokens['brokerage'] = 'etrade-token'
    class Failure(Exception):
        body = '{"error_code": "PRODUCT_NOT_READY", "error_message": "raw"}'
    def get(req):
        raise Failure()
    monkeypatch.setattr(app_module._plaid, 'investments_transactions_get', get)

    body = client.get('/plaid/activity?account=brokerage').get_json()

    assert body['code'] == 'PRODUCT_NOT_READY' and 'Try again' in body['error']
