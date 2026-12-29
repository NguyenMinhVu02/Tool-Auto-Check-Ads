"""Gemini Developer API with the user's own key: storage on this machine, model choice, HTTP calls.

The key is kept in one file in the user's data folder. It is sent only to Google, only in a
header, and must never reach logs, reports or the web API responses.
"""
import json
import os
import re
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

from platformdirs import user_data_path

API = 'https://generativelanguage.googleapis.com/v1beta'
KEY_PAGE = 'https://aistudio.google.com/api-keys'
# Free keys have no Pro quota and only about 20 Flash requests a day; Flash-Lite has hundreds.
MODEL_FAMILIES = ('flash-lite', 'flash')
TRANSIENT = {408, 500, 502, 503, 504}


class GeminiError(Exception):
    """`daily`: the day's allowance is used up. `no_allowance`: this key can never use the model."""

    def __init__(self, message, status=None, retry_delay=None, daily=False, no_allowance=False):
        super().__init__(message)
        self.status, self.retry_delay = status, retry_delay
        self.daily, self.no_allowance = daily, no_allowance

    @property
    def transient(self):
        return self.status is None or self.status in TRANSIENT


# ------------------------------------------------------------------ saved key

def key_file():
    override = os.environ.get('APK_AUDIT_DATA_DIR')
    return (Path(override).expanduser() if override else user_data_path('apk-audit', appauthor=False)) / 'gemini.json'


def load():
    try:
        saved = json.loads(key_file().read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    if not isinstance(saved, dict) or not all(isinstance(saved.get(k), str) and saved[k] for k in ('key', 'model')):
        return None
    return {'key': saved['key'], 'model': saved['model']}


def save(key, model):
    path = key_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    # mkstemp creates the file readable by this user only; the rename keeps that.
    descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix='.gemini-', suffix='.tmp')
    try:
        with os.fdopen(descriptor, 'w', encoding='utf-8') as stream:
            json.dump({'key': key.strip(), 'model': model}, stream)
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def delete():
    key_file().unlink(missing_ok=True)


# ------------------------------------------------------------------ HTTP

def request(path, key, body=None, timeout=60):
    """One call; every failure becomes a GeminiError that is safe to show."""
    data = None if body is None else json.dumps(body, ensure_ascii=False).encode('utf-8')
    call = urllib.request.Request(f'{API}/{path}', data=data,
                                  headers={'Content-Type': 'application/json', 'x-goog-api-key': key})
    try:
        with urllib.request.urlopen(call, timeout=timeout) as response:
            value = json.loads(response.read().decode('utf-8'))
    except urllib.error.HTTPError as exc:
        with exc:
            raw = exc.read().decode('utf-8', errors='replace')
        raise _http_error(exc.code, raw, key) from None
    except (OSError, ValueError) as exc:
        reason = str(getattr(exc, 'reason', exc)).replace(key, '***')
        raise GeminiError(f'Không gọi được Gemini, kiểm tra kết nối mạng: {reason}') from None
    if not isinstance(value, dict):
        raise GeminiError('Gemini trả dữ liệu không đúng định dạng')
    return value


def _http_error(status, raw, key):
    try:
        info = json.loads(raw)['error']
        message, details = str(info.get('message') or ''), info.get('details') or []
    except (ValueError, KeyError, TypeError, AttributeError):
        message, details = raw[:200], []
    details = [item for item in details if isinstance(item, dict)]
    message = ' '.join(message.split()).replace(key, '***')[:400]
    if status == 401 or any(item.get('reason') == 'API_KEY_INVALID' for item in details):
        return GeminiError('Gemini API key không hợp lệ hoặc đã bị xóa. Tạo key mới rồi dán lại ở Thiết lập máy.', status)
    if status == 403:
        return GeminiError(f'Gemini API key không có quyền dùng: {message}', status)
    if status == 404:
        return GeminiError('Model Gemini đang dùng không còn. Bấm Kiểm tra lại key ở Thiết lập máy để chọn model mới.', status)
    if status == 429:
        quotas = ' '.join(str(v.get('quotaId', '')) for item in details
                          for v in item.get('violations') or [] if isinstance(v, dict))
        delay = next((item['retryDelay'] for item in details if isinstance(item.get('retryDelay'), str)), None)
        seconds = re.match(r'([\d.]+)s$', delay or '') or re.search(r'retry in ([\d.]+)s', message)
        return GeminiError(f'Gemini báo vượt hạn mức: {message}', status,
                           retry_delay=float(seconds.group(1)) if seconds else None,
                           daily='PerDay' in quotas or 'quota_exceeded' in raw,
                           no_allowance=bool(re.search(r'limit: 0\b', message)))
    return GeminiError(f'Gemini báo lỗi {status}: {message}', status)


def generate(key, model, body, timeout=180):
    return request(f'models/{model}:generateContent', key, body, timeout)


# ------------------------------------------------------------------ model choice

def thinking(model):
    """Low effort like the other engines; models before Gemini 3 reject this setting."""
    major = re.match(r'gemini-(\d+)', model)
    return {'thinkingConfig': {'thinkingLevel': 'LOW'}} if major and int(major.group(1)) >= 3 else {}


def _candidates(key):
    names, token = [], ''
    for _ in range(10):
        page = request('models?pageSize=1000' + (f'&pageToken={token}' if token else ''), key, timeout=20)
        names += [str(item.get('name', '')).removeprefix('models/') for item in page.get('models') or []
                  if 'generateContent' in (item.get('supportedGenerationMethods') or ['generateContent'])]
        token = page.get('nextPageToken')
        if not token:
            break
    found = []
    for rank, family in enumerate(MODEL_FAMILIES):
        for name in names:
            # Exact names only: previews and "-latest" change under the user's feet.
            match = re.fullmatch(rf'gemini-(\d+)(?:\.(\d+))?-{family}', name)
            if match:
                found.append((rank, -int(match.group(1)), -int(match.group(2) or 0), name))
    return [name for *_, name in sorted(set(found))]


def check_key(key):
    """Newest stable Flash-Lite this key can really use; raises GeminiError when the key is unusable."""
    key = key.strip() if isinstance(key, str) else ''
    if not re.fullmatch(r'[\x21-\x7e]{20,4096}', key):
        raise GeminiError('Gemini API key không hợp lệ: hãy chép lại nguyên key, không có dấu cách.')
    problem = None
    for model in _candidates(key):
        try:
            generate(key, model, {'contents': [{'role': 'user', 'parts': [{'text': 'Trả lời: ok'}]}],
                                  'generationConfig': thinking(model)}, timeout=30)
            return model
        except GeminiError as exc:
            # Busy or used up for now still proves that the key can use this model.
            if (exc.status == 429 and not exc.no_allowance) or exc.status in TRANSIENT:
                return model
            if exc.status is None or exc.status == 401:
                raise
            problem = exc
    raise problem or GeminiError('Key này không dùng được model Gemini Flash-Lite hoặc Flash nào.')
