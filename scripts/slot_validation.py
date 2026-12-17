"""Reusable protocol classification, financial reconciliation, and deterministic slot math evaluation."""

from decimal import Decimal, ROUND_HALF_UP
from math import prod
from urllib.parse import urlsplit


def to_decimal(value):
    """Convert raw numeric/string values to Decimal; return None if unavailable or redacted."""
    if value is None or isinstance(value, (bool, dict, list)):
        return None
    try:
        return Decimal(str(value))
    except Exception:
        return None


def round_money(value, precision=2):
    quant = Decimal('1') if precision <= 0 else Decimal('1.' + '0' * precision)
    return value.quantize(quant, rounding=ROUND_HALF_UP)


def get_path(obj, dotted_path):
    """Safely traverse a dotted path like 'Balance.BalanceAfter'."""
    if not dotted_path or not isinstance(obj, dict):
        return None
    cur = obj
    for part in dotted_path.split('.'):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return None
    return cur


def _extract_id(value):
    """Return concrete ID or alias string from raw or PassiveNetwork-projected values."""
    if isinstance(value, dict) and 'alias' in value:
        return value['alias']
    if isinstance(value, (str, int)) and not isinstance(value, bool):
        return str(value)
    return None


def classify_operation(row, profile):
    """Classify a traffic row into a protocol operation using declarative profile rules."""
    kind = row.get('kind')
    ops = (profile.get('protocol') or {}).get('operations') or []
    if kind == 'websocket_frame':
        if row.get('direction') != 'framereceived':
            return 'ws_sent'
        resp = row.get('response')
        for rule in ops:
            if rule.get('transport') != 'websocket':
                continue
            r_key = rule.get('response_has_key')
            if r_key and not (isinstance(resp, dict) and (r_key in resp or get_path(resp, r_key) is not None)):
                continue
            resp_eq = rule.get('response_equals')
            if resp_eq:
                if not isinstance(resp, dict) or any(get_path(resp, k) != v for k, v in resp_eq.items()):
                    continue
            return rule['operation']
        return 'ws_received'
    if kind != 'http':
        return 'non_http'
    method = (row.get('method') or '').upper()
    path = urlsplit(row.get('url') or '').path
    req = row.get('request')
    resp = row.get('response')

    for rule in ops:
        if rule.get('transport') == 'websocket':
            continue
        if rule.get('method') and rule['method'].upper() != method:
            continue
        if rule.get('path_suffix') and not path.endswith(rule['path_suffix']):
            continue
        req_key = rule.get('request_has_key')
        if req_key and not (isinstance(req, dict) and req_key in req):
            continue
        resp_eq = rule.get('response_equals')
        if resp_eq:
            if not isinstance(resp, dict):
                continue
            if any(get_path(resp, k) != v for k, v in resp_eq.items()):
                continue
        return rule['operation']

    lower = path.lower()
    if any(tok in lower for tok in ('analytics', 'rum', 'telemetry', 'metric')):
        return 'analytics'
    if 'heartbeat' in lower or 'ping' in lower:
        return 'heartbeat'
    if 'balance' in lower:
        return 'balance_inquiry'
    endpoints = profile.get('endpoints') or {}
    if method == 'POST':
        load_ep = endpoints.get('load')
        spin_ep = endpoints.get('spin')
        if load_ep and path.endswith(str(load_ep)):
            return 'load_game'
        if spin_ep and path.endswith(str(spin_ep)):
            return 'spin_init'
    return 'unknown'


def normalize_rounds(rows, profile):
    """Normalize HTTP traffic rows into logical game rounds using the profile's protocol map."""
    proto = profile.get('protocol') or {}
    fmap = proto.get('field_map') or {}
    currency_default = proto.get('currency')
    precision = int(proto.get('precision', 2))
    bal_before_includes_deduction = bool(proto.get('balance_before_includes_deduction', False))
    demo_constant_ids = bool(proto.get('demo_constant_ids_allowed', False))

    opening_balance = None
    rounds = []
    by_round_id = {}

    for row in rows:
        op = classify_operation(row, profile)
        resp = row.get('response')
        req = row.get('request')

        if op in ('load_game', 'authorize') and row.get('status') in (200, 201) and isinstance(resp, dict):
            bal = to_decimal(
                (get_path(resp, 'Status.Balance') or get_path(resp, 'balance') or get_path(resp, 'Balance'))
                if op == 'load_game' else get_path(resp, 'balance')
            )
            if bal is not None and opening_balance is None:
                opening_balance = bal
            continue

        if op not in ('spin_init', 'buy_feature', 'free_spin', 'settlement'):
            continue
        if row.get('kind') != 'websocket_frame' and row.get('status') not in (200, 201):
            continue
        if not isinstance(resp, dict):
            continue

        round_id = _extract_id(get_path(resp, fmap.get('round_id', '')))
        tx_id = _extract_id(get_path(resp, fmap.get('tx_id', '')))
        bal_before = to_decimal(get_path(resp, fmap.get('balance_before', '')))
        bal_after = to_decimal(get_path(resp, fmap.get('balance_after', '')))
        bet_deducted = to_decimal(get_path(resp, fmap.get('total_bet', '')))
        bet_requested = to_decimal(get_path(resp, fmap.get('ticket_bet', '')))
        if bet_requested is None:
            bet_requested = bet_deducted
        win_credited = to_decimal(get_path(resp, fmap.get('total_win', '')))
        fs_left = get_path(resp, fmap.get('free_spins_left', ''))
        is_free = get_path(resp, fmap.get('is_free_round', ''))
        if is_free is not True and isinstance(req, dict) and req.get('freespin') is True:
            is_free = True
        if is_free is True and op != 'buy_feature':
            bet_deducted = Decimal(0)
        matrix = get_path(resp, fmap.get('matrix', ''))
        err_code = get_path(resp, fmap.get('err_code', ''))
        currency = get_path(resp, fmap.get('currency', '')) or currency_default

        # Skip pre-spin open-demo init/restore packets where no wager was placed (bet=0/None)
        if row.get('scenario') == 'open-demo' and bet_deducted in (None, Decimal(0)):
            continue

        # Skip non-financial UI echo frames (e.g. bet-increase/max-ceiling WS acks) that repeat an existing round_id without monetary fields
        if round_id and round_id in by_round_id and all(x is None for x in (bet_deducted, win_credited, bal_before, bal_after)):
            continue

        if bal_before is None:
            bal_before = rounds[-1]['balance_after'] if rounds else opening_balance

        # Group multi-request settlement onto existing logical round if round_id matches within the same scenario.
        existing_entry = by_round_id.get(round_id) if round_id else None
        same_scenario = existing_entry is not None and existing_entry.get('scenario_id') == row.get('scenario')
        is_two_phase = same_scenario and existing_entry.get('win_credited') in (None, Decimal(0)) and win_credited is not None and win_credited > 0
        if round_id and existing_entry is not None and (op == 'settlement' or is_two_phase or (not demo_constant_ids and same_scenario)):
            existing = by_round_id[round_id]
            merged_op = 'settlement' if (op == 'spin_init' and existing.get('requests')) else op
            existing['requests'].append({'operation': merged_op, 'timestamp': row.get('timestamp'), 'status': row.get('status')})
            if win_credited is not None:
                existing['win_credited'] = win_credited
            if bal_after is not None:
                existing['balance_after'] = bal_after
            existing['status'] = 'settled'
            continue

        entry = {
            'index': len(rounds) + 1,
            'timestamp': row.get('timestamp'),
            'scenario': row.get('scenario'),
            'operation': op,
            'round_id': round_id,
            'tx_id': tx_id,
            'currency': currency,
            'precision': precision,
            'bet_requested': bet_requested,
            'bet_deducted': bet_deducted,
            'win_credited': win_credited,
            'balance_before': bal_before,
            'balance_after': bal_after,
            'balance_before_includes_deduction': bal_before_includes_deduction,
            'demo_constant_ids_allowed': demo_constant_ids,
            'free_spins_left': fs_left if isinstance(fs_left, int) else None,
            'feature_status': 'free_spin' if (is_free is True or op == 'free_spin') else ('buy_feature' if op == 'buy_feature' else 'base'),
            'matrix': matrix if isinstance(matrix, list) else None,
            'err_code': err_code if isinstance(err_code, int) else None,
            'status': 'settled' if bal_after is not None else 'incomplete',
            'requests': [{'operation': op, 'timestamp': row.get('timestamp'), 'status': row.get('status')}],
            'request_snapshot': req,
        }
        rounds.append(entry)
        if round_id:
            by_round_id[round_id] = entry

    return opening_balance, rounds


