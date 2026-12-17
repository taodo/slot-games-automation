"""Unified OpenAI & Anthropic client using stdlib urllib (supports Vision + JSON output)."""

import base64
import getpass
import json
import os
import re
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

from env_loader import load_dotenv


def _extract_json(text):
    """Parse JSON object from model output, stripping optional markdown fences or prose."""
    cleaned = text.strip()
    fence = re.search(r'```(?:json)?\s*([\s\S]*?)\s*```', cleaned)
    if fence:
        cleaned = fence.group(1).strip()
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError as err:
        decoder = json.JSONDecoder()
        for idx, ch in enumerate(cleaned):
            if ch in '{[':
                try:
                    obj, _ = decoder.raw_decode(cleaned[idx:])
                    return obj
                except json.JSONDecodeError:
                    continue
        raise ValueError(f'{err} (raw={cleaned[:160]!r})') from err


ANTHROPIC_FALLBACK_MODELS = (
    'claude-haiku-5-5',
    'claude-5-5-haiku-latest',
    'claude-sonnet-5-5',
    'claude-haiku-4-5',
    'claude-sonnet-4-5',
)

OPENAI_FALLBACK_MODELS = (
    'gpt-6.1-terra',
    'gpt-6-luna',
    'gpt-5-mini',
    'gpt-4o-mini',
)


class AIProviderClient:
    def __init__(self, provider, api_key, model=None, max_calls=None, system_prompt=None):
        self.provider = provider.lower()
        self.api_key = api_key
        self._explicit_model = model
        self.system_prompt = str(system_prompt).strip() if system_prompt else None
        if model:
            self.model = model
        elif self.provider == 'anthropic':
            self.model = ANTHROPIC_FALLBACK_MODELS[0]
        else:
            self.model = OPENAI_FALLBACK_MODELS[0]
        if max_calls is None:
            try:
                max_calls = int(os.environ.get('AI_MAX_CALLS_PER_RUN', '40'))
            except Exception:
                max_calls = 40
        self.max_calls = max(0, int(max_calls))
        self.usage = {
            'provider': self.provider,
            'model': self.model,
            'calls': 0,
            'max_calls': self.max_calls,
            'budget_exhausted': False,
            'input_tokens': 0,
            'output_tokens': 0,
        }

    def _record_usage(self, res):
        u = res.get('usage') or {}
        self.usage['model'] = self.model
        self.usage['calls'] += 1
        self.usage['input_tokens'] += int(u.get('input_tokens') or u.get('prompt_tokens') or 0)
        self.usage['output_tokens'] += int(u.get('output_tokens') or u.get('completion_tokens') or 0)

    def _post(self, url, headers, payload, timeout=45):
        if self.max_calls > 0 and self.usage['calls'] >= self.max_calls:
            self.usage['budget_exhausted'] = True
            raise RuntimeError(f'AI call budget exhausted ({self.usage["calls"]}/{self.max_calls} calls)')
        models_to_try = [self.model]
        if not self._explicit_model:
            defaults = ANTHROPIC_FALLBACK_MODELS if self.provider == 'anthropic' else OPENAI_FALLBACK_MODELS
            models_to_try = list(dict.fromkeys([self.model, *defaults]))

        last_err = None
        for m in models_to_try:
            body_payload = dict(payload, model=m)
            data = json.dumps(body_payload).encode('utf-8')
            req = urllib.request.Request(url, data=data, headers=headers, method='POST')
            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    self.model = m
                    parsed = json.loads(resp.read().decode('utf-8'))
                    self._record_usage(parsed)
                    return parsed
            except urllib.error.HTTPError as err:
                body = err.read().decode('utf-8', errors='replace')[:400]
                last_err = RuntimeError(f'{self.provider} HTTP {err.code}: {body}')
                if err.code == 404 or 'model_not_found' in body or 'not_found_error' in body:
                    continue
                raise last_err from err
        raise last_err

    def set_persona_soul(self, soul_text):
        """Attach a persona SOUL.md text to Slot #1 (system prompt) for all subsequent calls."""
        self.system_prompt = str(soul_text).strip() if soul_text else None

    def _effective_system_prompt(self, system_prompt=None):
        raw = system_prompt if system_prompt is not None else self.system_prompt
        return str(raw).strip() if raw else ''

    def vision_json(self, image_path, prompt, system_prompt=None):
        """Send an image + prompt and return parsed JSON."""
        raw_bytes = Path(image_path).read_bytes()
        b64 = base64.b64encode(raw_bytes).decode('ascii')
        ext = Path(image_path).suffix.lower()
        mime = 'image/jpeg' if ext in ('.jpg', '.jpeg') else 'image/png'
        sys_txt = self._effective_system_prompt(system_prompt)

        if self.provider == 'anthropic':
            payload = {
                'model': self.model,
                'max_tokens': 1200,
                'messages': [{
                    'role': 'user',
                    'content': [
                        {'type': 'image', 'source': {'type': 'base64', 'media_type': mime, 'data': b64}},
                        {'type': 'text', 'text': prompt + '\nReturn ONLY valid JSON.'},
                    ],
                }],
            }
            if sys_txt:
                payload['system'] = sys_txt
            headers = {
                'x-api-key': self.api_key,
                'anthropic-version': '2023-06-01',
                'content-type': 'application/json',
            }
            res = self._post('https://api.anthropic.com/v1/messages', headers, payload)
            text = ''.join(b.get('text', '') for b in res.get('content', []) if b.get('type') == 'text')
            return _extract_json(text)

        messages = [{
            'role': 'user',
            'content': [
                {'type': 'text', 'text': prompt + '\nReturn ONLY valid JSON.'},
                {'type': 'image_url', 'image_url': {'url': f'data:{mime};base64,{b64}'}},
            ],
        }]
        if sys_txt:
            messages.insert(0, {'role': 'system', 'content': sys_txt})
        payload = {
            'model': self.model,
            'response_format': {'type': 'json_object'},
            'messages': messages,
        }
        headers = {
            'Authorization': f'Bearer {self.api_key}',
            'Content-Type': 'application/json',
        }
        res = self._post('https://api.openai.com/v1/chat/completions', headers, payload)
        text = res['choices'][0]['message']['content']
        return _extract_json(text)

    def text_json(self, prompt, system_prompt=None):
        """Send a text-only prompt and return parsed JSON."""
        sys_txt = self._effective_system_prompt(system_prompt)
        if self.provider == 'anthropic':
            payload = {
                'model': self.model,
                'max_tokens': 1500,
                'messages': [{'role': 'user', 'content': prompt + '\nReturn ONLY valid JSON.'}],
            }
            if sys_txt:
                payload['system'] = sys_txt
            headers = {
                'x-api-key': self.api_key,
                'anthropic-version': '2023-06-01',
                'content-type': 'application/json',
            }
            res = self._post('https://api.anthropic.com/v1/messages', headers, payload)
            text = ''.join(b.get('text', '') for b in res.get('content', []) if b.get('type') == 'text')
            return _extract_json(text)

        messages = [{'role': 'user', 'content': prompt + '\nReturn ONLY valid JSON.'}]
        if sys_txt:
            messages.insert(0, {'role': 'system', 'content': sys_txt})
        payload = {
            'model': self.model,
            'response_format': {'type': 'json_object'},
            'messages': messages,
        }
        headers = {
            'Authorization': f'Bearer {self.api_key}',
            'Content-Type': 'application/json',
        }
        res = self._post('https://api.openai.com/v1/chat/completions', headers, payload)
        text = res['choices'][0]['message']['content']
        return _extract_json(text)

    def validate(self):
        """Verify that the API key is valid with a tiny text request."""
        try:
            self.text_json('Reply with {"ok": true}.')
            return True
        except Exception as err:
            print(f'WARNING: {self.provider.upper()} API key validation failed ({err}); falling back to non-AI mode.')
            return False


