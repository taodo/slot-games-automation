"""Build the evidence index and outcome records from manually verified observations."""
import json
from pathlib import Path
from collections import Counter
from datetime import datetime, timezone

R = Path(__file__).resolve().parents[1]
def read(path):
    return json.loads((R/path).read_text(encoding='utf-8'))
def write(path, value):
    (R/path).write_text(json.dumps(value,indent=2),encoding='utf-8')

cases = [
('Cold host/demo loading','PASS','Initial demo and Start reached; readiness distinguished from document load.','evidence/screenshots/demo-first-launch.png'),
('Iframe/canvas discovery','PASS','Cross-origin Cocos canvas identified.','evidence/performance/cold-loaded.json'),
('Rules/paytable discovery and capture','PASS','Both tabs and scrollable sections captured; pre-rules restart deviation disclosed.','evidence/rules/rules-top.png'),
('Normal spin lifecycle','PASS','Spin, cascades and return to idle observed.','evidence/screenshots/normal-spin-settled.png'),
('Rapid double-click','PASS','One 0.20 debit in one double-click sample; final award 4.52 reconciled.','evidence/screenshots/viewport-small-mobile.png'),
('Active-round bet adjustment','PASS','Plus input during active round did not change 0.20 accepted bet.','evidence/screenshots/active-controls.png'),
('Minimum bet boundary','PASS','Repeated decrement stayed at 0.20.','evidence/screenshots/minimum-bet-boundary-repeat.png'),
('Maximum bet boundary','PASS','Max Bet applied; subsequent plus input retained 40.00.','evidence/screenshots/verified-max-bet-boundary.png'),
('Settled balance reconciliation','PASS','Three initial round totals reconciled; no backend-ledger assertion.','evidence/screenshots/normal-spin-settled.png'),
('Cascading transitions','PASS','Winning-symbol removal, new symbols, additional awards and settlement observed visually.','evidence/screenshots/third-round-later.png'),
('Cat multiplier presentation','PASS','Main/bonus multiplier presentations observed; full arithmetic is separate.','evidence/screenshots/bonus-cpu-4x.png'),
('Independent ways/multiplier payout calculation','NOT_TESTED','No complete per-tumble symbol/outcome record; canvas screenshots are insufficient for an exhaustive arithmetic oracle.',''),
('Idle menus and rules closure','PASS','Game Info and menus opened and closed; bet dialog inspected.','evidence/screenshots/game-menu-after-wait.png'),
('Menu input during active round','PASS','Active input caused no observed round interruption; menu opened when idle.','evidence/screenshots/active-controls.png'),
('Auto Spin start/stop','PASS','Selected 10, observed counter 9, pressed Stop and returned to a normal spin control; no full 10-round run.','evidence/screenshots/autoplay-active.png'),
('Turbo control and spin','PASS','Turbo indicator enabled; subsequent spin and settlement observed. Exact speed improvement not measured.','evidence/screenshots/turbo-enabled.png'),
('Buy Feature cost and deduction','PASS','0.40 × 75 = 30.00 shown and deducted on confirmation.','evidence/screenshots/bonus-entry.png'),
('Purchased free-spin entry','PASS','Feature entered and remaining counter plus initial multiplier observed. Exact award splash was not captured.','evidence/screenshots/repro2-bonus-before-interruption.png'),
('Uninterrupted bonus completion and total settlement','NOT_TESTED','Both purchased feature sessions were interrupted for recovery validation within the timebox.',''),
('Bonus retrigger','NOT_TESTED','No verified retrigger occurred during observed feature windows; outcomes were not forced.',''),
('Naturally triggered bonus','NOT_TESTED','No natural base-game trigger was observed; only the permitted Buy Feature path was exercised.',''),
('Tab switch during active round','PASS','Two-second tab switch followed by a settled playable round.','evidence/screenshots/normal-spin-settled.png'),
('Resize after active spin input','PASS','Resized 1920×1080 to 1366×768 200 ms after spin input; game continued and remained usable.','evidence/screenshots/resize-during-turbo-round.png'),
('Refresh during active round','PENDING','Awaiting final observed recovery state.','evidence/screenshots/refresh-active-round.png'),
('Brief offline interruption and recovery','FAIL','BUG-001: bonus entitlement discarded after recovery in 2/2 attempts.','evidence/screenshots/repro2-reset-base-game.png'),
]
for name, filename in [('1920×1080','desktop'),('1366×768','laptop'),('320×568','small-mobile'),('375×667','iphone-se'),('360×800','android'),('393×852','modern-iphone'),('844×390','landscape')]:
    cases.append((f'Viewport {name}','PASS','Canvas fit inspected; portrait layout retained. Landscape usability recorded separately; no physical-device claim.',f'evidence/screenshots/viewport-{filename}.png'))
