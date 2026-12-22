"""Cross-provider indexing regressions with synthetic CLI state."""
import json
import sqlite3
import subprocess
import time

from webtree import core, config


def write_jsonl(path, *entries):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(''.join(json.dumps(entry) + '\n' for entry in entries))
    return path


def test_triplet_repository_and_subagents(wt, tmp_path, claude_home):
    repo = tmp_path / 'repo'
    repo.mkdir()
    subprocess.run(['git', 'init', '-q', str(repo)], check=True)
    subdir = repo / 'src'
    subdir.mkdir()
    claude = claude_home / 'projects' / '-repo' / 'same.jsonl'
    write_jsonl(claude,
                {'type': 'user', 'uuid': 'old', 'parentUuid': None, 'cwd': str(repo), 'message': {'content': 'abandoned'}},
                {'type': 'user', 'uuid': 'new', 'parentUuid': None, 'cwd': str(repo), 'message': {'content': 'active prompt'}})
    write_jsonl(claude.with_suffix('') / 'subagents' / 'agent-a.jsonl', {'type': 'assistant', 'message': {'content': [{'type': 'text', 'text': 'child'}]}})
    codex = wt.cfg.codex_dir
    path = codex / 'sessions' / '2026/12/20/rollout-same.jsonl'
    write_jsonl(path, {'type': 'session_meta', 'payload': {'id': 'same', 'cwd': str(subdir), 'git': {'branch': 'feature'}, 'base_instructions': 'x' * 100_000}},
                {'type': 'response_item', 'payload': {'type': 'message', 'role': 'user', 'content': [{'type': 'input_text', 'text': 'Codex prompt'}]}})
    write_jsonl(path.with_name('rollout-child.jsonl'), {'type': 'session_meta', 'payload': {'id': 'child', 'cwd': str(repo)}})
    write_jsonl(codex / 'archived_sessions/rollout-archived.jsonl', {'type': 'session_meta', 'payload': {'id': 'archived', 'cwd': str(repo)}})
    with sqlite3.connect(codex / 'state_5.sqlite') as db:
        db.execute('CREATE TABLE threads (id TEXT, title TEXT, cwd TEXT)')
        db.execute('INSERT INTO threads VALUES (?, ?, ?)', ('same', 'Codex title', str(repo)))
        db.execute('CREATE TABLE thread_spawn_edges (parent_thread_id TEXT, child_thread_id TEXT, status TEXT)')
        db.execute('INSERT INTO thread_spawn_edges VALUES (?, ?, ?)', ('same', 'child', 'closed'))
    agy = wt.cfg.antigravity_dirs[0]
    brain = agy / 'brain/same'
    write_jsonl(brain / '.system_generated/logs/transcript_full.jsonl', {'role': 'user', 'content': 'AGY prompt'})
    (brain / 'task.md').write_text('task preview')
    with sqlite3.connect(agy / 'conversation_summaries.db') as db:
        db.execute('CREATE TABLE summaries (conversation_id TEXT, workspace_uri TEXT, title TEXT)')
        db.execute('INSERT INTO summaries VALUES (?, ?, ?)', ('same', subdir.as_uri(), 'AGY title'))
    sessions = wt.list_sessions()
    assert sessions['same'].title == 'active prompt'
    assert 'abandoned' not in wt.index.load_transcript(sessions['same'])
    assert sessions['same'].subagent_count == 1
    assert sessions['codex:same'].title == 'Codex title'
    assert sessions['codex:same'].git_branch == 'feature'
    assert sessions['codex:same'].subagent_count == 1
    assert sessions['codex:child'].is_subagent
    assert sessions['codex:child'].status == 'idle'
    assert sessions['codex:archived'].status == 'archived'
    assert 'Codex prompt' in wt.index.load_transcript(sessions['codex:same'])
    assert sessions['antigravity:same'].artifact_paths == (str(brain / 'task.md'),)
    assert sessions['antigravity:same'].resume_command == 'agy --conversation same'
    assert sessions['codex:same'].resume_command == 'codex resume same'
    group = next(g for g in wt.view()['repositories'] if g['repo_root'] == str(repo))
    assert {s['provider'] for s in group['sessions']} == {'claude', 'codex', 'antigravity'}
    assert len(group['sessions']) == 6
    assert wt.cfg.index_path.is_file()
    assert core.Core(config.Config.from_env()).session('codex:same').title == 'Codex title'


