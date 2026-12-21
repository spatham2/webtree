# Web Tree

Constellation GUI and terminal UI for tracking Claude Code, Codex CLI, and Antigravity CLI conversations. Specs: `DESIGN.md` and `design_dox/triplets_design.md`.

## Install

From the Web Tree source directory:

```
./install.sh            # Python 3.11+: private venv in ~/.local/share/webtree, `webtree` in ~/.local/bin
./install.sh --docker   # no local Python needed: builds the `webtree` image and a `webtree` wrapper
```

No venv activation needed afterwards. The Docker wrapper mounts `$HOME` at the same path (so `~/.claude` and session
directories resolve), runs as your user, and forwards `WEBTREE_*` / `ANTHROPIC_*` variables. Set `WEBTREE_PORT` to
change the web port.

## Run

```
webtree                 # terminal UI
webtree web             # web GUI at http://127.0.0.1:8765
```

Tests (native install): `~/.local/share/webtree/venv/bin/python -m pytest -q` (fake claude, no real sessions touched).

## Settings (environment variables)

| Variable | Default |
|---|---|
| `WEBTREE_CLAUDE_DIR` | `~/.claude` |
| `WEBTREE_HOME` (tree.json, pulls, reviews, summaries) | `~/.claude/webtree` |
| `WEBTREE_CLAUDE_BIN` | `claude` |
| `WEBTREE_CONTEXT_WINDOW` | `1000000` |
| `WEBTREE_CLUSTER_MIN` | `10` |
| `WEBTREE_CLUSTER_SIMILARITY` | `0.3` |
| `WEBTREE_SUMMARY_MODEL` | `haiku` |
| `WEBTREE_REVIEWER_MODEL` | `opus` |
| `WEBTREE_AUTO_KNOWLEDGE` (generate knowledge files when a planet joins the tree; `0` to turn off) | `1` |
| `WEBTREE_CLAUDE_CWD` (directory model calls run from; its `.claude/settings.json` supplies login/gateway) | the session's own cwd |

Instantiate, pull (compacted levels), reviewers, and model cluster naming call the real `claude` CLI and cost tokens.

## Triplet conversation tracking

Web Tree discovers Claude Code, Codex CLI and Antigravity CLI (`agy`) sessions automatically. In the web GUI, open **Repositories** for conversations grouped by canonical Git repository, including sessions in linked worktrees. Each entry shows its provider, branch, recent activity, and resume command. Filter by CLI and expand subagents as needed. Diagnostics reports parser warnings and unattributed conversations. In the terminal UI, use `V` for repositories, `P` for provider filtering, `H` to toggle subagents, and `F` for diagnostics.

| Variable | Default |
|---|---|
| `CLAUDE_CONFIG_DIR` | `~/.claude` (overridden by `WEBTREE_CLAUDE_DIR`) |
| `CODEX_HOME` | `~/.codex` |
| `ANTIGRAVITY_HOME` | `~/.gemini/antigravity-cli` |
| `WEBTREE_AGY_DESKTOP` | `0` (set to `1` to include Desktop and IDE roots) |

The conversation index is stored in `~/.webtree/index.sqlite` (or under `WEBTREE_HOME` if set). The existing tree and generated files continue to use the original data directory. The index reads the CLI state and transcripts without modifying them. Activity is inferred from recent transcript modification times and Codex archive/spawn metadata.

For sessions whose workspace metadata is missing, the optional native-install `wt` wrapper records the launch directory and branch in the index directory's `registry.jsonl`:

```
wt agy
wt codex
wt claude
```

All three providers support browsing, transcript previews, placement, full-context pulls, and copying resume commands. Automated forks, generated knowledge, summaries, and reviews use the existing Claude integration. Antigravity artifacts are visible in repository conversation details when present.
