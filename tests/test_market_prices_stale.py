import json, time
from unittest import mock

import app


def _spark(*items):
    body = {'spark': {'result': [
        {'symbol': sym, 'response': [{'meta': {'regularMarketPrice': px, 'regularMarketChangePercent': 1.0,
                                                'regularMarketTime': ts}}]}
        for sym, px, ts in items]}}
    resp = mock.MagicMock()
    resp.__enter__.return_value.read.return_value = json.dumps(body).encode()
    return resp


def test_symbol_that_stopped_trading_is_flagged():
    now = time.time()
    with mock.patch.object(app.urllib.request, 'urlopen',
                           return_value=_spark(('LIVE', 10.0, now - 3 * 86400), ('GONE', 20.0, now - 30 * 86400))):
        out = app._spark_batch(['LIVE', 'GONE'])
    assert out['LIVE']['stale'] is False     # a long weekend is still trading
    assert out['GONE']['stale'] is True
    assert out['GONE']['price'] == 20.0