cases += [
('Small-mobile menu/paytable','PASS','Menu and paytable reachable at 320×568 using mouse input.','evidence/screenshots/mobile-paytable.png'),
('Portrait/landscape and fullscreen transitions','PASS','Rotated by resizing and opened/closed host overlay; Close ended demo. Preservation on Close not asserted.','evidence/screenshots/host-small-mobile.png'),
('Cold/warm loading and resources','PASS','Individual fresh-context and same-context warm samples captured; not a controlled benchmark.','evidence/performance/cold-loaded.json'),
('Bounded CPU/animation observation','PASS','Game-frame 4× CPU command applied and reset; buffer reset and metrics captured. No production-performance defect inferred.','evidence/performance/game-target-cpu-4x.json'),
('Heap and DOM across limited rounds','PASS','Dedicated game-frame heap/DOM before, during and after three initiated rounds plus verified idle captured. No leak conclusion.','evidence/performance/verified-idle-heap.json'),
]

refresh_result = R/'results/refresh_outcome.json'
if refresh_result.exists():
    actual = read('results/refresh_outcome.json')
    cases[23] = (cases[23][0],actual['status'],actual['detail'],actual['evidence'])
rows=[dict(id=f'TC-{i:02}',scenario=n,status=s,detail=d,evidence=e) for i,(n,s,d,e) in enumerate(cases,1)]
counts=Counter(r['status'] for r in rows)
summary=dict(planned=len(rows),executed=counts['PASS']+counts['FAIL'],passed=counts['PASS'],failed=counts['FAIL'],not_tested=counts['NOT_TESTED'],pending=counts['PENDING'],confirmed_critical_major=1,confirmed_minor_trivial=0,suspected_issues=1,optimization_opportunities=1,host_page_issues=0)
findings=[dict(id='BUG-001',classification='CONFIRMED_BUG',severity_category='Critical/Major',severity='Major',title='Network recovery discards purchased free spins and restarts the demo',owner='embedded game demo / integration',attempts=2,reproduced=2,actual='Seven and thirteen remaining free spins lost; both recoveries reset demo balance to 100000000.00.',expected='Resume interrupted session according to in-game Disconnection rule.',evidence=['evidence/screenshots/repro2-reconnected.png','evidence/screenshots/repro2-reset-base-game.png','evidence/rules/rules-06.png','evidence/console/BUG-001-correlated-events.json']),dict(id='SUS-001',classification='SUSPECTED_ISSUE',severity_category=None,title='Unhandled isEGTD null-reference exception during demo reopen',occurrences=1,exact_sequence_attempts=1,impact='No player-visible failure established; not a confirmed gameplay defect.',evidence=['evidence/console/events.jsonl']),dict(id='OPT-001',classification='OPTIMIZATION_OPPORTUNITY',severity_category=None,title='Small financial text and peripheral controls in portrait playfield at landscape viewport',impact='Readability/targeting observation; intentional orientation layout not classified as a defect.',evidence=['evidence/screenshots/viewport-landscape.png'])]
write('results/findings.json',dict(generated_at=datetime.now(timezone.utc).isoformat(),summary=summary,findings=findings,not_tested=[r for r in rows if r['status']=='NOT_TESTED']))
write('results/scenarios.json',rows)
lines=['# Test coverage','',f"Planned: {len(rows)}. Executed: {summary['executed']}. PASS: {summary['passed']}. FAIL: {summary['failed']}. NOT_TESTED: {summary['not_tested']}. Pending: {summary['pending']}.",'','Counts represent scenario objectives, not individual commands, screenshots, spins or reproduction attempts. PASS is limited to the stated objective. Multiple failed recovery triggers can map to one defect.','', '| ID | Scenario | Status | Observation / limitation | Evidence |','|---|---|---|---|---|']
for r in rows:
    e=f"[evidence](../{r['evidence']})" if r['evidence'] else '—'
    lines.append(f"| {r['id']} | {r['scenario']} | {r['status']} | {r['detail']} | {e} |")
(R/'results/test_coverage.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')

perf={}
for f in (R/'evidence/performance').glob('*.json'):
    d=json.loads(f.read_text()); item={'game_heap':d.get('game_cdp',[]),'frames':[]}
    for frame in d['pages']:
        a=frame.get('data',{});q=a.get('qa') or {};fr=sorted(q.get('frames',[]));rr=a.get('resources',[])
        item['frames'].append(dict(url=frame.get('url'),raf_sample_count=len(fr),raf_total_ms=sum(fr),raf_median_ms=fr[len(fr)//2] if fr else None,raf_p95_ms=fr[min(len(fr)-1,int(len(fr)*.95))] if fr else None,raf_max_ms=max(fr) if fr else None,long_tasks=q.get('longTasks',[]),resource_count=len(rr),transfer_bytes=sum(x['transferSize'] for x in rr)))
    perf[f.stem]=item
write('results/performance_summary.json',perf)

events=read('results/execution_log.json')
tags={'G13_bonus_throttle_network_recovery','G14_disconnect_ok_recovery','G15_resume_after_network','V01_reproduce_bonus_recovery','V02_reproduce_resume_result'}
correlated=[]
for row in events:
    if row.get('scenario') not in tags:continue
    if row['kind']=='command_complete':
        correlated.append({k:row[k] for k in ('timestamp','scenario','kind','command')})
    else:correlated.append(row)
write('evidence/console/BUG-001-correlated-events.json',correlated)
network=[json.loads(s) for s in (R/'evidence/network/events.jsonl').read_text().splitlines()]
write('evidence/network/BUG-001-failed-spin-requests.json',[x for x in network if x['kind']=='requestfailed' and '/spin' in x.get('url','')])
print(json.dumps(summary))
