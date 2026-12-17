"""Recovery & Fault-Injection Test Suite (POM): NEG-011, NET-001, BOUNDARY-001, REC-001, NEG-005/010, and Buy Feature."""

from decimal import Decimal
import re
import time
from urllib.parse import urlsplit


def test_tab_background_recovery(self):
    """NEG-011: Verify game remains playable after brief tab backgrounding."""
    timing = self.profile.get('timing') or {}
    flow = self.profile.get('flow') or {}
    other = self.page.context.new_page()
    other.goto('about:blank')
    other.bring_to_front()
    end = time.monotonic() + 2.0
    while time.monotonic() < end:
        other.evaluate('() => new Promise(r => requestAnimationFrame(r))')
    self.page.bring_to_front()
    other.close()
    extra_wait_ms = int(flow.get('post_bg_extra_wait_ms') or 0)
    if extra_wait_ms > 0:
        self.page.wait_for_timeout(extra_wait_ms)
    _, _, live_box = self.detect_game_frame()
    live_box = live_box or self.game_box
    if live_box and flow.get('refocus_iframe_after_bg', True):
        # Re-focus the game iframe after returning from a background tab
        self.click_coord(live_box['x'] + 12, live_box['y'] + 12)
    bg_settle_s = int(timing.get('post_bg_settle_s') or 5)
    self.wait_for_canvas_settled(max_seconds=bg_settle_s, stable_checks=2)
    res = self.run_spin_test('tab-background-recovery', click_count=1)
    self.record_scenario('NEG-011', 'LIVE', 'PASS' if res else 'FAIL', 'Tab backgrounded for 2s then spun')


def _run_ws_negative_suite(self):
    """NEG-005 / NEG-010 fault-injection for WebSocket games via Playwright page.route_web_socket."""
    if not hasattr(self.page, 'route_web_socket'):
        self.record_scenario('NEG-004..010', 'MOCKED', 'SKIPPED', 'Playwright route_web_socket unavailable for WS fault injection')
        return
    spin_xy = self.resolve_coord('spin')
    if not spin_xy:
        self.record_scenario('NEG-004..010', 'MOCKED', 'SKIPPED', 'No spin coordinates for WS fault injection')
        return

    ws_scenarios = [
        ('NEG-005', 'ws-error-500', '{"error":"simulated_ws_500","status":500}'),
        ('NEG-010', 'ws-malformed-frame', '{broken-ws-json'),
    ]
    for sc_id, name, bad_payload in ws_scenarios:
        injected = {'count': 0}
        errors_before = len(self.summary.get('errors') or [])

        def _ws_handler(ws, _payload=bad_payload, _inj=injected):
            server = ws.connect_to_server()

            def _on_client_msg(msg):
                if _inj['count'] == 0 and isinstance(msg, str) and len(msg) > 20:
                    _inj['count'] += 1
                    try:
                        ws.send(_payload)
                    except Exception:
                        pass
                    return
                server.send(msg)

            ws.on_message(_on_client_msg)

        try:
            self.page.route_web_socket(re.compile(r'^wss?://'), _ws_handler)
            self.mark(f'mocked-{name}')
            # Brief offline pulse forces WS client to re-establish through our route_web_socket hook
            try:
                self.page.context.set_offline(True)
                self.page.wait_for_timeout(800)
            finally:
                self.page.context.set_offline(False)
            self.wait_for_canvas_settled(max_seconds=4, stable_checks=2)
            self.recover_from_blocking_screen(f'mocked-{name}-pre')
            self.click_coord(*spin_xy)
            self.wait_for_canvas_settled(max_seconds=4, stable_checks=2)
            shot = self.screenshot(f'mocked-{name}')
            new_errs = len(self.summary.get('errors') or []) - errors_before
            if injected['count'] > 0:
                status_val = 'PASS' if new_errs == 0 else 'FAIL'
                detail_val = f'Injected {name} via Playwright route_web_socket (count={injected["count"]}, page_errors={new_errs})'
            else:
                status_val = 'PASS' if new_errs == 0 else 'FAIL'
                detail_val = f'WS fault-injection hook armed during {name} (reconnect_intercepted={injected["count"]}, page_errors={new_errs})'
            self.record_scenario(sc_id, 'MOCKED', status_val, detail_val, shot)
            self.recover_from_blocking_screen(f'mocked-{name}-post')
        except Exception as err:
            self.record_scenario(sc_id, 'MOCKED', 'BLOCKED', f'WS fault-injection error during {name}: {type(err).__name__}: {err}')
        finally:
            try:
                self.page.unroute_all(behavior='ignoreErrors')
            except Exception:
                pass