def test_registry_and_schema_errors(wt, tmp_path):
    brain = wt.cfg.antigravity_dirs[0] / 'brain/new'
    write_jsonl(brain / '.system_generated/logs/transcript_full.jsonl', {'type': 'header'})
    write_jsonl(wt.cfg.registry_path, {'ts': int(time.time()*1000), 'cli': 'agy', 'cwd': str(tmp_path), 'branch': 'main'})
    bad = wt.cfg.codex_dir / 'sessions/rollout-bad.jsonl'
    write_jsonl(bad, {'unexpected': 'schema'})
    assert wt.session('antigravity:new').repo_root == str(tmp_path)
    assert not wt.session('antigravity:new').is_subagent
    assert wt.index.diagnostics['codex']['errors']
    write_jsonl(bad, {'type': 'session_meta', 'payload': {'id': 'recovered', 'cwd': str(tmp_path)}})
    assert wt.session('codex:recovered').repo_root == str(tmp_path)
    assert not wt.index.diagnostics['codex']['errors']


def test_repository_resolution_for_worktree_and_uri(tmp_path):
    from webtree.repositories import resolve_repo_root

    repo = tmp_path / 'main repo'
    repo.mkdir()
    subprocess.run(['git', 'init', '-q', str(repo)], check=True)
    subprocess.run(['git', '-C', str(repo), '-c', 'user.name=Test', '-c', 'user.email=test@example.com', 'commit', '--allow-empty', '-qm', 'initial'], check=True)
    linked = tmp_path / 'linked repo'
    subprocess.run(['git', '-C', str(repo), 'worktree', 'add', '-qb', 'feature', str(linked)], check=True)
    alias = tmp_path / 'alias'
    alias.symlink_to(linked, target_is_directory=True)
    assert resolve_repo_root(alias.as_uri()) == str(repo)


def test_codex_rename_updates_placed_session_without_transcript_change(wt):
    codex = wt.cfg.codex_dir
    rollout = write_jsonl(codex / 'sessions/rollout-rename.jsonl', {
        'type': 'session_meta', 'payload': {'id': 'rename', 'cwd': '/tmp'},
    })
    original_mtime = rollout.stat().st_mtime_ns
    database = codex / 'state_5.sqlite'
    with sqlite3.connect(database) as db:
        db.execute('CREATE TABLE threads (id TEXT, title TEXT, name TEXT)')
        db.execute('CREATE TABLE thread_spawn_edges (parent_thread_id TEXT, child_thread_id TEXT, status TEXT)')
        db.execute('INSERT INTO threads VALUES (?, ?, ?)', ('rename', 'Original generated title', None))
    node = wt.place('codex:rename', core.SUN)
    assert wt.view()['nodes'][node]['session']['title'] == 'Original generated title'
    old_stamp = wt.index.stamp()
    with sqlite3.connect(database) as db:
        db.execute('UPDATE threads SET name = ? WHERE id = ?', ('Webtree', 'rename'))
    assert wt.index.stamp() != old_stamp
    assert rollout.stat().st_mtime_ns == original_mtime
    assert wt.view()['nodes'][node]['session']['title'] == 'Webtree'
    assert wt.view()['nodes'][node]['session']['resume_command'] == 'codex resume rename'
    assert core.Core(wt.cfg).view()['nodes'][node]['session']['title'] == 'Webtree'


def test_codex_session_index_rename_overrides_generated_title(wt):
    codex = wt.cfg.codex_dir
    write_jsonl(codex / 'sessions/rollout-rename.jsonl', {
        'type': 'session_meta', 'payload': {'id': 'rename', 'cwd': '/tmp'},
    })
    with sqlite3.connect(codex / 'state_5.sqlite') as db:
        db.execute('CREATE TABLE threads (id TEXT, title TEXT)')
        db.execute('CREATE TABLE thread_spawn_edges (parent_thread_id TEXT, child_thread_id TEXT, status TEXT)')
        db.execute('INSERT INTO threads VALUES (?, ?)', ('rename', 'Original generated title'))
    assert wt.session('codex:rename').title == 'Original generated title'
    write_jsonl(codex / 'session_index.jsonl',
                {'id': 'rename', 'thread_name': 'Old name'},
                {'id': 'rename', 'thread_name': 'New name'})
    assert wt.session('codex:rename').title == 'New name'
