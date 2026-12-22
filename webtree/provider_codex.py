"""Codex rollout and read-only state adapter."""
import json
import sqlite3
import time

from webtree.provider_common import IncrementalProvider, header, rows, message, make_session, load_messages
from webtree.sessions import json_entries

class CodexProvider(IncrementalProvider):
    name = 'codex'

    def __init__(self, root):
        self.root = root.expanduser().resolve()
        self.metadata = {}
        self.rollout_ids = {}
        self.edges = {}
        self.errors = []

    def get_watch_paths(self):
        return [self.root / 'sessions', self.root / 'archived_sessions', *self.root.glob('state_*.sqlite*'), self.root / 'session_index.jsonl']

    def paths(self):
        return sorted(self.root.glob('sessions/**/*.jsonl')) + sorted(self.root.glob('archived_sessions/**/*.jsonl'))

    def refresh(self):
        self.metadata, self.edges, self.errors = {}, {}, []
        dbs = sorted(self.root.glob('state_*.sqlite'), key=lambda p: p.stat().st_mtime, reverse=True)
        if dbs:
            try:
                self.metadata = {r['id']: r for r in rows(dbs[0], 'threads')}
                self.edges = {r.get("child_thread_id") or r.get("child_id"): r for r in rows(dbs[0], "thread_spawn_edges")}
            except (sqlite3.Error, KeyError, OSError) as exc:
                self.errors.append(str(exc))
        self.rollout_ids = {row.get("rollout_path"): key for key, row in self.metadata.items()}
        index = self.root / 'session_index.jsonl'
        if index.is_file():
            for row in json_entries(index):
                if row.get('id') and row.get('thread_name'):
                    self.metadata.setdefault(row['id'], {})['index_name'] = row['thread_name']

    def parse_session_header(self, path):
        records = list(header(path))
        meta = next((e.get('payload', {}) for e in records if e.get('type') == 'session_meta'), {})
        native = meta.get('id') or self.rollout_ids.get(str(path), "")
        if not native:
            raise ValueError('missing Codex session metadata')
        row = self.metadata.get(native, {})
        source = meta.get('source') or row.get('source') or ''
        if isinstance(source, str):
            try:
                source = json.loads(source)
            except ValueError:
                pass
        agent = source.get('subagent') if isinstance(source, dict) else "subagent" if str(source).lower().startswith("subagent") else None
        spawn = agent.get('thread_spawn', {}) if isinstance(agent, dict) else {}
        edge = self.edges.get(native, {})
        parent = (edge.get('parent_thread_id') or edge.get('parent_id') or spawn.get('parent_thread_id')
                  or row.get('attached_thread_parent_id') or meta.get('parent_thread_id') or meta.get('forked_from_id'))
        prompt = next((content for e in records for role, content in [message(e)] if role == 'user' and content and not content.startswith('<')), '')
        git = meta.get('git') or {}
        if not isinstance(git, dict):
            git = {}
        archived = 'archived_sessions' in path.parts or row.get('archived')
        return make_session(self.name, path, native, meta.get('cwd') or row.get('cwd') or '',
                            git.get('branch') or meta.get('git_branch') or row.get('git_branch') or '', row.get('name') or row.get('index_name') or row.get('title') or '',
                            prompt or row.get('first_user_message') or '', meta.get('timestamp') or row.get('created_at'),
                            is_subagent=bool(parent or agent is not None), parent_session_id=f'codex:{parent}' if parent else None,
                            status='archived' if archived else 'idle' if edge.get('status') == 'closed' else 'active' if time.time()-path.stat().st_mtime < 120 else 'idle',
                            model=row.get('model') or '', lifetime_tokens=row.get('tokens_used') or 0)

    def load_transcript(self, session):
        return load_messages(session.path)


