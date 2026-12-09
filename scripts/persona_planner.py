"""Bounded Multi-Persona QA Planner and reproducible ActionTraceRecorder."""

from datetime import datetime, timezone
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PERSONAS_CONFIG = ROOT / 'personas/personas_config.json'
DEFAULT_KNOWLEDGE_PATH = ROOT / 'memory/hermes_knowledge.json'

_CHECK_TO_ACTION = (
    ('BOUNDARY-001', 'slow_network_double_submit'),
    ('REC-001', 'reload_recovery'),
    ('NET-001', 'offline_reconnect'),
    ('CHAOS-MID-SPIN-BET', 'mid_spin_bet_change'),
    ('NEG-011', 'tab_background'),
    ('NEG-', 'mocked_negative'),
    ('BET-', 'bet_adjustment'),
    ('UI-VISUAL', 'visual_hud_audit'),
    ('UI-VIEWPORT', 'viewport_audit'),
    ('FIN-012', 'rapid_double_click'),
    ('AUTO-', 'autoplay'),
    ('SET-', 'settings_menu'),
    ('UX-001', 'slam_stop'),
    ('PAY-001', 'dynamic_paytable'),
    ('BONUS', 'bonus_hunt'),
)


def load_game_failure_priorities(game_name, knowledge_path=None):
    """Return prioritized action_types ordered by historical failure frequency from hermes_knowledge.json."""
    if not game_name:
        return [], {}
    kpath = Path(knowledge_path) if knowledge_path else DEFAULT_KNOWLEDGE_PATH
    if not kpath.exists():
        return [], {}
    try:
        kb = json.loads(kpath.read_text(encoding='utf-8'))
    except Exception:
        return [], {}
    game_kb = (kb.get('games') or {}).get(game_name) or {}
    fcounts = dict(game_kb.get('failure_counts') or {})
    # Also consider latest persona_synthesis highlights if failure_counts hasn't been populated yet
    if not fcounts:
        for hl in ((game_kb.get('persona_synthesis') or {}).get('highlights') or []):
            if ':' in str(hl):
                for cid in str(hl).split(':', 1)[1].split(','):
                    cid = cid.strip()
                    if cid:
                        fcounts[cid] = fcounts.get(cid, 0) + 1
    action_scores = {}
    for cid, cnt in fcounts.items():
        up = str(cid).upper()
        for prefix, atype in _CHECK_TO_ACTION:
            if up.startswith(prefix):
                action_scores[atype] = action_scores.get(atype, 0) + int(cnt)
                break
    ordered = [a for a, _ in sorted(action_scores.items(), key=lambda x: (-x[1], x[0]))]
    return ordered, fcounts

ALLOWED_ACTION_TYPES = (
    'normal_spin',
    'rapid_double_click',
    'bet_adjustment',
    'mid_spin_bet_change',
    'autoplay',
    'settings_menu',
    'slam_stop',
    'dynamic_paytable',
    'paytable_inspect',
    'viewport_audit',
    'visual_hud_audit',
    'bonus_hunt',
    'tab_background',
    'offline_reconnect',
    'slow_network_double_submit',
    'reload_recovery',
    'mocked_negative',
    'buy_feature_recovery',
    'perf_heap_check',
)


def load_personas_config(config_path=None):
    """Load persona definitions from personas/personas_config.json."""
    path = Path(config_path) if config_path else DEFAULT_PERSONAS_CONFIG
    if not path.exists():
        raise FileNotFoundError(f'Personas config not found: {path}')
    data = json.loads(path.read_text(encoding='utf-8'))
    return data.get('personas') or {}


def list_persona_ids(config_path=None):
    """Return ordered list of configured persona IDs."""
    return list(load_personas_config(config_path).keys())


