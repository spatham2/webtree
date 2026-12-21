"""Claude Code conversation adapter."""
import pathlib
import os
import shlex

from webtree.provider_common import IncrementalProvider, header
from webtree.repositories import resolve_repo_root
from webtree.sessions import Session, _iso_from_mtime, parse_session, load_claude_messages

class ClaudeProvider(IncrementalProvider):
    name = 'claude'

    def __init__(self, root, binary):
        self.root = root
        self.binary = binary

    def get_watch_paths(self):
        return [self.root, *self.root.glob("*/*/custom-title.json")]

    def paths(self):
        return sorted(self.root.glob('*/*.jsonl')) + sorted(self.root.glob('*/*/subagents/*.jsonl'))

    def parse_session_header(self, path):
        if path.parent.name == 'subagents':
            stat = path.stat()
            records = list(header(path))
            cwd = next((e.get('cwd') for e in records if e.get('cwd')), '')
            session = Session(path.stem, path.parent.name, path.resolve(), path.stem, 'id', '', cwd, '', '',
                              _iso_from_mtime(stat.st_ctime), _iso_from_mtime(stat.st_mtime), stat.st_size, 0, 0, 0, 0,
                              native_id=path.stem, repo_root=resolve_repo_root(cwd))
            session.is_subagent = True
            session.parent_session_id = path.parent.parent.name
            session.session_id = f'claude-agent:{session.parent_session_id}:{path.stem}'
            session.project = path.parent.parent.parent.name
            session.resume_command = ''
        else:
            session = parse_session(path)
            if not session.cwd:
                folder = path.parent.name
                override = os.environ.get('CLAUDE_CODE_PROJECT_DIR_NAME')
                candidate = pathlib.Path('/' + folder.lstrip('-').replace('-', '/'))
                if folder != override and candidate.is_dir():
                    session.cwd = str(candidate)
                    session.repo_root = resolve_repo_root(session.cwd)
            session.path = path.resolve()
            session.resume_command = f'{shlex.quote(self.binary)} --resume {shlex.quote(session.native_id)}'
        return session

    def load_transcript(self, session):
        return load_claude_messages(session.path)


