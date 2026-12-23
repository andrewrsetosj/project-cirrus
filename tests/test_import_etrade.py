"""import_etrade.build: dates normalized, income kept as individual payments."""
import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location('import_etrade', ROOT / 'import_etrade.py')
ie = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ie)

HEADER = 'Activity/Trade Date,Transaction Date,Settlement Date,Activity Type,Description,Symbol,Cusip,Quantity #,Price $,Amount $,Commission,Category,Note'


def _export(tmp_path, rows):
    path = tmp_path / 'DownloadTxnHistory.csv'
    path.write_text('Account Activity\n\n' + HEADER + '\n' + '\n'.join(rows) + '\n\nDisclaimer text\n')
    return str(path)


@pytest.mark.parametrize('raw, iso', [
    ('09/08/26',   '2026-09-08'),
    ('9/8/26',     '2026-09-08'),
    ('09/29/2026', '2026-09-29'),
    ('1/2/2026',   '2026-01-02'),
])
def test_iso_date_handles_padding_and_four_digit_years(raw, iso):
    assert ie.iso_date(raw) == iso


def test_interest_is_imported_as_individual_payments(tmp_path):
    path = _export(tmp_path, [
        '05/29/26,,,Interest Income,MSPBNA,,,0,,0.01,0,,',
        '07/31/26,,,Interest Income,MSPBNA,,,0,,0.02,0,,',
        '09/01/26,,,Interest Income,MSPBNA,,,0,,0.01,0,,',
    ])
    _, income, _, _ = ie.build(path, 'brokerage')
    # summing these must give the true total (0.04), not 0.01 + 0.03 + 0.04
    assert [e['amount'] for e in income] == [0.01, 0.02, 0.01]


def test_round_trip_and_leftover_lot(tmp_path):
    path = _export(tmp_path, [
        '9/3/26,,,Online Transfer,Deposit,,,0,,1000,0,,',
        '9/3/26,,,Bought,WFC,WFC,,10,89.37,-893.70,0,,',
        '9/15/26,,,Sold,WFC,WFC,,-6,89.79,538.74,0,,',
    ])
    contributions, _, trades, positions = ie.build(path, 'brokerage')

    assert contributions == [{'date': '2026-09-03', 'amount': 1000.0, 'note': 'E*TRADE import'}]
    assert trades == [{'symbol': 'WFC', 'open_date': '2026-09-03', 'close_date': '2026-09-15',
                       'shares': 6.0, 'total_buy': 536.22, 'total_sell': 538.74}]
    assert positions == [{'symbol': 'WFC', 'open_date': '2026-09-03', 'shares': 4.0, 'total_buy': 357.48}]
