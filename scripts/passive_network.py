"""Collect observed demo traffic without intercepting or sending requests."""
import base64
import json
from hashlib import sha256
import re
import threading
import time
from collections import deque
from datetime import datetime, timezone
from urllib.parse import parse_qsl, urlsplit
import xml.etree.ElementTree as ET


def _lzf_decompress(data):
    """Decompress an LZF-compressed byte buffer."""
    out = bytearray()
    i = 0
    n = len(data)
    while i < n:
        ctrl = data[i]
        i += 1
        if ctrl < 32:
            if i + ctrl + 1 > n:
                raise ValueError('truncated LZF literal')
            out.extend(data[i:i + ctrl + 1])
            i += ctrl + 1
        else:
            length = ctrl >> 5
            ref = len(out) - ((ctrl & 0x1F) << 8) - 1
            if length == 7:
                if i >= n:
                    raise ValueError('truncated LZF length')
                length += data[i]
                i += 1
            if i >= n:
                raise ValueError('truncated LZF offset')
            ref -= data[i]
            i += 1
            if ref < 0:
                raise ValueError('invalid LZF backreference')
            length += 2
            for _ in range(length):
                out.append(out[ref])
                ref += 1
    return bytes(out)


def _strip_xml_decl(text):
    return re.sub(r'^\s*<\?xml[^?]*\?>\s*', '', text, count=1)


def _xml_elem_to_dict(elem):
    result = {}
    for attr_k, attr_v in elem.attrib.items():
        if isinstance(attr_v, str) and attr_v.lstrip().startswith('<'):
            try:
                sub = ET.fromstring(_strip_xml_decl(attr_v))
                result[attr_k] = {sub.tag: _xml_elem_to_dict(sub)}
                continue
            except ET.ParseError:
                pass
        result[attr_k] = attr_v
    for child in elem:
        val = _xml_elem_to_dict(child)
        if child.tag in result:
            existing = result[child.tag]
            if isinstance(existing, list):
                existing.append(val)
            else:
                result[child.tag] = [existing, val]
        else:
            result[child.tag] = val
    text = (elem.text or '').strip()
    if not result:
        return text if text else None
    if text:
        result['_text'] = text
    return result


def _decode_xml_payload(text):
    try:
        root = ET.fromstring(_strip_xml_decl(text))
        return {root.tag: _xml_elem_to_dict(root)}
    except ET.ParseError:
        return None


def _decode_ws_payload(data):
    if not isinstance(data, str):
        return None
    try:
        return json.loads(data)
    except (ValueError, UnicodeError):
        pass
    # Handle Socket.IO / Engine.IO prefixed JSON frames (e.g. '5:::{...}' or '42[...]')
    if not data.startswith('3:::'):
        idx = next((i for i, ch in enumerate(data) if ch in '{['), -1)
        if idx > 0:
            try:
                return json.loads(data[idx:])
            except (ValueError, UnicodeError):
                pass
    # Handle Socket.IO v0.9 Base64 binary frames (e.g. Gaming1 '3:::AAAA...')
    b64_part = data[4:] if data.startswith('3:::') else data
    if len(b64_part) >= 16 and re.fullmatch(r'[A-Za-z0-9+/=]+', b64_part):
        try:
            raw = base64.b64decode(b64_part)
        except (ValueError, UnicodeError):
            return None
        if len(raw) > 16 and raw[16:17] == b'<':
            return _decode_xml_payload(raw[16:].decode('utf-8', errors='replace'))
        if len(raw) > 22 and raw[17:22] == b'<?xml':
            try:
                dec = _lzf_decompress(b'\x17' + raw[17:])
                return _decode_xml_payload(dec.decode('utf-8', errors='replace'))
            except (ValueError, UnicodeError):
                return None
    return None


def route(url):
    parsed = urlsplit(url)
    path = '/'.join(part if not re.search(r'\d{5,}|[a-f0-9-]{20,}|[^a-zA-Z0-9_.-]', part) else '[omitted]' for part in parsed.path.split('/'))
    return f'{parsed.scheme}://{parsed.hostname}{path}'


