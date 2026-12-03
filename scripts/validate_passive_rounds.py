"""Reconcile the primary passive capture against the 0.40 in-game paytable."""
import json
from decimal import Decimal
from math import prod
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / 'evidence/network/passive-api'
# Displayed 3/4/5/6-reel awards in cents. Symbol codes were matched by the
# game's initial matrix and the corresponding rendered reel layout.
PAYTABLE = {
    2: (60, 80, 100, 200), 3: (40, 50, 60, 100), 4: (20, 50, 60, 80),
    5: (16, 30, 40, 60), 6: (12, 20, 24, 30), 7: (12, 20, 24, 30),
    8: (8, 12, 16, 20), 9: (8, 12, 16, 20), 10: (2, 4, 6, 8),
    11: (2, 4, 6, 8), 12: (2, 4, 6, 8),
}


def money(value):
    return Decimal(str(value))


def compare(label, expected, actual):
    return dict(check=label, expected=str(expected), actual=str(actual), discrepancy=str(actual - expected))


def expected_ways(matrix, symbol, wild):
    assert len(matrix) == 36, 'Unrecognized matrix layout'
    counts = []
    for offset in range(0, len(matrix), 6):
        matches = sum(cell['symbol'] in {symbol, wild} for cell in matrix[offset:offset + 6])
        if not matches:
            break
        counts.append(matches)
    return len(counts), prod(counts)


def verify_tumble(tumble, wild):
    predicted = {}
    for symbol, awards in PAYTABLE.items():
        columns, ways = expected_ways(tumble['matrix'], symbol, wild)
        if columns >= 3:
            predicted[symbol] = (columns, ways, Decimal(awards[columns - 3] * ways) / 100)
    reported = {item['symbol']: (item['column'], item['way'], money(item['winAmount'])) for item in tumble['payoutSymbols']}
    assert len(reported) == len(tumble['payoutSymbols']), 'Duplicate symbol entry'
    expected_payout = sum((entry[2] for entry in predicted.values()), Decimal(0)) * max(tumble['currentMul'], 1)
    return dict(
        matched_symbols=predicted == reported,
        predicted={key: [*value[:2], str(value[2])] for key, value in predicted.items()},
        reported={key: [*value[:2], str(value[2])] for key, value in reported.items()},
        multiplier=tumble['currentMul'],
        payout=compare('tumble payout', expected_payout, money(tumble['winAmount'])),
    ), expected_payout


def reconcile(rows):
    config = next(row['response']['config'] for row in rows if row['url'].endswith('/sakura-neko/config'))
    opening = next(row['response'] for row in rows if row['url'].endswith('/authorize-game'))
    prior = money(opening['balance'])
    remaining = 0
    cumulative = Decimal(0)
    previous_multiplier = 2
    observed_rounds = []
    for row in rows:
        if not row['url'].endswith('/spin') or row.get('status') != 201:
            continue
        response, request = row['response'], row['request']
        wager = money(request['betSize']) * request['betLevel'] * config['baseBet']
        assert wager == Decimal('0.40'), 'UI paytable snapshot applies only to the 0.40 wager'
        expected_bet = wager * 75 if 'buyFreeSpinId' in request else Decimal(0) if remaining else wager
        validated = [verify_tumble(tumble, config['wildIndex']) for tumble in response['result']]
        total = sum((entry[1] for entry in validated), Decimal(0))
        if remaining:
            cumulative += total
        else:
            cumulative = Decimal(0)
        reported_balance = money(response['updatedBalance'])
        comparisons = [
            compare('accepted cost', expected_bet, money(response['totalBet'])),
            compare('round payout', total, money(response['totalWin'])),
            compare('settled API balance', prior - expected_bet + total, reported_balance),
            compare('cumulative free-spin award', cumulative, money(response['totalWinFreeSpin'])),
        ]
        # At the first matrix of a spin, each Cat is newly visible. The
        # free-spin multiplier carries between free spins, starting at ×2.
        first, *later = response['result']
        cats = sum(cell['symbol'] == 2 for cell in first['matrix'])
        baseline = previous_multiplier if remaining else 0
        comparisons.append(compare('opening payout factor', max(1, baseline + 2 * cats), max(1, first['currentMul'])))
        previous_multiplier = (later[-1] if later else first)['currentMul'] if remaining else 2
        observed_rounds.append(dict(timestamp=row['timestamp'], scenario=row['scenario'], prior_balance=str(prior),
                                    free_spins=response['freeSpins'], comparisons=comparisons,
                                    tumbles=[entry[0] for entry in validated]))
        prior = reported_balance
        remaining = response['freeSpins']
    return observed_rounds


def main():
    observed_rounds = []
    for capture in sorted(EVIDENCE.glob('traffic*.jsonl')):
        rows = [json.loads(line) for line in capture.read_text(encoding='utf-8').splitlines()]
        for row in reconcile(rows):
            observed_rounds.append(dict(capture=capture.name, **row))
    differences = sum(Decimal(item['discrepancy']) != 0 for row in observed_rounds for item in row['comparisons'])
    differences += sum(not t['matched_symbols'] or Decimal(t['payout']['discrepancy']) != 0 for row in observed_rounds for t in row['tumbles'])
    summary = dict(responses=len(observed_rounds), tumble_states=sum(len(r['tumbles']) for r in observed_rounds),
                   winning_tumbles=sum(Decimal(t['payout']['actual']) > 0 for r in observed_rounds for t in r['tumbles']),
                   symbol_awards=sum(len(t['reported']) for r in observed_rounds for t in r['tumbles']),
                   discrepancies=differences)
    (EVIDENCE / 'reconciliation.json').write_text(json.dumps(dict(summary=summary, rounds=observed_rounds), indent=2), encoding='utf-8')
    print(json.dumps(summary))


if __name__ == '__main__':
    main()