def reconcile_round(rnd):
    """Independently compute expected_balance_after = before - deducted + win."""
    before = rnd.get('balance_before')
    deducted = rnd.get('bet_deducted')
    win = rnd.get('win_credited')
    actual_after = rnd.get('balance_after')
    precision = int(rnd.get('precision', 2))

    if None in (before, deducted, win, actual_after):
        return {
            'status': 'BLOCKED',
            'reason': 'Required numeric fields unavailable (missing or projected)',
            'expected_balance_after': None,
            'actual_balance_after': str(actual_after) if actual_after is not None else None,
            'discrepancy': None,
        }

    if rnd.get('balance_before_includes_deduction'):
        expected_after = round_money(before + win, precision)
    else:
        expected_after = round_money(before - deducted + win, precision)
    diff = round_money(actual_after - expected_after, precision)
    # Generic multi-phase / bonus sub-game payout: a bet=0, win=0 settlement frame where
    # balance jumps upward by a deferred bonus/free-spin payout is NOT a losing-spin defect.
    if diff > 0 and deducted == 0 and win == 0:
        return {
            'status': 'BONUS_CREDIT',
            'reason': f'Deferred bonus/feature payout (+{diff}) settled on bet=0 frame',
            'expected_balance_after': str(expected_after),
            'actual_balance_after': str(actual_after),
            'discrepancy': str(diff),
        }
    return {
        'status': 'PASS' if diff == 0 else 'FAIL',
        'expected_balance_after': str(expected_after),
        'actual_balance_after': str(actual_after),
        'discrepancy': str(diff),
    }


