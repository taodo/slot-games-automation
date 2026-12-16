"""Headed, normal-player exploratory harness. Commands are read from commands/*.json.

Run: python scripts/exploratory_test.py
No request rewriting, balance/outcome manipulation, accounts or real-money play.
Default evidence excludes bodies. --passive-api adds sanitized payload projections.
Neither mode intentionally records cookies, authentication headers or URL query values.
"""
import json
import re
import time
import platform
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit
from playwright.sync_api import sync_playwright
from passive_network import PassiveNetwork

ROOT = Path(__file__).resolve().parents[1]
for folder in ('commands', 'evidence/rules', 'evidence/screenshots', 'evidence/console',
               'evidence/network', 'evidence/performance', 'results'):
    (ROOT / folder).mkdir(parents=True, exist_ok=True)

def stamp():
    return datetime.now(timezone.utc).isoformat()

def clean_url(value):
    try:
        u = urlsplit(value)
        return urlunsplit((u.scheme, u.netloc, u.path, '', ''))
    except Exception:
        return '[invalid URL]'

def redact(value):
    value = re.sub(r'https?://[^\s\"<>]+', lambda m: clean_url(m.group()), str(value))
    return re.sub(r'(?i)(token|session|authorization|cookie|secret|password)([=: ]+)[^\s,;]+', r'\1\2[REDACTED]', value)

def append(path, data):
    with (ROOT / path).open('a', encoding='utf-8') as f:
        f.write(json.dumps(data, ensure_ascii=False) + '\n')

def write(path, data):
    (ROOT / path).write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding='utf-8')

events = json.loads((ROOT / 'results/execution_log.json').read_text(encoding='utf-8')) if (ROOT / 'results/execution_log.json').exists() else []
scenario = 'initialization'
def log(kind, **data):
    row = dict(timestamp=stamp(), scenario=scenario, kind=kind, **data)
    events.append(row)
    write('results/execution_log.json', events)
    return row

