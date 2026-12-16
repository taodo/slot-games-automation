"""Run the Sakura Neko free-demo QA checks with headed Playwright."""

import argparse
import json
import time
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

from passive_network import PassiveNetwork
from validate_passive_rounds import reconcile


ROOT = Path(__file__).resolve().parents[1]
TARGET = 'https://www.gambl.com/games/naga-games/sakura-neko'
HOST = 'sakura-neko.chalarm.co'
SPIN = '/sakura-neko/spin'
TOKEN = '/client/player/fun-mode-token'
AUTHORIZE = '/client/player/authorize-game'
CONFIG = '/sakura-neko/config'
PROJECTION = ROOT / 'evidence/network/passive-api/projection.json'


def matching(collector, path, start=0):
    return [entry for entry in collector.samples[start:]
            if entry[0]['url'] == f'https://{HOST}{path}']


def latest_success(collector, path, start=0):
    for row, _, body in reversed(matching(collector, path, start)):
        if row.get('status', 0) in (200, 201) and isinstance(body, dict):
            return body
    return None


def startup_failure(collector):
    for path in (TOKEN, AUTHORIZE, CONFIG):
        entries = matching(collector, path)
        if entries:
            row, _, _ = entries[-1]
            status = row.get('status')
            failure = row.get('failure')
            if (status is not None and status >= 400) or failure:
                reason = f'HTTP {status}' if status is not None and status >= 400 else failure
                return {'endpoint': path, 'http_status': status, 'transport_error': failure,
                        'message': f'Demo startup failed: {path} returned {reason}.'}
    return None


def identity_comparison(before, after):
    """Compare values transiently and return only equality or unavailability."""
    def compare(key):
        left, right = (before or {}).get(key), (after or {}).get(key)
        if not isinstance(left, str) or not left or not isinstance(right, str) or not right:
            return 'unavailable'
        return 'same' if left == right else 'changed'

    return {'player_token': compare('playerToken'), 'native_id': compare('nativeId')}


