"""Antigravity conversation and workspace metadata adapter."""
import json
import sqlite3
import time
import datetime

from webtree.provider_common import IncrementalProvider, header, rows, read_json, message, make_session, load_messages, timestamp
from webtree.sessions import json_entries

def nested_records(value):
    if isinstance(value, dict):
        yield value
        for key, child in value.items():
            if isinstance(child, dict):
                yield {**child, '_key': key}
            yield from nested_records(child)
    elif isinstance(value, list):
        for child in value:
            yield from nested_records(child)


def find_field(records, *keys):
    for record in records:
        for key in keys:
            value = record.get(key)
            if isinstance(value, str) and value:
                return value
    return ''


class AntigravityProvider(IncrementalProvider):
    name = 'antigravity'

    def __init__(self, roots, registry):
        self.roots = tuple(dict.fromkeys(root.resolve() for root in roots if not root.name.endswith("-backup")))
        self.registry = registry
        self.metadata = {}
        self.launches = []
        self.errors = []

    def get_watch_paths(self):
        return [self.registry, *(p for root in self.roots for p in (root/'brain', root/'conversation_summaries.db', root/'conversation_summaries.db-wal', root/'cache/last_conversations.json')),
                *(p for root in self.roots for name in ('task.md', 'implementation_plan.md', 'walkthrough.md') for p in root.glob(f'brain/*/**/{name}'))]

    def paths(self):
        return sorted(p for root in self.roots for p in root.glob('brain/*/.system_generated/logs/transcript_full.jsonl'))

    def refresh(self):
        self.metadata, self.errors = {}, []
        self.launches = list(json_entries(self.registry)) if self.registry.is_file() else []
        for root in self.roots:
            records = list(nested_records(read_json(root/'cache/last_conversations.json')))
            db = root/'conversation_summaries.db'
            if db.is_file():
                try:
                    with sqlite3.connect(db.resolve().as_uri()+'?mode=ro', uri=True, timeout=1) as conn:
                        tables = conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
                    for (table,) in tables:
                        records.extend(rows(db, table))
                except (sqlite3.Error, OSError) as exc:
                    self.errors.append(str(exc))
            for row in records:
                native = find_field([row], 'conversation_id', 'conversationId', 'trajectory_id', 'trajectoryId', 'id', 'uuid', '_key')
                if native:
                    self.metadata.setdefault((root, native), []).append(row)

    def parse_session_header(self, path):
        brain = path.parents[2]
        native = brain.name
        records = list(header(path))
        meta = self.metadata.get((brain.parent.parent, native), [])
        expanded = list(nested_records(meta + records))
        for row in list(expanded):
            for value in row.values():
                if isinstance(value, str) and value.startswith(('{', '[')):
                    try:
                        expanded.extend(nested_records(json.loads(value)))
                    except ValueError:
                        pass
        cwd = find_field(expanded, 'cwd', 'repoRoot', 'workspace_path', 'workspacePath', 'workspaceUri', 'workspace_uri', 'workingDirectory', 'working_directory', 'workingDirectoryUri', 'workspace_root', 'workspaceRoot')
        if not records and not meta:
            raise ValueError('missing Antigravity transcript metadata')
        if not cwd:
            cwd = next((v for r in expanded for v in r.values() if isinstance(v, str) and v.startswith('file:///')), '')
        branch = find_field(expanded, 'gitBranch', 'git_branch', 'branch')
        created = next((r[k] for r in expanded for k in ('createdAt', 'created_at', 'timestamp') if r.get(k)), None)
        registered = False
        if not cwd:
            creation_time = datetime.datetime.fromisoformat(timestamp(created, brain.stat().st_ctime)).timestamp()
            candidates = [r for r in self.launches if r.get('cli') in ('agy', 'antigravity') and isinstance(r.get('ts'), (int, float)) and abs(r['ts']/1000 - creation_time) <= 10]
            if len(candidates) == 1:
                cwd = candidates[0].get('cwd') or candidates[0].get('repoRoot', '')
                branch = branch or candidates[0].get('branch', '')
                registered = True
        parent = find_field(expanded, 'parentTrajectoryId', 'parent_trajectory_id', 'parentSessionId', 'parent_id', 'parentConversationId', 'parent_conversation_id', 'parentTrajectoryRef')
        prompt = next((content for e in records for role, content in [message(e)] if role == 'user' and content), '')
        title = find_field(list(nested_records(meta)), 'title', 'summary', 'name')
        prompt = prompt or find_field(expanded, 'firstUserPrompt', 'first_user_prompt', 'userPrompt', 'user_prompt')
        artifacts = tuple(str(p.resolve()) for name in ('task.md', 'implementation_plan.md', 'walkthrough.md') for p in brain.glob(f'**/{name}') if p.is_file())
        explicit_agent = any(r.get('isSubagent') is True or r.get('is_subagent') is True or r.get('userInitiated') is False for r in expanded)
        return make_session(self.name, path, native, cwd, branch, title, prompt, created,
                            repo_attribution="registry" if registered else "metadata" if cwd else "unknown",
                            is_subagent=bool(parent or explicit_agent or (not meta and not prompt and not registered)),
                            parent_session_id=f'antigravity:{parent}' if parent else None, artifact_paths=artifacts,
                            status='active' if time.time()-path.stat().st_mtime < 120 else 'idle')

    def load_transcript(self, session):
        return load_messages(session.path)


