"""Provider adapters and persistent, incremental conversation index."""

import dataclasses
import datetime
import hashlib
import json
import pathlib
import sqlite3
import threading
import time
from collections import Counter
from typing import Protocol

from webtree.provider_claude import ClaudeProvider
from webtree.provider_codex import CodexProvider
from webtree.provider_antigravity import AntigravityProvider
from webtree.sessions import Session, NormalizedMessage, render_messages


class SessionProvider(Protocol):
    name: str
    def get_watch_paths(self) -> list[pathlib.Path]: ...
    def paths(self) -> list[pathlib.Path]: ...
    def scan_incremental(self, since_ms: int) -> list[Session]: ...
    def parse_session_header(self, path: pathlib.Path) -> Session: ...
    def load_transcript(self, session: Session) -> list[NormalizedMessage]: ...


class ConversationIndex:
    """Cache parsed records by file and metadata fingerprint, including across restarts."""

    def __init__(self, providers, cache_path):
        self.providers = {p.name: p for p in providers}
        self.cache_path = cache_path
        self.lock = threading.RLock()
        self.diagnostics = {}
        self._sessions = {}
        self._stamp = None

    def transcript_paths(self):
        return [path for p in self.providers.values() for path in p.paths()]

    def stamp(self):
        values = []
        for provider in self.providers.values():
            for path in provider.paths() + provider.get_watch_paths():
                try:
                    stat = path.stat()
                    values.append((str(path), stat.st_mtime_ns, stat.st_size))
                except OSError:
                    continue
        return hashlib.sha256(repr(values).encode()).hexdigest()

    def all(self):
        with self.lock:
            stamp = self.stamp()
            if stamp == self._stamp:
                for session in self._sessions.values():
                    if session.status == 'active' and time.time()-datetime.datetime.fromisoformat(session.modified).timestamp() >= 120:
                        session.status = 'idle'
                return dict(self._sessions)
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            with sqlite3.connect(self.cache_path) as db:
                db.execute('CREATE TABLE IF NOT EXISTS sessions (path TEXT PRIMARY KEY, fingerprint TEXT, data TEXT)')
                result = {}
                self.diagnostics = {}
                seen_paths = set()
                for provider in self.providers.values():
                    errors = []
                    try:
                        if hasattr(provider, 'refresh'):
                            provider.refresh()
                            errors.extend(provider.errors)
                        watch = []
                        for watch_path in provider.get_watch_paths():
                            if watch_path.is_file():
                                st = watch_path.stat()
                                watch.append((str(watch_path), st.st_mtime_ns, st.st_size))
                        for path in provider.paths():
                            try:
                                stat = path.stat()
                                seen_paths.add(str(path))
                                extra = provider.fingerprint(path) if hasattr(provider, 'fingerprint') else ()
                                fingerprint = repr((4, stat.st_mtime_ns, stat.st_size, watch, extra))
                                cached = db.execute('SELECT data FROM sessions WHERE path=? AND fingerprint=?', (str(path), fingerprint)).fetchone()
                                if cached:
                                    data = json.loads(cached[0])
                                    data['path'] = pathlib.Path(data['path'])
                                    session = Session(**data)
                                else:
                                    session = provider.parse_session_header(path)
                                    if session.provider == 'antigravity' and not session.repo_root:
                                        previous = db.execute('SELECT data FROM sessions WHERE path=?', (str(path),)).fetchone()
                                        if previous:
                                            attribution = json.loads(previous[0])
                                            if attribution.get('repo_attribution') == 'registry':
                                                session.repo_root = attribution['repo_root']
                                                session.project = attribution['project']
                                                session.cwd = attribution['cwd']
                                                session.git_branch = session.git_branch or attribution['git_branch']
                                                session.repo_attribution = 'registry'
                                                if not session.parent_session_id:
                                                    session.is_subagent = attribution['is_subagent']
                                    data = dataclasses.asdict(session)
                                    data['path'] = str(session.path)
                                    db.execute('INSERT OR REPLACE INTO sessions VALUES (?, ?, ?)', (str(path), fingerprint, json.dumps(data)))
                                if session.status == 'active' and time.time()-stat.st_mtime >= 120:
                                    session.status = 'idle'
                                if session.session_id not in result or session.modified >= result[session.session_id].modified:
                                    result[session.session_id] = session
                            except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
                                errors.append(f'{path.name}: {exc}')
                    except (OSError, ValueError, sqlite3.Error) as exc:
                        errors.append(str(exc))
                    self.diagnostics[provider.name] = {
                        'errors': errors,
                        'sessions': sum(s.provider == provider.name for s in result.values()),
                        'unattributed': sum(s.provider == provider.name and not s.repo_root and not s.is_subagent for s in result.values()),
                    }
                stale = [row[0] for row in db.execute("SELECT path FROM sessions") if row[0] not in seen_paths]
                db.executemany("DELETE FROM sessions WHERE path=?", [(path,) for path in stale])
                counts = Counter(s.parent_session_id for s in result.values() if s.is_subagent)
                for session in result.values():
                    session.subagent_count = counts[session.session_id]
                    parent = result.get(session.parent_session_id)
                    if parent and not session.repo_root:
                        session.repo_root, session.project, session.cwd = parent.repo_root, parent.project, parent.cwd
                self._sessions, self._stamp = result, stamp
            return dict(result)

    def load_transcript(self, session):
        return render_messages(self.providers[session.provider].load_transcript(session))