class DemoRun:
    def __init__(self, page, destination):
        self.page = page
        self.destination = destination
        self.scenario = 'open-demo'
        self.summary = {'round_inputs': [], 'errors': []}
        self.capture = PassiveNetwork(page, destination / 'traffic.jsonl', lambda: self.scenario, PROJECTION)
        page.on('pageerror', self.page_error)

    def page_error(self, error):
        message = str(error)
        known = next((field for field in ('updatedBalance', 'isEGTD') if field in message), None)
        self.summary['errors'].append({'scenario': self.scenario, 'kind': 'pageerror', 'observed_field': known})

    def mark(self, scenario):
        self.page.wait_for_timeout(250)
        self.capture.flush()
        self.scenario = scenario
        return len(self.capture.samples)

    def wait_for(self, predicate, seconds=15):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.page.wait_for_timeout(175)
            self.capture.flush()
            if predicate():
                return True
        return False

    def confirm(self, instruction):
        if input(f'{instruction}\nPress Enter to continue, or type q to stop: ').strip():
            raise InterruptedError

    def screenshot(self, name):
        self.page.screenshot(path=str(self.destination / f'{name}.png'), timeout=7000)

    def click_game(self, x, y, count=1):
        for frame in self.page.frames:
            if urlsplit(frame.url).hostname == HOST:
                box = frame.frame_element().bounding_box()
                if box and box['width'] >= 1800 and 900 <= box['height'] <= 1050 and box['x'] <= x < box['x'] + box['width'] and box['y'] <= y < box['y'] + box['height']:
                    self.page.mouse.click(x, y, click_count=count)
                    return
        raise RuntimeError('Expected desktop fullscreen game frame is unavailable')

    def check_spin(self, name, count):
        self.confirm('Verify the reels are idle in the fullscreen demo, the bet is 0.40 fun, and Spin is centered near the bottom.')
        start = self.mark(name)
        self.screenshot(f'{name}-before')
        self.click_game(953, 939, count)
        found = self.wait_for(lambda: latest_success(self.capture, SPIN, start))
        if found:
            self.confirm('Wait for the round and any free spins to finish. Confirm any in-game messages, then leave the base game idle.')
        self.page.wait_for_timeout(500)
        self.capture.flush()
        requests = matching(self.capture, SPIN, start)
        accepted = [body for row, _, body in requests if row.get('status') == 201 and isinstance(body, dict)]
        paid = sum(Decimal(str(body['totalBet'])) > 0 for body in accepted if 'totalBet' in body)
        self.summary['round_inputs'].append({'scenario': name, 'click_count': count, 'spin_requests': len(requests),
                                             'accepted_spins': len(accepted), 'paid_spins': paid,
                                             'duplicate_paid_spin_check': 'pass' if paid == 1 else 'fail' if paid > 1 else 'inconclusive'})
        if found:
            self.screenshot(f'{name}-settled')

    def check_recovery(self):
        self.confirm('Verify base game idle and Buy Feature visible above the wallet. This run uses demo fun credits.')
        start = self.mark('buy-feature')
        self.click_game(950, 741)
        self.page.wait_for_timeout(450)
        self.confirm('Verify the Buy Feature dialog shows FUN 30.00 and the green Start button. The next step starts the feature.')
        self.screenshot('purchase-confirmation')
        self.click_game(1080, 655)
        if not self.wait_for(lambda: any(body and body.get('totalBet') == 30 for _, _, body in matching(self.capture, SPIN, start))):
            self.summary['recovery'] = {'status': 'inconclusive', 'reason': 'Feature purchase response not observed'}
            return
        self.confirm('As soon as the free-spin counter appears and several spins remain, press Enter to simulate a two-second disconnect.')
        outage = self.mark('disconnect')
        self.page.context.set_offline(True)
        try:
            self.page.wait_for_timeout(2000)
        finally:
            self.page.context.set_offline(False)
        failed = self.wait_for(lambda: any(row.get('failure') == 'net::ERR_INTERNET_DISCONNECTED'
                                           for row, _, _ in matching(self.capture, SPIN, outage)), seconds=5)
        if not failed:
            self.summary['recovery'] = {'status': 'inconclusive', 'reason': 'No spin request failed during the simulated outage'}
            return
        self.screenshot('disconnect')
        self.confirm('Verify the Network disconnected dialog and its OK button in the center of the game.')
        recovery_start = self.mark('recover')
        previous_token = latest_success(self.capture, TOKEN)
        prior = latest_success(self.capture, SPIN)
        self.click_game(953, 598)
        self.wait_for(lambda: latest_success(self.capture, AUTHORIZE, recovery_start))
        recovered = latest_success(self.capture, AUTHORIZE, recovery_start)
        current_token = latest_success(self.capture, TOKEN, recovery_start)
        result = {'status': 'observed' if recovered else 'inconclusive',
                  'identity': identity_comparison(previous_token, current_token),
                  'last_acknowledged_balance': (prior or {}).get('updatedBalance'),
                  'last_acknowledged_free_spins': (prior or {}).get('freeSpins'),
                  'recovered_balance': (recovered or {}).get('balance'),
                  'recovered_free_spins': (recovered or {}).get('freeSpins'),
                  'recovered_last_state_present': 'lastState' in recovered if recovered else None,
                  'failed_spin_final_settlement': 'unknown'}
        before, after = result['last_acknowledged_balance'], result['recovered_balance']
        if isinstance(before, (int, float)) and isinstance(after, (int, float)):
            result['balance_delta_vs_checkpoint'] = str(Decimal(str(after)) - Decimal(str(before)))
        self.summary['recovery'] = result
        if recovered:
            self.confirm('Use Start if the title screen appears. Confirm the recovered view is visible before continuing.')
            self.screenshot('recovered-view')

    def run(self, recovery):
        self.page.goto(TARGET, wait_until='domcontentloaded', timeout=40000)
        self.page.get_by_role('button', name='Play for free', exact=True).click(timeout=15000)
        ready = self.wait_for(lambda: startup_failure(self.capture) or (
            latest_success(self.capture, AUTHORIZE) and latest_success(self.capture, CONFIG)), seconds=30)
        failure = startup_failure(self.capture)
        if failure or not ready:
            self.summary['status'] = 'demo startup blocked'
            self.summary['startup'] = failure or {'message': 'Demo authorization and configuration were not both observed within 30 seconds.'}
            self.screenshot('demo-startup-blocked')
            print(self.summary['startup']['message'], flush=True)
            return False
        self.confirm('In the headed browser, click the demo title screen’s Start and wait for the base game to become idle.')
        self.page.get_by_role('button', name='Fullscreen', exact=True).click(timeout=10000)
        self.check_spin('normal-spin', 1)
        self.check_spin('rapid-double-click', 2)
        self.mark('history')
        self.confirm('Open Game History using the game menu. Inspect the paid records and close History before continuing.')
        self.mark('after-history')
        if recovery:
            self.check_recovery()
        return True

    def finish(self):
        self.capture.flush()
        rows = [json.loads(line) for line in self.capture.output.read_text(encoding='utf-8').splitlines()]
        if not latest_success(self.capture, SPIN):
            self.summary['reconciliation'] = {'status': 'not run', 'reason': 'No successful spin response'}
        else:
            try:
                rounds = reconcile(rows)
                self.summary['reconciliation'] = {'status': 'computed', 'rounds': rounds}
            except (KeyError, TypeError, ValueError, AssertionError, StopIteration) as error:
                self.summary['reconciliation'] = {'status': 'unavailable', 'reason': type(error).__name__}
        self.summary['history'] = {'response_seen': latest_success(self.capture, '/sakura-neko/bets') is not None,
                                   'exact_ui_id_match': 'manual check required'}
        (self.destination / 'summary.json').write_text(json.dumps(self.summary, indent=2), encoding='utf-8')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--recovery', action='store_true', help='Also buy bonus spins with demo credits and simulate a short disconnect.')
    options = parser.parse_args()
    exit_code = 0
    destination = ROOT / 'evidence/network/reusable-runs' / datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    destination.mkdir(parents=True, exist_ok=False)
    with sync_playwright() as playwright:
        launch_args = ['--force-device-scale-factor=1', '--window-size=1920,1080']
        try:
            browser = playwright.chromium.launch(headless=False, args=launch_args)
        except Exception:
            browser = playwright.chromium.launch(headless=False, channel='chrome', args=launch_args)
        try:
            context = browser.new_context(viewport={'width': 1920, 'height': 1080}, device_scale_factor=1)
            run = DemoRun(context.new_page(), destination)
            try:
                if run.run(options.recovery):
                    run.summary['status'] = 'completed'
                else:
                    exit_code = 1
            except (InterruptedError, EOFError, KeyboardInterrupt):
                run.summary['status'] = 'stopped by operator'
            finally:
                run.finish()
        finally:
            browser.close()
    print(f'Evidence saved to {destination}')
    return exit_code


if __name__ == '__main__':
    raise SystemExit(main())