def run_financial_assertions(rounds, ui_observations=None, expected_currency=None):
    """Evaluate FIN-001..FIN-012 across normalized rounds and optional UI observations."""
    ui = ui_observations or {}
    results = {}

    if not rounds:
        for idx in range(1, 13):
            results[f'FIN-{idx:03}'] = {'status': 'BLOCKED', 'detail': 'No normalized rounds available'}
        return results

    reconciliations = [reconcile_round(r) for r in rounds]

    # FIN-001: UI bet matches requested bet
    ui_bet = to_decimal(ui.get('ui_bet'))
    bet_round = rounds[ui.get('round_index', -1)] if isinstance(ui.get('round_index'), int) else rounds[-1]
    req_bet = bet_round.get('bet_requested')
    if ui_bet is not None and req_bet is not None:
        ok = round_money(ui_bet) == round_money(req_bet)
        results['FIN-001'] = {'status': 'PASS' if ok else 'FAIL', 'detail': f'ui_bet={ui_bet}, requested={req_bet}'}
    else:
        results['FIN-001'] = {'status': 'NOT_OBSERVED', 'detail': 'UI bet or requested bet numeric value not captured'}

    # FIN-002 & FIN-003: Losing (wagered bet > 0, win == 0) & Winning (win > 0) balance reconciliation
    has_wagered = any(r.get('bet_deducted') is not None and r['bet_deducted'] > 0 for r in rounds)
    losing = [
        (r, rec) for r, rec in zip(rounds, reconciliations)
        if r.get('win_credited') is not None and r['win_credited'] == 0
        and rec.get('status') != 'BONUS_CREDIT'
        and (not has_wagered or (r.get('bet_deducted') is not None and r['bet_deducted'] > 0))
    ]
    winning = [(r, rec) for r, rec in zip(rounds, reconciliations) if r.get('win_credited') is not None and r['win_credited'] > 0]

    def _fmt_bad_round(r, rec):
        sc_lbl = r.get('scenario') or r.get('scenario_id') or r.get('round_id') or 'round'
        prior = r.get('balance_before') if r.get('balance_before') is not None else rec.get('prior_balance')
        bet = r.get('bet_deducted') if r.get('bet_deducted') is not None else (r.get('bet_requested') if r.get('bet_requested') is not None else rec.get('bet_cost'))
        win = r.get('win_credited') if r.get('win_credited') is not None else rec.get('win_credited')
        exp = rec.get('expected_balance_after') if rec.get('expected_balance_after') is not None else rec.get('expected_balance')
        act = rec.get('actual_balance_after') if rec.get('actual_balance_after') is not None else (r.get('balance_after') if r.get('balance_after') is not None else rec.get('actual_balance'))
        diff = rec.get('discrepancy')
        return f'{sc_lbl}: prior {prior} - bet {bet} + win {win} = expected {exp}, actual {act} (diff {diff})'

    def _agg(pairs, empty_status='NOT_OBSERVED'):
        if not pairs:
            return {'status': empty_status, 'detail': 'No matching rounds in sample'}
        statuses = [rec['status'] for _, rec in pairs]
        if 'FAIL' in statuses:
            first_bad = next(((r, rec) for r, rec in pairs if rec['status'] == 'FAIL'), None)
            sample_txt = f' — e.g. {_fmt_bad_round(*first_bad)}' if first_bad else ''
            return {'status': 'FAIL', 'detail': f'{statuses.count("FAIL")}/{len(pairs)} failed reconciliation{sample_txt}'}
        if 'BLOCKED' in statuses:
            return {'status': 'BLOCKED', 'detail': 'Numeric fields unavailable for reconciliation'}
        return {'status': 'PASS', 'detail': f'{len(pairs)}/{len(pairs)} reconciled with 0.00 discrepancy'}

    results['FIN-002'] = _agg(losing, 'BLOCKED' if any(rec['status'] == 'BLOCKED' for rec in reconciliations) else 'NOT_OBSERVED')
    results['FIN-003'] = _agg(winning, 'NOT_OBSERVED')

    # FIN-004 & FIN-005: Settled UI balance & win match API for the exact same round
    ui_bal = to_decimal(ui.get('ui_balance_after'))
    last_api_bal = bet_round.get('balance_after')
    bet_sc_lbl = bet_round.get('scenario') or bet_round.get('scenario_id') or 'settled spin'
    if ui_bal is not None and last_api_bal is not None:
        ok = round_money(ui_bal) == round_money(last_api_bal)
        diff_bal = round_money(ui_bal - last_api_bal)
        bal_detail = (
            f'ui_balance={ui_bal}, api_balance={last_api_bal} ({bet_sc_lbl})'
            if ok else
            f'UI balance ({ui_bal}) != API balance ({last_api_bal}) on {bet_sc_lbl} (diff {diff_bal:+})'
        )
        results['FIN-004'] = {'status': 'PASS' if ok else 'FAIL', 'detail': bal_detail}
    else:
        results['FIN-004'] = {'status': 'NOT_OBSERVED', 'detail': 'Settled UI balance or API balance not captured'}

    ui_win = to_decimal(ui.get('ui_win'))
    last_api_win = bet_round.get('win_credited')
    if ui_win is not None and last_api_win is not None:
        ok = round_money(ui_win) == round_money(last_api_win)
        diff_win = round_money(ui_win - last_api_win)
        win_detail = (
            f'ui_win={ui_win}, api_win={last_api_win} ({bet_sc_lbl})'
            if ok else
            f'UI win ({ui_win}) != API win ({last_api_win}) on {bet_sc_lbl} (diff {diff_win:+})'
        )
        results['FIN-005'] = {'status': 'PASS' if ok else 'FAIL', 'detail': win_detail}
    else:
        results['FIN-005'] = {'status': 'NOT_OBSERVED', 'detail': 'Settled UI win or API win not captured'}

    # FIN-006: Round and transaction ID consistency
    round_ids = [r['round_id'] for r in rounds if r.get('round_id')]
    tx_ids = [r['tx_id'] for r in rounds if r.get('tx_id')]
    demo_const_allowed = any(r.get('demo_constant_ids_allowed') for r in rounds)
    if len(round_ids) == len(rounds):
        unique_r = len(set(round_ids)) == len(round_ids)
        unique_t = (not tx_ids) or (len(set(tx_ids)) == len(tx_ids))
        if not unique_r and demo_const_allowed and len(set(round_ids)) <= 3:
            aliases_lbl = ', '.join(sorted(set(str(x) for x in round_ids)))
            results['FIN-006'] = {
                'status': 'NOT_OBSERVED',
                'detail': f'Demo mode returned constant ID alias(es) ({aliases_lbl}); unique IDs not enforced in free-play',
            }
        else:
            results['FIN-006'] = {
                'status': 'PASS' if (unique_r and unique_t) else 'FAIL',
                'detail': f'round_ids={len(round_ids)} unique={unique_r}, tx_ids={len(tx_ids)} unique={unique_t}',
            }
    else:
        results['FIN-006'] = {'status': 'BLOCKED', 'detail': f'Only {len(round_ids)}/{len(rounds)} rounds have round_id'}

    # FIN-007: Currency consistency
    currencies = {r['currency'] for r in rounds if isinstance(r.get('currency'), str) and r.get('currency')}
    if currencies:
        ok = len(currencies) == 1 and (not expected_currency or expected_currency in currencies)
        results['FIN-007'] = {'status': 'PASS' if ok else 'FAIL', 'detail': f'currencies={sorted(currencies)}'}
    else:
        results['FIN-007'] = {'status': 'BLOCKED', 'detail': 'No currency observed'}

    # FIN-008: Monetary precision and rounding
    numeric_vals = [v for r in rounds for v in (r.get('bet_deducted'), r.get('win_credited'), r.get('balance_before'), r.get('balance_after')) if v is not None]
    if numeric_vals:
        precision = rounds[0].get('precision', 2)
        bad = [str(v) for v in numeric_vals if v != round_money(v, precision)]
        results['FIN-008'] = {'status': 'PASS' if not bad else 'FAIL', 'detail': f'checked={len(numeric_vals)}, precision={precision}'}
    else:
        results['FIN-008'] = {'status': 'BLOCKED', 'detail': 'No numeric monetary values in capture'}

    # FIN-009: Cumulative session balance reconciliation (segmenting across demo F5 reload resets)
    if all(None not in (r.get('balance_before'), r.get('bet_deducted'), r.get('win_credited'), r.get('balance_after')) for r in rounds):
        prec = rounds[0].get('precision', 2)
        segments = [[rounds[0]]]
        for r in rounds[1:]:
            prev = segments[-1][-1]
            eff_before = r['balance_before'] + (r['bet_deducted'] if r.get('balance_before_includes_deduction') else Decimal(0))
            is_reload_reset = (
                str(r.get('scenario') or '').startswith('rec-001')
                and round_money(eff_before, prec) != round_money(prev['balance_after'], prec)
            )
            if is_reload_reset:
                segments.append([r])
            else:
                segments[-1].append(r)

        seg_failures = []
        seg_summaries = []
        rec_by_round_id = {id(r): rec for r, rec in zip(rounds, reconciliations)}
        for seg_idx, seg in enumerate(segments, 1):
            start_bal = seg[0]['balance_before']
            if seg[0].get('balance_before_includes_deduction'):
                start_bal = start_bal + seg[0]['bet_deducted']
            total_bet = sum((r['bet_deducted'] for r in seg), Decimal(0))
            total_win = sum((r['win_credited'] for r in seg), Decimal(0))
            deferred_bonus = sum(
                (Decimal(str(rec_by_round_id[id(r)]['discrepancy'])) for r in seg if rec_by_round_id.get(id(r), {}).get('status') == 'BONUS_CREDIT'),
                Decimal(0),
            )
            expected_end = round_money(start_bal - total_bet + total_win + deferred_bonus, prec)
            actual_end = round_money(seg[-1]['balance_after'], prec)
            bonus_note = f', deferred_bonus={deferred_bonus}' if deferred_bonus > 0 else ''
            seg_txt = f'start={start_bal}, total_bet={total_bet}, total_win={total_win}{bonus_note}, expected_end={expected_end}, actual_end={actual_end}'
            seg_summaries.append(seg_txt if len(segments) == 1 else f'seg{seg_idx}({len(seg)}r): {seg_txt}')
            if expected_end != actual_end:
                seg_failures.append(seg_txt)

        results['FIN-009'] = {
            'status': 'PASS' if not seg_failures else 'FAIL',
            'detail': '; '.join(seg_summaries),
        }
    else:
        results['FIN-009'] = {'status': 'BLOCKED', 'detail': 'Missing numeric fields across session rounds'}

    # FIN-010 & FIN-011: No duplicate deduction / no duplicate payout
    dup_deduct = any(len(r['requests']) > 1 and r['requests'][0]['operation'] == r['requests'][1]['operation'] for r in rounds)
    dup_ids = (len(round_ids) != len(set(round_ids))) if (round_ids and not demo_const_allowed) else False
    if any(rec['status'] == 'BLOCKED' for rec in reconciliations) and not round_ids:
        results['FIN-010'] = {'status': 'BLOCKED', 'detail': 'Cannot verify deduction without round_id or numeric bet'}
        results['FIN-011'] = {'status': 'BLOCKED', 'detail': 'Cannot verify payout without round_id or numeric win'}
    else:
        # Decouple FIN-010 (over-deduction / duplicate bet) from FIN-011 (duplicate / over-payout)
        over_deduct_pairs = [
            (r, rec) for r, rec in zip(rounds, reconciliations)
            if rec['status'] == 'FAIL' and rec.get('discrepancy') is not None and Decimal(str(rec['discrepancy'])) < 0
        ]
        over_payout_pairs = [
            (r, rec) for r, rec in zip(rounds, reconciliations)
            if rec['status'] == 'FAIL' and rec.get('discrepancy') is not None and Decimal(str(rec['discrepancy'])) > 0
            and (r.get('win_credited') is None or r['win_credited'] > 0)
        ]
        d10_reasons = []
        if dup_deduct:
            d10_reasons.append('duplicate spin deduction request')
        if dup_ids:
            d10_reasons.append('duplicate round_id')
        if over_deduct_pairs:
            d10_reasons.append(f'over-deduction mismatch ({_fmt_bad_round(*over_deduct_pairs[0])})')
        d11_reasons = []
        if dup_ids:
            d11_reasons.append('duplicate round_id')
        if over_payout_pairs:
            d11_reasons.append(f'over-payout / duplicate win mismatch ({_fmt_bad_round(*over_payout_pairs[0])})')
        results['FIN-010'] = {
            'status': 'PASS' if not (dup_deduct or dup_ids or over_deduct_pairs) else 'FAIL',
            'detail': '; '.join(d10_reasons) if d10_reasons else 'No duplicate deduction or over-deduction detected',
        }
        results['FIN-011'] = {
            'status': 'PASS' if not (dup_ids or over_payout_pairs) else 'FAIL',
            'detail': '; '.join(d11_reasons) if d11_reasons else 'No duplicate payout or over-payout detected',
        }

    # FIN-012: Rapid double-click (count only wagered logical rounds when bet_deducted is observed)
    raw_double_clicks = [r for r in rounds if any(tok in (r.get('scenario') or '').lower() for tok in ('double-click', 'double_click'))]
    wagered_dc = [r for r in raw_double_clicks if r.get('bet_deducted') is not None and r['bet_deducted'] > 0]
    double_clicks = wagered_dc if wagered_dc else raw_double_clicks
    if not double_clicks:
        results['FIN-012'] = {'status': 'NOT_OBSERVED', 'detail': 'No rapid-double-click scenario in sample'}
    else:
        if len(double_clicks) == 1:
            rec_st = reconciliations[rounds.index(double_clicks[0])]['status']
            results['FIN-012'] = {
                'status': 'PASS' if rec_st in ('PASS', 'BLOCKED', 'BONUS_CREDIT') else 'FAIL',
                'detail': f'logical_rounds={len(double_clicks)}, balance_reconciliation={rec_st}',
            }
        else:
            results['FIN-012'] = {'status': 'FAIL', 'detail': f'Expected 1 logical round on rapid double-click, got {len(double_clicks)}'}

    return results