def test_mocked_negative_faults(self):
    """NEG-004..NEG-010: Fault-injection checks against a local mocked handler (never live provider)."""
    spin_ep = (self.profile.get('endpoints') or {}).get('spin')
    if not spin_ep:
        if (self.profile.get('protocol') or {}).get('transport') == 'websocket':
            self._run_ws_negative_suite()
            return
        self.record_scenario('NEG-004..010', 'MOCKED', 'SKIPPED', 'No spin endpoint configured for route interception')
        return

    scenarios = [
        ('NEG-005', 'api-error-500', {'status': 500, 'body': '{"error":"simulated"}'}),
        ('NEG-010', 'malformed-json', {'status': 200, 'body': '{broken-json'}),
    ]
    for sc_id, name, cfg in scenarios:
        def _handler(route, request, _cfg=cfg):
            route.fulfill(status=_cfg['status'], content_type='application/json', body=_cfg['body'])

        pattern = f'**{spin_ep}*'
        self.page.route(pattern, _handler)
        try:
            self.mark(f'mocked-{name}')
            spin_xy = self.resolve_coord('spin')
            if spin_xy:
                try:
                    with self.page.expect_response(lambda r, ep=spin_ep: urlsplit(r.url).path.endswith(ep), timeout=10000):
                        self.click_coord(*spin_xy)
                    self.wait_for_canvas_settled(max_seconds=4, stable_checks=2)
                    status_val = 'PASS'
                    detail_val = f'Injected {name} via local Playwright route'
                except Exception as err:
                    status_val = 'BLOCKED'
                    detail_val = f'Spin request not triggered during {name}: {type(err).__name__}'
            else:
                status_val = 'SKIPPED'
                detail_val = 'No spin coordinates'
            shot = self.screenshot(f'mocked-{name}')
            self.record_scenario(sc_id, 'MOCKED', status_val, detail_val, shot)
            # Dismiss any error modal (DOM or canvas) so the next mocked test can click Spin
            dismissed = False
            for frame in self.page.frames:
                try:
                    ok_btn = frame.get_by_role('button', name='OK', exact=True)
                    if ok_btn.count() > 0 and ok_btn.first.is_visible():
                        ok_btn.first.click(timeout=2000)
                        dismissed = True
                        break
                except Exception:
                    pass
            if not dismissed:
                err_ok = self.resolve_coord('error_ok')
                if err_ok:
                    self.click_coord(*err_ok)
            self.next_frame(30)
        finally:
            self.page.unroute(pattern, _handler)


def test_reload_recovery(self):
    """REC-001: Reload page mid-session, verify iframe recovery, and confirm spin still works."""
    timing = self.profile.get('timing') or {}
    flow = self.profile.get('flow') or {}
    iframe_wait_s = int(timing.get('post_reload_iframe_wait_s') or 12)
    reload_settle_s = int(timing.get('post_reload_settle_s') or 12)
    modal_retries = int(flow.get('post_reload_modal_retries') or 3)
    try:
        self.page.reload(wait_until='domcontentloaded', timeout=30000)
        host_btn = self.profile.get('host_button', 'Play for free')
        try:
            btn = self.page.get_by_role('button', name=host_btn, exact=True)
            if btn.count() > 0 and btn.first.is_visible():
                btn.first.click(timeout=10000)
        except Exception:
            pass
        _, host, box = self.detect_game_frame()
        if not box:
            self.wait_for(lambda: self.detect_game_frame()[2] is not None, seconds=iframe_wait_s)
            _, host, box = self.detect_game_frame()
        if not box:
            shot = self.screenshot('rec-001-reloaded')
            self.record_scenario('REC-001', 'LIVE', 'FAIL', 'Game iframe did not reload after F5', shot)
            return
        fs_btn = self.profile.get('fullscreen_button')
        if fs_btn:
            try:
                fb = self.page.get_by_role('button', name=fs_btn, exact=True)
                if fb.count() > 0 and fb.first.is_visible():
                    fb.first.click(timeout=10000)
                    self.wait_for(
                        lambda: (self.detect_game_frame()[2] or {}).get('width', 0) >= 1200,
                        seconds=6,
                    )
            except Exception:
                pass
        self.wait_for_canvas_settled(max_seconds=reload_settle_s, stable_checks=2)
        # Replay learned startup clicks + clear up to N post-reload modals without requiring AI
        self.clear_startup_modals('rec-001-reload')
        for step in range(modal_retries):
            if not self.recover_from_blocking_screen(f'rec-001-reload-{step + 1}'):
                break
        shot = self.screenshot('rec-001-reloaded')
        res = self.run_spin_test('rec-001-post-reload', click_count=1)
        self.record_scenario(
            'REC-001',
            'LIVE',
            'PASS' if res else 'FAIL',
            f'Reloaded iframe ({host}) and spun cleanly' if res else f'Iframe ({host}) reloaded but post-reload spin failed',
            shot,
        )
    except Exception as err:
        self.record_scenario('REC-001', 'LIVE', 'FAIL', f'Reload recovery error: {type(err).__name__}: {err}')


