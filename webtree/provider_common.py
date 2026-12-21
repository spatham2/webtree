"""Shared provider parsing helpers."""
import datetime
import json
import re
import shlex
import sqlite3

from webtree.repositories import resolve_repo_root
from webtree.sessions import Session, NormalizedMessage, _iso_from_mtime, json_entries

def partial_codex_meta(raw):
    """Extract complete fields from a session_meta prefix with huge instructions."""
    source = raw.decode('utf-8', errors='ignore')
    if not re.search(r'"type"\s*:\s*"session_meta"', source):
        return None
    payload_start = re.search(r'"payload"\s*:\s*\{', source)
    if not payload_start:
        return None
    payload = source[payload_start.end():]
    decoder = json.JSONDecoder()
    fields = {}
    while payload:
        try:
            key, end = decoder.raw_decode(payload.lstrip())
            payload = payload.lstrip()[end:].lstrip()
            if not payload.startswith(':'):
                break
            payload = payload[1:].lstrip()
            value, end = decoder.raw_decode(payload)
            fields[key] = value
            payload = payload[end:].lstrip()
            if not payload.startswith(','):
                break
            payload = payload[1:].lstrip()
        except (ValueError, TypeError):
            break
    return {'type': 'session_meta', 'payload': fields} if fields.get('id') else None


def header(path):
    """Bound reads even when the first JSONL record is enormous."""
    with path.open('rb') as stream:
        raw = stream.read(8192)
    for line in raw.splitlines():
        try:
            obj = json.loads(line)
            if isinstance(obj, dict):
                yield obj
        except (ValueError, UnicodeError):
            partial = partial_codex_meta(line)
            if partial:
                yield partial


def rows(db, table):
    with sqlite3.connect(db.resolve().as_uri() + '?mode=ro', uri=True, timeout=1) as conn:
        conn.row_factory = sqlite3.Row
        return [dict(row) for row in conn.execute(f'SELECT * FROM "{table.replace(chr(34), chr(34)*2)}"')]


def read_json(path):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def timestamp(value, fallback):
    if isinstance(value, (int, float)):
        return _iso_from_mtime(value / 1000 if value > 1e12 else value)
    if isinstance(value, str) and value:
        try:
            return datetime.datetime.fromisoformat(value.replace("Z", "+00:00")).isoformat()
        except ValueError:
            pass
    return _iso_from_mtime(fallback)


def make_session(provider, path, native, cwd='', branch='', title='', prompt='', created=None, **fields):
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", native) or native in (".", ".."):
        raise ValueError("invalid session ID")
    stat = path.stat()
    if cwd.startswith("file://"):
        from urllib.parse import unquote, urlparse
        cwd = unquote(urlparse(cwd).path)
    root = resolve_repo_root(cwd)
    command = {'codex': 'codex resume', 'antigravity': 'agy --conversation'}[provider]
    return Session(
        session_id=f'{provider}:{native}', native_id=native, provider=provider,
        project=root or '(unknown repository)', repo_root=root, path=path.resolve(),
        title=title or (prompt.splitlines()[0][:80] if prompt else native[:8]),
        title_source='ai' if title else 'prompt' if prompt else 'id', first_prompt=prompt[:2000],
        cwd=cwd, git_branch=branch, model=fields.pop('model', ''),
        created=timestamp(created, stat.st_ctime), modified=_iso_from_mtime(stat.st_mtime),
        file_size=stat.st_size, lifetime_tokens=fields.pop('lifetime_tokens', 0),
        cache_read_tokens=0, context_tokens=0, message_count=0,
        resume_command=f'{command} {shlex.quote(native)}', **fields,
    )


def message(entry):
    payload = entry.get('payload') or entry.get('message') or entry
    if not isinstance(payload, dict):
        return '', ''
    role = payload.get('role') or entry.get('role') or entry.get('type', '')
    for key in ('userInput', 'user_input', 'userMessage', 'user_message', 'assistantMessage', 'assistant_message', 'modelResponse', 'model_response'):
        if key in payload:
            value = payload[key]
            if isinstance(value, dict):
                value = value.get('text') or value.get('content') or value.get('message') or ''
            if isinstance(value, str):
                return ('user' if key.startswith('user') else 'assistant'), value
    kind = payload.get('type', '')
    if kind == 'user_message':
        return 'user', payload.get('message', '')
    if kind == 'agent_message':
        return 'assistant', payload.get('message', '')
    content = payload.get('content') or payload.get('text') or payload.get('message') or ''
    if isinstance(content, list):
        content = '\n'.join(str(block.get('text', '')) for block in content if isinstance(block, dict))
    if isinstance(content, dict):
        content = content.get('text', '')
    normalized = str(role).lower()
    if normalized in ('human', 'user_message', 'user_input'):
        normalized = 'user'
    elif normalized in ('assistant_message', 'model_response', 'agent_message'):
        normalized = 'assistant'
    return normalized, content if isinstance(content, str) else ''


def load_messages(path):
    parts = []
    events = []
    for entry in json_entries(path):
        role, content = message(entry)
        if role in ('user', 'assistant', 'model', 'agent') and isinstance(content, str) and content.strip():
            normalized = NormalizedMessage("user" if role == "user" else "assistant", content.strip())
            # Codex writes response items and duplicate display events.
            if entry.get('type') == 'event_msg':
                events.append(normalized)
            else:
                parts.append(normalized)
    return parts or events




class IncrementalProvider:
    def scan_incremental(self, since_ms: int) -> list[Session]:
        if hasattr(self, 'refresh'):
            self.refresh()
        sessions = []
        for path in self.paths():
            try:
                if path.stat().st_mtime * 1000 >= since_ms:
                    sessions.append(self.parse_session_header(path))
            except (OSError, ValueError, TypeError, KeyError):
                continue
        return sessions