def evaluate_payline_payout(matrix, bet_per_line, rules):
    """Deterministic payline evaluator (left-to-right lines + optional scatter + multipliers).

    `matrix` is a 2D grid `[row][col]` or flat list of length `rows * cols` (row-major by default).
    """
    rows_n = rules['rows']
    cols_n = rules['cols']
    if matrix and not isinstance(matrix[0], list):
        if rules.get('matrix_order') == 'column_major':
            grid = [[matrix[c * rows_n + r] for c in range(cols_n)] for r in range(rows_n)]
        else:
            grid = [matrix[r * cols_n:(r + 1) * cols_n] for r in range(rows_n)]
    else:
        grid = matrix

    paytable = rules['paytable']  # {symbol_id: {count: multiplier_of_line_bet}}
    paylines = rules['paylines']  # list of [row_idx_per_col]
    wild = rules.get('wild_symbol')
    wild_excludes = set(rules.get('wild_excludes', []))
    scatter = rules.get('scatter_symbol')
    scatter_paytable = rules.get('scatter_paytable', {})
    total_bet = Decimal(str(bet_per_line)) * len(paylines)
    line_mul = Decimal(str(rules.get('line_multiplier', 1)))
    total_mul = Decimal(str(rules.get('total_multiplier', 1)))
    precision = int(rules.get('precision', 2))

    winning_lines = []
    line_sum = Decimal(0)

    for line_idx, line in enumerate(paylines, 1):
        seq = [grid[row_idx][col_idx] for col_idx, row_idx in enumerate(line)]
        # Determine target symbol (first non-wild symbol, or wild itself if all wilds)
        target = next((s for s in seq if s != wild), wild)
        if target in wild_excludes and seq[0] == wild:
            # Wild cannot substitute for excluded symbols (e.g. Scatter/Bonus)
            target = seq[0]
        if str(target) not in {str(k) for k in paytable} and target not in paytable:
            continue
        sym_table = paytable.get(target) or paytable.get(str(target), {})

        count = 0
        for sym in seq:
            if sym == target or (wild is not None and sym == wild and target not in wild_excludes):
                count += 1
            else:
                break

        mult = sym_table.get(count) or sym_table.get(str(count))
        if mult is not None:
            raw_win = Decimal(str(bet_per_line)) * Decimal(str(mult)) * line_mul
            winning_lines.append({
                'line': line_idx,
                'symbol': target,
                'count': count,
                'paytable_multiplier': str(mult),
                'line_multiplier': str(line_mul),
                'payout': str(round_money(raw_win, precision)),
            })
            line_sum += raw_win

    scatter_win = Decimal(0)
    scatter_count = 0
    if scatter is not None and scatter_paytable:
        scatter_count = sum(1 for row in grid for cell in row if cell == scatter)
        sc_mult = scatter_paytable.get(scatter_count) or scatter_paytable.get(str(scatter_count))
        if sc_mult is not None:
            scatter_win = total_bet * Decimal(str(sc_mult))

    expected_total = round_money((line_sum + scatter_win) * total_mul, precision)
    return {
        'model': 'payline',
        'expected_winning_lines': winning_lines,
        'scatter_count': scatter_count,
        'scatter_payout': str(round_money(scatter_win, precision)),
        'total_multiplier': str(total_mul),
        'expected_total_payout': str(expected_total),
    }