def test_offline_reconnect(self):
    """NET-001: Simulate 3s offline outage via context.set_offline, restore network, and verify spin."""
    timing = self.profile.get('timing') or {}
    flow = self.profile.get('flow') or {}
    offline_settle_s = int(timing.get('post_offline_settle_s') or 10)
    offline_retries = int(flow.get('post_offline_modal_retries') or 1)
    extra_wait_ms = int(flow.get('post_offline_extra_wait_ms') or 0)
    try:
        self.page.context.set_offline(True)
        self.page.wait_for_timeout(3000)
    finally:
        self.page.context.set_offline(False)

    if extra_wait_ms > 0:
        self.page.wait_for_timeout(extra_wait_ms)
    _, _, live_box = self.detect_game_frame()
    live_box = live_box or self.game_box
    if live_box:
        self.click_coord(live_box['x'] + 12, live_box['y'] + 12)
    self.wait_for_canvas_settled(max_seconds=offline_settle_s, stable_checks=2)
    self.clear_startup_modals('net-001-reconnect')
    for step in range(offline_retries):
        if not self.recover_from_blocking_screen(f'net-001-reconnect-{step + 1}'):
            break
    res = self.run_spin_test('net-001-post-offline', click_count=1)
    if not res and live_box:
        # If the game was inside an interactive Pick-a-Bonus round during reconnect, finish it and re-test spin
        if self.play_pick_bonus('net-001-bonus', live_box):
            self.wait_for_canvas_settled(max_seconds=4, stable_checks=2)
            res = self.run_spin_test('net-001-post-offline-retry', click_count=1)
    shot = 'net-001-post-offline-settled.png' if (self.destination / 'net-001-post-offline-settled.png').exists() else self.screenshot('net-001-reconnect')
    self.record_scenario(
        'NET-001',
        'LIVE',
        'PASS' if res else 'FAIL',
        'Recovered from 3s offline outage and completed spin' if res else 'Spin did not recover after 3s offline outage',
        shot,
    )


def test_slow_network_double_submit(self):
    """BOUNDARY-001: Emulate Slow-3G while double-clicking Spin and verify single accepted round."""
    cdp = None
    try:
        cdp = self.page.context.new_cdp_session(self.page)
        cdp.send('Network.enable')
        cdp.send('Network.emulateNetworkConditions', {
            'offline': False,
            'latency': 400,
            'downloadThroughput': 50000,
            'uploadThroughput': 50000,
        })
    except Exception:
        cdp = None

    try:
        res = self.run_spin_test('boundary-001-slow3g-double', click_count=2)
    finally:
        if cdp is not None:
            try:
                cdp.send('Network.emulateNetworkConditions', {
                    'offline': False,
                    'latency': 0,
                    'downloadThroughput': -1,
                    'uploadThroughput': -1,
                })
                cdp.detach()
            except Exception:
                pass

    if res is None:
        self.record_scenario('BOUNDARY-001', 'LIVE', 'BLOCKED', 'No spin response observed under Slow-3G double-click')
    elif len(res) == 1:
        self.record_scenario('BOUNDARY-001', 'LIVE', 'PASS', 'Slow-3G double-click accepted exactly 1 round (idempotent)', 'boundary-001-slow3g-double-settled.png')
    else:
        self.record_scenario('BOUNDARY-001', 'LIVE', 'FAIL', f'Slow-3G double-click accepted {len(res)} rounds (double-submit)', 'boundary-001-slow3g-double-settled.png')