with sync_playwright() as p:
    launch_args = ['--force-device-scale-factor=1', '--window-size=1920,1080']
    try:
        browser = p.chromium.launch(headless=False, args=launch_args)
    except Exception:
        browser = p.chromium.launch(headless=False, channel='chrome', args=launch_args)
    context = browser.new_context(viewport={'width': 1920, 'height': 1080}, device_scale_factor=1)
    context.add_init_script("""window.__qa={longTasks:[],frames:[]};
      try {new PerformanceObserver(l=>{for(const e of l.getEntries())
      window.__qa.longTasks.push({start:e.startTime,duration:e.duration})}).observe({type:'longtask',buffered:true})}catch(e){}
      let last; function tick(t){if(last && window.__qa.frames.length<10000)window.__qa.frames.push(t-last);last=t;requestAnimationFrame(tick)}requestAnimationFrame(tick);""")
    page = context.new_page()
    passive = None
    if '--passive-api' in sys.argv:
        output = ROOT / 'evidence/network/passive-api/traffic.jsonl'
        if output.exists():
            output = output.with_name(f'traffic-{time.time_ns()}.jsonl')
        passive = PassiveNetwork(page, output, lambda: scenario)
    if passive:
        passive.output.parent.mkdir(parents=True, exist_ok=True)
    page.on('console', lambda m: append('evidence/console/events.jsonl', log('console', level=m.type, text=redact(m.text))))
    page.on('pageerror', lambda e: append('evidence/console/events.jsonl', log('pageerror', text=redact(e), stack=redact(e.stack))))
    page.on('requestfailed', lambda r: append('evidence/network/events.jsonl', log('requestfailed', url=clean_url(r.url), failure=redact(r.failure))))
    def response(r):
        append('evidence/network/events.jsonl', dict(timestamp=stamp(), scenario=scenario, kind='response', url=clean_url(r.url), status=r.status, resource_type=r.request.resource_type))
    page.on('response', response)
    def finished(r):
        try:
            append('evidence/network/timings.jsonl', dict(timestamp=stamp(), scenario=scenario, url=clean_url(r.url), timing=r.timing, sizes=r.sizes()))
        except Exception as e:
            log('timing_unavailable', error=redact(e))
    page.on('requestfinished', finished)
    page.on('websocket', lambda ws: log('websocket_open', url=clean_url(ws.url)))
    cdp = context.new_cdp_session(page)
    cdp.send('Performance.enable')
    log('environment', python=platform.python_version(), platform=platform.platform(), browser=browser.version, headed=True, viewport=page.viewport_size)
    try:
        page.goto('https://www.gambl.com/games/naga-games/sakura-neko', wait_until='domcontentloaded', timeout=60000)
        log('navigation_complete', url=clean_url(page.url))
    except Exception as e:
        log('navigation_error', error=redact(e))
    print('READY', flush=True)
    deadline = time.monotonic() + 29*60
    while time.monotonic() < deadline:
        commands = sorted((ROOT / 'commands').glob('*.json'))
        if not commands:
            page.wait_for_timeout(300)
            if passive and passive.pending:
                passive.flush()
            continue
        for file in commands:
            cmd = json.loads(file.read_text(encoding='utf-8-sig'))
            archived = file.with_suffix('.done')
            if archived.exists():
                archived = file.with_suffix(f'.{time.time_ns()}.done')
            file.rename(archived)
            scenario = cmd.get('scenario', cmd['action'])
            try:
                action = cmd['action']
                result = None
                if action == 'inspect':
                    result = dict(url=clean_url(page.url), title=page.title(), frames=[dict(url=clean_url(f.url), name=f.name) for f in page.frames], text=redact(page.locator('body').inner_text())[:25000], elements=page.locator('a,button,iframe,canvas').evaluate_all('(els)=>els.map(e=>({tag:e.tagName,text:e.innerText,title:e.title,aria:e.getAttribute("aria-label"),src:e.tagName==="IFRAME"?e.src:undefined,rect:e.getBoundingClientRect().toJSON()}))'))
                elif action == 'screenshot':
                    page.screenshot(path=str(ROOT / cmd['path']), full_page=cmd.get('full_page', False))
                    result = {'path':cmd['path']}
                elif action == 'click':
                    page.locator(cmd['selector']).click(timeout=10000)
                elif action == 'coordinate_click':
                    page.mouse.click(cmd['x'],cmd['y'],click_count=cmd.get('click_count',1))
                elif action == 'wheel':
                    page.mouse.move(cmd['x'],cmd['y'])
                    page.mouse.wheel(0,cmd['dy'])
                elif action == 'drag':
                    page.mouse.move(cmd['x'],cmd['y'])
                    page.mouse.down()
                    page.mouse.move(cmd['to_x'],cmd['to_y'],steps=15)
                    page.mouse.up()
                elif action == 'key':
                    page.keyboard.press(cmd['key'])
                elif action == 'tab_switch':
                    other=context.new_page()
                    other.goto('about:blank')
                    other.bring_to_front()
                    page.wait_for_timeout(cmd.get('ms',2000))
                    page.bring_to_front()
                    other.close()
                elif action == 'throttle':
                    cdp.send('Emulation.setCPUThrottlingRate',{'rate':cmd['rate']})
                    for f in page.frames:
                        if 'sakura-neko.chalarm.co' in f.url:
                            session = context.new_cdp_session(f)
                            session.send('Emulation.setCPUThrottlingRate',{'rate':cmd['rate']})
                            session.detach()
                elif action == 'measure_reset':
                    for f in page.frames:
                        f.evaluate('()=>{if(window.__qa){window.__qa.frames=[];window.__qa.longTasks=[]};window.__qaMeasurementStart=performance.now()}')
                elif action == 'resize':
                    page.set_viewport_size(dict(width=cmd['width'],height=cmd['height']))
                elif action == 'wait':
                    page.wait_for_timeout(min(cmd.get('ms',1000),15000))
                elif action == 'reload':
                    page.reload(wait_until='domcontentloaded', timeout=60000)
                elif action == 'offline':
                    context.set_offline(cmd['enabled'])
                elif action == 'metrics':
                    result = dict(cdp=cdp.send('Performance.getMetrics'), dom=cdp.send('Memory.getDOMCounters'), pages=[], game_cdp=[])
                    for f in page.frames:
                        if 'sakura-neko.chalarm.co' in f.url:
                            try:
                                session = context.new_cdp_session(f)
                                session.send('Performance.enable')
                                result['game_cdp'].append(dict(url=clean_url(f.url),heap=session.send('Runtime.getHeapUsage'),dom=session.send('Memory.getDOMCounters'),metrics=session.send('Performance.getMetrics')))
                                session.detach()
                            except Exception as e:
                                result['game_cdp'].append({'error':redact(e)})
                        try:
                            result['pages'].append(dict(url=clean_url(f.url), data=f.evaluate('''()=>({viewport:{width:innerWidth,height:innerHeight},scroll:{width:document.documentElement.scrollWidth,height:document.documentElement.scrollHeight},navigation:performance.getEntriesByType('navigation').map(e=>e.toJSON()),resources:performance.getEntriesByType('resource').map(e=>({name:e.name.split('?')[0],duration:e.duration,transferSize:e.transferSize,encodedBodySize:e.encodedBodySize,decodedBodySize:e.decodedBodySize})),qa:window.__qa,canvas:[...document.querySelectorAll('canvas')].map(c=>({width:c.width,height:c.height,rect:c.getBoundingClientRect().toJSON()}))})''')))
                        except Exception as e:
                            result['pages'].append({'error':redact(e)})
                elif action == 'stop':
                    if passive:
                        passive.flush()
                    log('stop')
                    browser.close()
                    raise SystemExit(0)
                else:
                    raise ValueError('Unknown action')
                if passive:
                    passive.flush()
                log('command_complete', command=cmd, result=result)
                if cmd.get('output'):
                    write(cmd['output'], result)
                print(json.dumps({'scenario':scenario,'ok':True,'output':cmd.get('output')},ensure_ascii=False), flush=True)
            except Exception as e:
                log('command_error', command=cmd, error=redact(e))
                print(json.dumps({'scenario':scenario,'ok':False,'error':redact(e)}),flush=True)
    browser.close()