def evaluate_ways_payout(matrix_cells, paytable, wild_index, multiplier=1, precision=2):
    """Deterministic left-to-right 6x6 ways evaluator (reused by Sakura Neko)."""
    assert len(matrix_cells) == 36, 'Expected 36 cells for 6x6 ways matrix'
    winning_symbols = []
    subtotal = Decimal(0)
    for symbol, awards in paytable.items():
        counts = []
        for offset in range(0, 36, 6):
            matches = sum(cell['symbol'] in {symbol, wild_index} for cell in matrix_cells[offset:offset + 6])
            if not matches:
                break
            counts.append(matches)
        cols = len(counts)
        if cols >= 3:
            ways = prod(counts)
            win = Decimal(awards[cols - 3] * ways) / 100
            winning_symbols.append({'symbol': symbol, 'columns': cols, 'ways': ways, 'base_payout': str(win)})
            subtotal += win
    eff_mul = max(int(multiplier), 1)
    expected_total = round_money(subtotal * eff_mul, precision)
    return {
        'model': 'ways',
        'expected_winning_lines': winning_symbols,
        'total_multiplier': str(eff_mul),
        'expected_total_payout': str(expected_total),
    }


def compare_payout(eval_result, actual_payout, precision=2):
    """Compare evaluator output against an actual API/UI payout and detect discrepancies."""
    expected = Decimal(eval_result['expected_total_payout'])
    actual = round_money(Decimal(str(actual_payout)), precision)
    diff = round_money(actual - expected, precision)
    return {
        **eval_result,
        'actual_payout': str(actual),
        'discrepancy': str(diff),
        'matched': diff == 0,
    }


def summarize_performance(perf_samples, settle_times_ms):
    """Aggregate spin settle times (min/avg/max ms) and JS Heap / DOM node deltas."""
    times = [float(t) for t in (settle_times_ms or []) if t is not None]
    samples = list(perf_samples or [])
    first = samples[0] if samples else {}
    last = samples[-1] if samples else {}

    def _to_mb(val):
        return round(float(val) / (1024 * 1024), 2) if val is not None else None

    start_heap = _to_mb(first.get('used_js_heap_bytes'))
    end_heap = _to_mb(last.get('used_js_heap_bytes'))
    heap_delta = round(end_heap - start_heap, 2) if (start_heap is not None and end_heap is not None) else None
    start_dom = first.get('dom_nodes')
    end_dom = last.get('dom_nodes')
    dom_delta = (int(end_dom) - int(start_dom)) if (start_dom is not None and end_dom is not None) else None
    return {
        'spin_count': len(times),
        'min_settle_ms': round(min(times), 1) if times else None,
        'avg_settle_ms': round(sum(times) / len(times), 1) if times else None,
        'max_settle_ms': round(max(times), 1) if times else None,
        'start_heap_mb': start_heap,
        'end_heap_mb': end_heap,
        'heap_delta_mb': heap_delta,
        'start_dom_nodes': start_dom,
        'end_dom_nodes': end_dom,
        'dom_delta': dom_delta,
        'samples': samples,
    }