def _session_cache_path():
    return Path(tempfile.gettempdir()) / f'qa_ai_session_{os.getppid()}.json'


def resolve_ai_client(api_key_flag='NO', provider_hint='auto', model=None, validate_key=True):
    """Resolve an AIProviderClient when api_key_flag == 'YES', else return None."""
    if str(api_key_flag).strip().upper() != 'YES':
        return None
    load_dotenv()

    hint = (provider_hint or 'auto').strip().lower()
    if hint in ('auto', 'openai') and os.environ.get('OPENAI_API_KEY'):
        client = AIProviderClient('openai', os.environ['OPENAI_API_KEY'].strip(), model=model)
        return client if (not validate_key or client.validate()) else None
    if hint in ('auto', 'anthropic') and os.environ.get('ANTHROPIC_API_KEY'):
        client = AIProviderClient('anthropic', os.environ['ANTHROPIC_API_KEY'].strip(), model=model)
        return client if (not validate_key or client.validate()) else None

    cache_path = _session_cache_path()
    if cache_path.exists():
        try:
            cached = json.loads(cache_path.read_text(encoding='utf-8'))
            c_prov = (cached.get('provider') or '').lower()
            c_key = (cached.get('api_key') or '').strip()
            if c_key and c_prov in ('openai', 'anthropic') and hint in ('auto', c_prov):
                masked = f'{c_key[:6]}...{c_key[-4:]}' if len(c_key) > 12 else '***'
                print(f'Reusing session {c_prov.upper()} key ({masked}) for terminal PID {os.getppid()}')
                client = AIProviderClient(c_prov, c_key, model=model)
                if not validate_key or client.validate():
                    return client
                cache_path.unlink(missing_ok=True)
        except Exception:
            pass

    if not sys.stdin.isatty():
        raise RuntimeError(
            '--API-key YES requires OPENAI_API_KEY or ANTHROPIC_API_KEY env var in non-interactive mode'
        )

    chosen = hint
    if chosen == 'auto':
        raw = input('Select AI provider [openai/anthropic] (default: openai): ').strip().lower()
        chosen = raw if raw in ('openai', 'anthropic') else 'openai'
    key = getpass.getpass(f'Enter {chosen.upper()} API key (hidden, paste & press Enter): ').strip()
    if not key:
        print('WARNING: Empty API key provided; falling back to non-AI mode.')
        return None
    masked = f'{key[:6]}...{key[-4:]}' if len(key) > 12 else '***'
    print(f'OK: Loaded {chosen.upper()} key ({masked}, len={len(key)})')
    client = AIProviderClient(chosen, key, model=model)
    if validate_key and not client.validate():
        return None
    try:
        cache_path.write_text(json.dumps({'provider': chosen, 'api_key': key}), encoding='utf-8')
    except Exception:
        pass
    return client