DEFAULT_HOSTS = set()
DEFAULT_PROJECTION_FIELDS = {
    'balance', 'Balance', 'BalanceBefore', 'BalanceAfter', 'RealBalance', 'BonusBalance',
    'bet', 'totalBet', 'TotalBet', 'TotalBetAmount', 'Stake', 'actionCost', 'bets', 'defaultBet', 'minBet', 'maxBet',
    'win', 'totalWin', 'TotalWinAmount', 'creditsWon', 'pending_win', 'sub_game_win',
    'Value', 'PlayerCredits', 'GameCredits', 'CurrentRoundCreditsWinnings', 'CurrentWinningsCredits',
    'MinStake', 'MaxStake', 'NextStake', 'IsRunningBonus', 'IsFinishedBonus',
    'freespin', 'freespins', 'freeSpins', 'freespins_won', 'freespins_available',
    'currency', 'CurrencyCode', 'state', 'error', 'ErrCode', 'game_id', 'sub_game_id',
}
DEFAULT_PROJECTION_IDENTIFIERS = {'tid', 'last_tid', 'Id', 'id', 'RoundId', 'GameNum', 'txID', 'hid', 'round_id', 'tx_id'}


class PassiveNetwork:
    def __init__(self, page, output, scenario, projection_path=None, allowed_hosts=None):
        self.output = output
        self.scenario = scenario
        self._publish_lock = threading.Lock()
        self.projection_path = projection_path or output.with_name('projection.json')
        if allowed_hosts == '*':
            self.allowed_hosts = None
        elif allowed_hosts is not None:
            self.allowed_hosts = set(allowed_hosts)
        else:
            self.allowed_hosts = set(DEFAULT_HOSTS)
        self.pending = deque()
        self.requests = {}
        self.aliases = {}
        self.samples = []
        self.sockets = 0
        page.on('request', self.request)
        page.on('requestfinished', lambda request: self.end(request, 'completed'))
        page.on('requestfailed', lambda request: self.end(request, 'failed'))
        page.on('websocket', self.websocket)

    def add_host(self, host):
        """Register an additional hostname (e.g., auto-detected game iframe host)."""
        if self.allowed_hosts is not None and host:
            self.allowed_hosts.add(host)

    def record(self, kind, **fields):
        return dict(timestamp=datetime.now(timezone.utc).isoformat(), scenario=self.scenario(), kind=kind, **fields)

    def request(self, request):
        parsed = urlsplit(request.url)
        host = parsed.hostname
        if not host or request.resource_type not in {'fetch', 'xhr', 'document'}:
            return
        if self.allowed_hosts is not None and host not in self.allowed_hosts:
            return
        if '/assets/' in parsed.path or parsed.path == '/cdn-cgi/rum':
            return
        row = self.record('http', method=request.method, url=route(request.url), resource_type=request.resource_type)
        row['query_parameter_names'] = sorted({key for key, _ in parse_qsl(parsed.query, keep_blank_values=True) if re.fullmatch(r'[A-Za-z_][A-Za-z_0-9]{0,39}', key)})
        body = request.post_data
        try:
            payload = json.loads(body) if body else None
            row['body_format'] = 'json' if body else 'empty'
        except (ValueError, UnicodeError):
            if 'application/x-www-form-urlencoded' in request.headers.get('content-type', '').lower():
                raw_form = dict(parse_qsl(body, keep_blank_values=True))
                payload = {}
                for k, v in raw_form.items():
                    if isinstance(v, str) and v[:1] in '{[':
                        try:
                            payload[k] = json.loads(v)
                            continue
                        except ValueError:
                            pass
                    payload[k] = v
                row['body_format'] = 'form-urlencoded'
            else:
                payload = None
                row['body_format'] = 'non-json omitted'
        self.requests[request] = row, payload

    def end(self, request, outcome):
        pair = self.requests.pop(request, None)
        if pair:
            row, payload = pair
            row.update(outcome=outcome, timing=request.timing, failure=request.failure)
            self.pending.append((request, row, payload))

    def websocket(self, socket):
        self.sockets += 1
        label = f'WS-{self.sockets}'
        url = route(socket.url)
        self.samples.append((self.record('websocket_created', socket=label, url=url), None, None))
        for event in ('framesent', 'framereceived'):
            socket.on(event, lambda data, event=event: self.frame(label, url, event, data))
        socket.on('socketerror', lambda error: self.samples.append((self.record('websocket_error', socket=label, url=url, error_class=str(error).split('net::')[-1] if re.fullmatch(r'[\w :.-]*net::ERR_[A-Z_]+', str(error)) else 'socket error'), None, None)))
        socket.on('close', lambda: self.samples.append((self.record('websocket_closed', socket=label, url=url), None, None)))

    def frame(self, label, url, direction, data):
        payload = _decode_ws_payload(data)
        row = self.record('websocket_frame', socket=label, url=url, direction=direction, length=len(data))
        if direction == 'framesent':
            self.samples.append((row, payload, None))
        else:
            self.samples.append((row, None, payload))

    def project(self, value, path, fields, identifiers, ui_checks):
        if isinstance(value, dict):
            return {key if re.fullmatch(r'[A-Za-z_][\w.-]{0,55}', key) else '[dynamic key]': self.project(child, path + (key,), fields, identifiers, ui_checks) for key, child in value.items()}
        if isinstance(value, list):
            return [self.project(child, path, fields, identifiers, ui_checks) for child in value]
        key = path[-1] if path else ''
        label = type(value).__name__
        if value is None:
            return None
        if key in identifiers and isinstance(value, (str, int)):
            result = {'type': label, 'alias': self.aliases.setdefault((label, str(value)), f'id-{len(self.aliases) + 1:03}')}
            match = ui_checks.get(sha256(str(value).encode()).hexdigest())
            if match:
                result['matched_ui_row'] = match
            return result
        if key in fields and (isinstance(value, (int, float, bool)) or isinstance(value, str) and re.fullmatch(r'-?\d{1,12}(\.\d{1,8})?', value)):
            return value
        return {'type': label}

    def flush(self):
        while self.pending:
            request, row, payload = self.pending.popleft()
            body = None
            if row['outcome'] == 'completed':
                try:
                    response = request.response()
                    row['status'] = response.status
                    if request.resource_type != 'document' and 'json' in response.headers.get('content-type', '').lower():
                        body = response.json()
                    row['response_format'] = 'json' if body is not None else 'omitted or empty'
                except Exception as error:
                    row['capture_error'] = type(error).__name__
            self.samples.append((row, payload, body))
        self.publish()

    def publish(self):
        with self._publish_lock:
            config_path = self.projection_path
            config = json.loads(config_path.read_text(encoding='utf-8')) if config_path.exists() else {}
            check_path = self.output.with_suffix('.ui-checks')
            ui_checks = json.loads(check_path.read_text(encoding='utf-8')) if check_path.exists() else {}
            temporary = self.output.with_suffix('.tmp')
            samples_snapshot = list(self.samples)
            with temporary.open('w', encoding='utf-8') as stream:
                for row, request, response in samples_snapshot:
                    rules = config.get(row['url']) or config.get(route(row['url'])) or {}
                    fields = set(rules.get('fields', [])) or DEFAULT_PROJECTION_FIELDS
                    identifiers = set(rules.get('identifiers', [])) or (DEFAULT_PROJECTION_IDENTIFIERS if not rules else set())
                    sample = dict(row, request=self.project(request, (), fields, identifiers, ui_checks), response=self.project(response, (), fields, identifiers, ui_checks))
                    stream.write(json.dumps(sample, ensure_ascii=True) + '\n')
            for attempt in range(6):
                try:
                    temporary.replace(self.output)
                    break
                except PermissionError:
                    if attempt == 5:
                        raise
                    time.sleep(0.05)