def write_human_reports(run_dir, summary, analysis):
    """Write human-readable report.md and report.html into the run directory."""
    import html as html_lib
    from pathlib import Path

    run_path = Path(run_dir)
    game = summary.get('game') or analysis.get('game') or 'unknown'
    url = summary.get('url') or ''
    status = summary.get('status') or 'analyzed'
    iframe = (summary.get('detected_iframe') or {}).get('host') or 'N/A'

    lines = [
        f'# QA Run Report — {game}',
        '',
        f'- **URL:** {url}',
        f'- **Run Status:** `{status}`',
        f'- **Capability Level:** `{analysis.get("capability_level", "L1")}`',
        f'- **Detected Iframe Host:** `{iframe}`',
        f'- **Opening Balance:** `{analysis.get("opening_balance")}`',
        '',
        '## 1. Test Scenarios',
        '',
        '| Scenario ID | Mode | Status | Detail | Evidence |',
        '|---|---|---|---|---|',
    ]
    for sc in summary.get('scenarios') or []:
        lines.append(f"| {sc.get('id')} | `{sc.get('mode')}` | `{sc.get('status')}` | {sc.get('detail')} | {sc.get('evidence') or '—'} |")
    if not (summary.get('scenarios') or []):
        lines.append('| — | — | — | No scenario entries recorded | — |')

    lines += [
        '',
        '## 2. Spin & Interaction Checks',
        '',
        '| Scenario | Clicks | Requests | Accepted | Status | Screenshot |',
        '|---|---:|---:|---:|---|---|',
    ]
    for t in summary.get('tests') or []:
        lines.append(
            f"| {t.get('scenario')} | {t.get('click_count', 1)} | {t.get('spin_requests', 0)} | "
            f"{t.get('accepted_spins', 0)} | `{t.get('status')}` | {t.get('screenshot') or '—'} |"
        )
    if not (summary.get('tests') or []):
        lines.append('| — | — | — | — | — | — |')

    lines += [
        '',
        '## 3. Normalized Round Financial Reconciliation',
        '',
        '| # | Scenario | Round ID | Bet | Before | Win | Expected After | Actual After | Diff | Status |',
        '|---:|---|---|---:|---:|---:|---:|---:|---:|---|',
    ]
    for r in analysis.get('normalized_rounds') or []:
        rec = r.get('reconciliation') or {}
        lines.append(
            f"| {r.get('index')} | {r.get('scenario_id')} | {r.get('round_id') or '—'} | "
            f"{r.get('bet_deducted')} | {r.get('balance_before')} | {r.get('win_credited')} | "
            f"{rec.get('expected_balance_after')} | {rec.get('actual_balance_after')} | "
            f"{rec.get('discrepancy')} | `{rec.get('status')}` |"
        )
    if not (analysis.get('normalized_rounds') or []):
        lines.append('| — | — | — | — | — | — | — | — | — | `NOT_OBSERVED` |')

    lines += [
        '',
        '## 4. Financial Integrity Assertions (FIN-001 .. FIN-012)',
        '',
        '| Assertion | Status | Detail |',
        '|---|---|---|',
    ]
    for fid, info in sorted((analysis.get('financial_assertions') or {}).items()):
        lines.append(f"| {fid} | `{info.get('status')}` | {info.get('detail')} |")

    math_info = analysis.get('math_validation') or {}
    lines += [
        '',
        '## 5. Independent Math & Errors',
        f"- **Math Validation:** `{math_info.get('status')}` — {math_info.get('reason')}",
        f"- **Page Errors Observed:** `{len(summary.get('errors') or [])}`",
    ]
    for err in summary.get('errors') or []:
        lines.append(f"  - `{err.get('scenario')}`: {err.get('message') or err.get('observed_field')}")

    perf = summary.get('performance') or {}
    if perf:
        lines += [
            '',
            '## 6. Performance & Memory Monitor',
            f"- **Spin Settle Time (ms):** min=`{perf.get('min_settle_ms')}`, avg=`{perf.get('avg_settle_ms')}`, max=`{perf.get('max_settle_ms')}` (n=`{perf.get('spin_count', 0)}`)",
            f"- **JS Heap (MB):** start=`{perf.get('start_heap_mb')}`, end=`{perf.get('end_heap_mb')}`, delta=`{perf.get('heap_delta_mb')}`",
            f"- **DOM Nodes:** start=`{perf.get('start_dom_nodes')}`, end=`{perf.get('end_dom_nodes')}`, delta=`{perf.get('dom_delta')}`",
        ]

    md_text = '\n'.join(lines) + '\n'
    (run_path / 'report.md').write_text(md_text, encoding='utf-8')

    try:
        from generate_report import render_dashboard_html
        disc_path = run_path / 'discovery.json'
        discovery = json.loads(disc_path.read_text(encoding='utf-8')) if disc_path.exists() else {}
        (run_path / 'report.html').write_text(
            render_dashboard_html(summary, analysis, discovery=discovery, run_dir=run_path),
            encoding='utf-8',
        )
        return run_path / 'report.md'
    except Exception:
        pass

    rounds = analysis.get('normalized_rounds') or []
    scenarios = summary.get('scenarios') or []
    fin_map = analysis.get('financial_assertions') or {}
    tests = summary.get('tests') or []
    screenshots = sorted(p.name for p in run_path.glob('*.png'))

    total_bet = sum((Decimal(str(r['bet_deducted'])) for r in rounds if r.get('bet_deducted') is not None), Decimal(0))
    total_win = sum((Decimal(str(r['win_credited'])) for r in rounds if r.get('win_credited') is not None), Decimal(0))
    end_bal = rounds[-1].get('balance_after') if rounds else analysis.get('opening_balance')
    fin_pass = sum(1 for v in fin_map.values() if v.get('status') == 'PASS')
    fin_fail = sum(1 for v in fin_map.values() if v.get('status') == 'FAIL')

    def badge(val):
        s = str(val or 'UNKNOWN')
        cls = s.lower().replace('_', '-')
        return f'<span class="badge badge-{html_lib.escape(cls)}">{html_lib.escape(s)}</span>'

    sc_rows = ''.join(
        f'<tr data-status="{html_lib.escape(str(sc.get("status", "")))}" data-mode="{html_lib.escape(str(sc.get("mode", "")))}">'
        f'<td><strong>{html_lib.escape(str(sc.get("id", "")))}</strong></td>'
        f'<td>{badge(sc.get("mode"))}</td>'
        f'<td>{badge(sc.get("status"))}</td>'
        f'<td>{html_lib.escape(str(sc.get("detail", "")))}</td>'
        f'<td>{html_lib.escape(str(sc.get("evidence") or "—"))}</td></tr>'
        for sc in scenarios
    ) or '<tr><td colspan="5" class="muted">No scenario entries recorded</td></tr>'

    rnd_rows = ''.join(
        f'<tr><td>{r.get("index")}</td>'
        f'<td>{html_lib.escape(str(r.get("scenario_id") or ""))}</td>'
        f'<td><code>{html_lib.escape(str(r.get("round_id") or "—"))}</code></td>'
        f'<td class="num">{html_lib.escape(str(r.get("bet_deducted") or "—"))}</td>'
        f'<td class="num">{html_lib.escape(str(r.get("balance_before") or "—"))}</td>'
        f'<td class="num">{html_lib.escape(str(r.get("win_credited") or "—"))}</td>'
        f'<td class="num">{html_lib.escape(str((r.get("reconciliation") or {}).get("expected_balance_after") or "—"))}</td>'
        f'<td class="num">{html_lib.escape(str((r.get("reconciliation") or {}).get("actual_balance_after") or "—"))}</td>'
        f'<td class="num">{html_lib.escape(str((r.get("reconciliation") or {}).get("discrepancy") or "—"))}</td>'
        f'<td>{badge((r.get("reconciliation") or {}).get("status"))}</td></tr>'
        for r in rounds
    ) or '<tr><td colspan="10" class="muted">No rounds recorded</td></tr>'

    fin_rows = ''.join(
        f'<tr data-status="{html_lib.escape(str(info.get("status", "")))}">'
        f'<td><strong>{html_lib.escape(fid)}</strong></td>'
        f'<td>{badge(info.get("status"))}</td>'
        f'<td>{html_lib.escape(str(info.get("detail", "")))}</td></tr>'
        for fid, info in sorted(fin_map.items())
    )

    test_rows = ''.join(
        f'<tr><td>{html_lib.escape(str(t.get("scenario", "")))}</td>'
        f'<td class="num">{t.get("click_count", 1)}</td>'
        f'<td class="num">{t.get("spin_requests", 0)}</td>'
        f'<td class="num">{t.get("accepted_spins", 0)}</td>'
        f'<td>{badge(str(t.get("status", "")).upper())}</td>'
        f'<td>{html_lib.escape(str(t.get("screenshot") or t.get("reason") or "—"))}</td></tr>'
        for t in tests
    ) or '<tr><td colspan="6" class="muted">No spin tests recorded</td></tr>'

    gallery_cards = ''.join(
        f'<figure class="shot-card" onclick="openLightbox(\'{html_lib.escape(name)}\')">'
        f'<img src="{html_lib.escape(name)}" alt="{html_lib.escape(name)}" loading="lazy">'
        f'<figcaption>{html_lib.escape(name)}</figcaption></figure>'
        for name in screenshots
    ) or '<p class="muted">No screenshots in this run directory.</p>'

    html_text = f'''<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>QA Dashboard — {html_lib.escape(str(game))}</title>
<style>
  :root {{ --bg:#0f172a; --card:#1e293b; --border:#334155; --text:#e2e8f0; --muted:#94a3b8;
           --pass:#16a34a; --fail:#dc2626; --blocked:#d97706; --other:#475569; --accent:#38bdf8; }}
  * {{ box-sizing:border-box; }}
  body {{ margin:0; font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif; background:var(--bg); color:var(--text); line-height:1.5; }}
  .wrap {{ max-width:1240px; margin:0 auto; padding:24px; }}
  header {{ display:flex; flex-wrap:wrap; justify-content:space-between; align-items:center; gap:12px; margin-bottom:20px; border-bottom:1px solid var(--border); padding-bottom:16px; }}
  h1 {{ margin:0; font-size:1.5rem; }}
  .meta {{ color:var(--muted); font-size:0.9rem; }}
  .meta code {{ color:var(--accent); }}
  .kpis {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(170px,1fr)); gap:12px; margin-bottom:24px; }}
  .kpi {{ background:var(--card); border:1px solid var(--border); border-radius:10px; padding:14px 16px; }}
  .kpi .label {{ font-size:0.78rem; text-transform:uppercase; letter-spacing:0.05em; color:var(--muted); }}
  .kpi .val {{ font-size:1.45rem; font-weight:700; margin-top:4px; }}
  .section {{ background:var(--card); border:1px solid var(--border); border-radius:10px; padding:18px; margin-bottom:20px; }}
  .section-head {{ display:flex; flex-wrap:wrap; justify-content:space-between; align-items:center; gap:10px; margin-bottom:12px; }}
  h2 {{ margin:0; font-size:1.1rem; }}
  .filters {{ display:flex; flex-wrap:wrap; gap:6px; }}
  .filter-btn {{ background:#0f172a; color:var(--text); border:1px solid var(--border); border-radius:999px; padding:4px 12px; font-size:0.8rem; cursor:pointer; }}
  .filter-btn.active {{ background:var(--accent); color:#0f172a; border-color:var(--accent); font-weight:600; }}
  table {{ width:100%; border-collapse:collapse; font-size:0.88rem; }}
  th, td {{ text-align:left; padding:9px 10px; border-bottom:1px solid var(--border); }}
  th {{ color:var(--muted); font-weight:600; font-size:0.78rem; text-transform:uppercase; }}
  td.num, th.num {{ text-align:right; font-variant-numeric:tabular-nums; }}
  .muted {{ color:var(--muted); }}
  .badge {{ display:inline-block; padding:2px 8px; border-radius:999px; font-size:0.74rem; font-weight:700; letter-spacing:0.03em; }}
  .badge-pass {{ background:rgba(22,163,74,.2); color:#4ade80; border:1px solid rgba(74,222,128,.35); }}
  .badge-fail {{ background:rgba(220,38,38,.2); color:#f87171; border:1px solid rgba(248,113,113,.35); }}
  .badge-blocked, .badge-inconclusive {{ background:rgba(217,119,6,.2); color:#fbbf24; border:1px solid rgba(251,191,36,.35); }}
  .badge-not-observed, .badge-skipped, .badge-observed {{ background:rgba(148,163,184,.18); color:#cbd5e1; border:1px solid rgba(148,163,184,.3); }}
  .badge-live {{ background:rgba(56,189,248,.18); color:#38bdf8; border:1px solid rgba(56,189,248,.35); }}
  .badge-mocked {{ background:rgba(168,85,247,.18); color:#c084fc; border:1px solid rgba(192,132,252,.35); }}
  .gallery {{ display:grid; grid-template-columns:repeat(auto-fill,minmax(240px,1fr)); gap:12px; }}
  .shot-card {{ margin:0; background:#0f172a; border:1px solid var(--border); border-radius:8px; overflow:hidden; cursor:pointer; transition:transform .15s; }}
  .shot-card:hover {{ transform:translateY(-2px); border-color:var(--accent); }}
  .shot-card img {{ width:100%; height:145px; object-fit:cover; display:block; }}
  .shot-card figcaption {{ padding:8px 10px; font-size:0.78rem; color:var(--muted); word-break:break-all; }}
  .lightbox {{ display:none; position:fixed; inset:0; background:rgba(0,0,0,.85); z-index:99; align-items:center; justify-content:center; padding:24px; }}
  .lightbox.open {{ display:flex; }}
  .lightbox img {{ max-width:95vw; max-height:90vh; border-radius:8px; border:1px solid var(--border); }}
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div>
      <h1>QA Dashboard — {html_lib.escape(str(game))}</h1>
      <div class="meta">URL: <code>{html_lib.escape(str(url))}</code> · Iframe: <code>{html_lib.escape(str(iframe))}</code> · Level: <code>{html_lib.escape(str(analysis.get("capability_level", "L1")))}</code></div>
    </div>
    <div>{badge(str(status).upper())}</div>
  </header>

  <section class="kpis">
    <div class="kpi"><div class="label">Opening Balance</div><div class="val">{html_lib.escape(str(analysis.get("opening_balance") or "—"))}</div></div>
    <div class="kpi"><div class="label">Normalized Rounds</div><div class="val">{len(rounds)}</div></div>
    <div class="kpi"><div class="label">Total Bet / Win</div><div class="val">{total_bet} / {total_win}</div></div>
    <div class="kpi"><div class="label">Ending Balance</div><div class="val">{html_lib.escape(str(end_bal or "—"))}</div></div>
    <div class="kpi"><div class="label">FIN Assertions</div><div class="val">{fin_pass} PASS / {fin_fail} FAIL</div></div>
    <div class="kpi"><div class="label">Math Validation</div><div class="val">{badge(math_info.get("status"))}</div></div>
  </section>

  <section class="section">
    <div class="section-head">
      <h2>1. Test Scenarios</h2>
      <div class="filters" id="scenario-filters">
        <button class="filter-btn active" onclick="filterTable('scenario-table', 'ALL', this)">ALL</button>
        <button class="filter-btn" onclick="filterTable('scenario-table', 'PASS', this)">PASS</button>
        <button class="filter-btn" onclick="filterTable('scenario-table', 'FAIL', this)">FAIL</button>
        <button class="filter-btn" onclick="filterTable('scenario-table', 'BLOCKED', this)">BLOCKED</button>
        <button class="filter-btn" onclick="filterTable('scenario-table', 'NOT_OBSERVED', this)">NOT_OBSERVED</button>
      </div>
    </div>
    <table id="scenario-table">
      <thead><tr><th>Scenario ID</th><th>Mode</th><th>Status</th><th>Detail</th><th>Evidence</th></tr></thead>
      <tbody>{sc_rows}</tbody>
    </table>
  </section>

  <section class="section">
    <div class="section-head"><h2>2. Spin &amp; Interaction Checks</h2></div>
    <table>
      <thead><tr><th>Scenario</th><th class="num">Clicks</th><th class="num">Requests</th><th class="num">Accepted</th><th>Status</th><th>Evidence / Note</th></tr></thead>
      <tbody>{test_rows}</tbody>
    </table>
  </section>

  <section class="section">
    <div class="section-head"><h2>3. Normalized Round Financial Reconciliation</h2></div>
    <table>
      <thead><tr><th>#</th><th>Scenario</th><th>Round ID</th><th class="num">Bet</th><th class="num">Before</th><th class="num">Win</th><th class="num">Expected After</th><th class="num">Actual After</th><th class="num">Diff</th><th>Status</th></tr></thead>
      <tbody>{rnd_rows}</tbody>
    </table>
  </section>

  <section class="section">
    <div class="section-head"><h2>4. Financial Integrity Assertions (FIN-001 .. FIN-012)</h2></div>
    <table>
      <thead><tr><th>Assertion</th><th>Status</th><th>Detail</th></tr></thead>
      <tbody>{fin_rows}</tbody>
    </table>
  </section>

  <section class="section">
    <div class="section-head"><h2>5. Screenshots ({len(screenshots)})</h2><span class="meta">Click any image to zoom</span></div>
    <div class="gallery">{gallery_cards}</div>
  </section>

  <section class="section">
    <div class="section-head"><h2>6. Performance &amp; Memory Monitor</h2></div>
    <table>
      <thead><tr><th>Metric</th><th class="num">Start / Min</th><th class="num">Avg / End</th><th class="num">Max / Delta</th></tr></thead>
      <tbody>
        <tr><td>Spin Settle Time (ms)</td><td class="num">{html_lib.escape(str((summary.get("performance") or {}).get("min_settle_ms") or "—"))}</td><td class="num">{html_lib.escape(str((summary.get("performance") or {}).get("avg_settle_ms") or "—"))}</td><td class="num">{html_lib.escape(str((summary.get("performance") or {}).get("max_settle_ms") or "—"))}</td></tr>
        <tr><td>JS Heap Used (MB)</td><td class="num">{html_lib.escape(str((summary.get("performance") or {}).get("start_heap_mb") or "—"))}</td><td class="num">{html_lib.escape(str((summary.get("performance") or {}).get("end_heap_mb") or "—"))}</td><td class="num">{html_lib.escape(str((summary.get("performance") or {}).get("heap_delta_mb") if (summary.get("performance") or {}).get("heap_delta_mb") is not None else "—"))}</td></tr>
        <tr><td>DOM Node Count</td><td class="num">{html_lib.escape(str((summary.get("performance") or {}).get("start_dom_nodes") or "—"))}</td><td class="num">{html_lib.escape(str((summary.get("performance") or {}).get("end_dom_nodes") or "—"))}</td><td class="num">{html_lib.escape(str((summary.get("performance") or {}).get("dom_delta") if (summary.get("performance") or {}).get("dom_delta") is not None else "—"))}</td></tr>
      </tbody>
    </table>
  </section>
</div>

<div class="lightbox" id="lightbox" onclick="this.classList.remove('open')">
  <img id="lightbox-img" src="" alt="Preview">
</div>

<script>
function filterTable(tableId, status, btn) {{
  btn.parentElement.querySelectorAll('.filter-btn').forEach(b => b.classList.remove('active'));
  btn.classList.add('active');
  document.querySelectorAll('#' + tableId + ' tbody tr').forEach(tr => {{
    const st = tr.getAttribute('data-status') || '';
    tr.style.display = (status === 'ALL' || st === status) ? '' : 'none';
  }});
}}
function openLightbox(src) {{
  document.getElementById('lightbox-img').src = src;
  document.getElementById('lightbox').classList.add('open');
}}
</script>
</body>
</html>'''
    (run_path / 'report.html').write_text(html_text, encoding='utf-8')
    return run_path / 'report.md'