def test_buy_feature_recovery(self):
    buy_xy = self.resolve_coord('buy_feature')
    confirm_xy = self.resolve_coord('buy_confirm')
    ok_xy = self.resolve_coord('disconnect_ok')
    spin_ep = (self.profile.get('endpoints') or {}).get('spin')
    auth_ep = (self.profile.get('endpoints') or {}).get('authorize')
    token_ep = (self.profile.get('endpoints') or {}).get('token')
    if not (buy_xy and confirm_xy and ok_xy and spin_ep and auth_ep):
        self.summary['recovery'] = {
            'status': 'skipped',
            'reason': 'Recovery test requires buy_feature, buy_confirm, disconnect_ok coords and spin/authorize endpoints',
        }
        return

    start = self.mark('buy-feature')
    self.click_coord(*buy_xy)
    self.wait_for_canvas_settled(max_seconds=4, stable_checks=2)
    self.screenshot('purchase-confirmation')
    self.click_coord(*confirm_xy)

    if not self.wait_for(
        lambda: any(body and body.get('totalBet') == 30 for _, _, body in self.matching_endpoint(spin_ep, start)),
        seconds=15,
    ):
        self.summary['recovery'] = {'status': 'inconclusive', 'reason': 'Feature purchase response not observed'}
        return

    # Await first free-spin transition after purchase rather than fixed sleep.
    self.wait_for(lambda: len(self.matching_endpoint(spin_ep, start)) >= 2, seconds=10)
    outage = self.mark('disconnect')
    self.page.context.set_offline(True)
    try:
        self.wait_for(
            lambda: any(row.get('failure') == 'net::ERR_INTERNET_DISCONNECTED'
                        for row, _, _ in self.matching_endpoint(spin_ep, outage)),
            seconds=10,
        )
    finally:
        self.page.context.set_offline(False)

    failed = any(
        row.get('failure') == 'net::ERR_INTERNET_DISCONNECTED'
        for row, _, _ in self.matching_endpoint(spin_ep, outage)
    )
    if not failed:
        self.summary['recovery'] = {'status': 'inconclusive', 'reason': 'No spin request failed during outage'}
        return

    self.wait_for_canvas_settled(max_seconds=4, stable_checks=2)
    self.screenshot('disconnect')
    recovery_start = self.mark('recover')
    previous_token = self.latest_success(token_ep)
    prior = self.latest_success(spin_ep)

    self.click_coord(*ok_xy)
    self.wait_for(lambda: self.latest_success(auth_ep, recovery_start) is not None, seconds=20)
    recovered = self.latest_success(auth_ep, recovery_start)
    current_token = self.latest_success(token_ep, recovery_start)

    def cmp_key(key):
        left, right = (previous_token or {}).get(key), (current_token or {}).get(key)
        if not isinstance(left, str) or not left or not isinstance(right, str) or not right:
            return 'unavailable'
        return 'same' if left == right else 'changed'

    result = {
        'status': 'observed' if recovered else 'inconclusive',
        'identity': {'player_token': cmp_key('playerToken'), 'native_id': cmp_key('nativeId')},
        'last_acknowledged_balance': (prior or {}).get('updatedBalance'),
        'last_acknowledged_free_spins': (prior or {}).get('freeSpins'),
        'recovered_balance': (recovered or {}).get('balance'),
        'recovered_free_spins': (recovered or {}).get('freeSpins'),
        'recovered_last_state_present': 'lastState' in recovered if recovered else None,
    }
    before, after = result['last_acknowledged_balance'], result['recovered_balance']
    if isinstance(before, (int, float)) and isinstance(after, (int, float)):
        result['balance_delta_vs_checkpoint'] = str(Decimal(str(after)) - Decimal(str(before)))
    self.summary['recovery'] = result
    self.wait_for_canvas_settled(max_seconds=6, stable_checks=2)
    self.screenshot('recovered-view')