def build_persona_plan(persona_id, profile=None, flow_rules='', ai_client=None, config_path=None, knowledge_path=None):
    """Generate a bounded JSON execution plan for a persona with Adaptive Priority from Hermes history."""
    personas = load_personas_config(config_path)
    pid = str(persona_id or '').strip().lower()
    if pid not in personas:
        raise ValueError(f'Unknown persona "{persona_id}". Available: {sorted(personas.keys())}')

    spec = personas[pid]
    budget = dict(spec.get('budget') or {})
    max_actions = max(1, int(budget.get('max_actions', 20)))
    max_rounds = max(1, int(budget.get('max_rounds', 20)))
    max_vision_calls = max(0, int(budget.get('max_vision_calls', 5)))

    profile = profile or {}
    default_steps = [dict(s) for s in (spec.get('default_actions') or [])]
    priority_actions, failure_counts = load_game_failure_priorities(profile.get('name'), knowledge_path=knowledge_path)
    planner_mode = 'deterministic'
    steps = default_steps

    if ai_client is not None:
        coords_present = sorted(k for k, v in (profile.get('coords') or {}).items() if v is not None)
        caps = profile.get('capabilities') or {}
        hotspot_hint = f'Historical failure hotspots for this game (prioritize early): {failure_counts} -> actions {priority_actions}.\n' if priority_actions else ''
        prompt = (
            f'You are planning a bounded QA run for persona "{pid}" ({spec.get("name")} — {spec.get("focus_area")}).\n'
            f'Persona Goal: {spec.get("description")}\n'
            f'Oracles: {spec.get("oracles")}\n'
            f'Game: {profile.get("name", "unknown")} | Coords available: {coords_present} | Capabilities: {caps}\n'
            f'{hotspot_hint}'
            f'Budget caps: max_actions={max_actions}, max_rounds={max_rounds}, max_vision_calls={max_vision_calls}.\n'
            f'Allowed action_type values ONLY: {list(ALLOWED_ACTION_TYPES)}.\n'
            f'{("Flow rules:\n" + str(flow_rules)[:1200] + "\n") if flow_rules else ""}'
            'Return strict JSON: {"steps": [{"action_type": str, "params": dict, "reason": str}]} '
            f'with at most {max_actions} steps tailored to this persona.'
        )
        try:
            raw = ai_client.text_json(prompt)
            cand = raw.get('steps') if isinstance(raw, dict) else None
            if isinstance(cand, list):
                valid = []
                for item in cand:
                    if not isinstance(item, dict):
                        continue
                    atype = str(item.get('action_type') or '').strip()
                    if atype in ALLOWED_ACTION_TYPES:
                        valid.append({
                            'action_type': atype,
                            'params': item.get('params') if isinstance(item.get('params'), dict) else {},
                            'reason': str(item.get('reason') or ''),
                        })
                if valid:
                    steps = valid
                    planner_mode = 'ai'
        except Exception:
            planner_mode = 'deterministic'

    # Adaptive Priority Reordering (keep first baseline spin/audit at index 0, bubble historically failing actions right after)
    if priority_actions and len(steps) > 2:
        anchor = steps[:1]
        rest = steps[1:]
        pri_rank = {a: idx for idx, a in enumerate(priority_actions)}
        boosted = [s for s in rest if s.get('action_type') in pri_rank]
        boosted.sort(key=lambda s: pri_rank[s['action_type']])
        normal = [s for s in rest if s.get('action_type') not in pri_rank]
        steps = anchor + boosted + normal

    # Enforce strict step budget cap
    bounded_steps = steps[:max_actions]
    return {
        'persona': pid,
        'name': spec.get('name', pid),
        'focus_area': spec.get('focus_area', ''),
        'description': spec.get('description', ''),
        'oracles': list(spec.get('oracles') or []),
        'planner_mode': planner_mode,
        'adaptive_priorities': priority_actions,
        'budget': {
            'max_actions': max_actions,
            'max_rounds': max_rounds,
            'max_vision_calls': max_vision_calls,
        },
        'steps': bounded_steps,
    }


class ActionTraceRecorder:
    """Records reproducible action steps and enforces persona action/vision budgets."""

    def __init__(self, persona, max_actions=25, max_vision_calls=5):
        self.persona = str(persona or 'standard')
        self.max_actions = max(1, int(max_actions))
        self.max_vision_calls = max(0, int(max_vision_calls))
        self.vision_calls_used = 0
        self.entries = []

    def can_run_step(self):
        return len(self.entries) < self.max_actions

    def can_use_vision(self):
        return self.vision_calls_used < self.max_vision_calls

    def record_vision_call(self):
        self.vision_calls_used += 1

    def record_step(self, action_type, target_coords=None, delay_ms=0, state_before=None, state_after=None, outcome='pass', detail=None):
        """Append a single structured action trace record respecting max_actions."""
        if not self.can_run_step():
            return None
        entry = {
            'step_index': len(self.entries) + 1,
            'timestamp': datetime.now(timezone.utc).isoformat(),
            'persona': self.persona,
            'action_type': str(action_type),
            'target_coords': target_coords,
            'delay_ms': int(delay_ms or 0),
            'state_before': state_before if state_before is not None else {},
            'state_after': state_after if state_after is not None else {},
            'outcome': str(outcome or 'pass'),
        }
        if detail:
            entry['detail'] = str(detail)
        self.entries.append(entry)
        return entry

    def to_dict(self):
        return {
            'persona': self.persona,
            'budget': {
                'max_actions': self.max_actions,
                'actions_executed': len(self.entries),
                'max_vision_calls': self.max_vision_calls,
                'vision_calls_used': self.vision_calls_used,
            },
            'steps': list(self.entries),
        }

    def save(self, output_path):
        path = Path(output_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.to_dict(), indent=2), encoding='utf-8')
        return path


def build_plan_from_action_trace(trace_path):
    """Convert a previously recorded action_trace.json into a deterministic replay plan."""
    path = Path(trace_path)
    data = json.loads(path.read_text(encoding='utf-8'))
    persona_id = str(data.get('persona') or 'replay')
    raw_steps = data.get('steps') or []
    steps = []
    for item in raw_steps:
        atype = item.get('action_type')
        if not atype or atype not in ALLOWED_ACTION_TYPES:
            continue
        steps.append({
            'action_type': atype,
            'params': {},
            'delay_ms': int(item.get('delay_ms') or 0),
            'reason': f"Replay step {item.get('step_index', len(steps) + 1)} (orig_outcome={item.get('outcome', 'unknown')})",
        })
    budget = data.get('budget') or {}
    return {
        'persona': persona_id,
        'name': f'Replay ({persona_id})',
        'focus_area': f'Deterministic replay of {path.name}',
        'description': f'Replays exact recorded action sequence from {path}',
        'oracles': ['deterministic_replay'],
        'planner_mode': 'replay',
        'replay_source': str(path),
        'budget': {
            'max_actions': max(len(steps), int(budget.get('max_actions', 25))),
            'max_rounds': 40,
            'max_vision_calls': int(budget.get('max_vision_calls', 5)),
        },
        'steps': steps,
    }
