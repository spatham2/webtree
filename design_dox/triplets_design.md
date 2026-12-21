# Multi-CLI Conversation Tracking for `webtree` — Technical Design Doc

## 1. Objective & Scope
Extend `webtree` from a Claude Code-only session tracker (`~/.claude`) into a unified, **repo-centric conversation index** that monitors sessions across **Claude Code**, **Codex CLI**, and **Antigravity CLI (`agy`)**.

Rather than isolating chats into separate per-CLI silos, `webtree` should normalize all sessions into a single per-repository view—tagging each conversation with its originating CLI, git branch, status, and resume command—while actively filtering or nesting subagent noise.

---

## 2. How Each CLI Manages Conversations

None of the three CLIs treat their local disk storage as a stable public API; schemas and directory layouts evolve across minor releases. Any `webtree` integration must treat on-disk files as lenient, forward-compatible inputs.

### Storage & Metadata Comparison

| Dimension | Claude Code | Codex CLI | Antigravity CLI (`agy`) |
| :--- | :--- | :--- | :--- |
| **Base Directory** | `~/.claude/` (`CLAUDE_CONFIG_DIR`) | `~/.codex/` (`CODEX_HOME`) | `~/.gemini/antigravity-cli/` (`ANTIGRAVITY_HOME`) |
| **Session Layout** | Grouped by encoded project path: `projects/<path-with-dashes>/<session-id>.jsonl` | Sharded by date: `sessions/YYYY/MM/DD/rollout-*.jsonl` (+ `archived_sessions/`) | Flat by UUID: `brain/<uuid>/.system_generated/logs/transcript_full.jsonl` |
| **Index / State Layer** | None (JSONL file is the source of truth; prompt history in `history.jsonl`) | Versioned SQLite DBs (`state_*.sqlite`, `thread_history_*.sqlite`, `logs_2.sqlite`) + `session_index.jsonl` | Per-conversation SQLite/protobuf files (`conversations/`), `conversation_summaries.db`, `cache/last_conversations.json` |
| **Repo Attribution** | **Direct:** encoded in parent directory name + `cwd`/`gitBranch` inside JSONL | **Direct:** `cwd`, `git_branch`, and `git_origin_url` recorded in rollout metadata and SQLite | **Indirect:** `transcript_full.jsonl` omits `cwd`; must join against `conversation_summaries.db`, `cache/last_conversations.json`, or workspace `file:///` URIs |
| **Extra Artifacts** | `tool-results/` (spilled outputs), `file-history/` (rewind snapshots), `memory/` | Compaction snapshots inline in JSONL | Structured Markdown artifacts (`task.md`, `implementation_plan.md`, `walkthrough.md`) + `scratch/` per UUID |
| **Retention / Cleanup** | 30-day default auto-cleanup (`cleanupPeriodDays` in `settings.json`) | No auto-deletion by default; manual `archive` / `delete` subcommands | Persists indefinitely until manually cleared |

### CLI-Specific Quirks to Handle
* **Claude Code:** Rewinds (`/clear`) and forks (`/branch`, `--fork-session`) create non-linear branches inside the same `.jsonl` file. Parsers must walk `uuid` → `parentUuid` pointers from the active leaf to avoid indexing abandoned dead branches. Also note that `CLAUDE_CODE_PROJECT_DIR_NAME` can override the derived folder name when `CLAUDE_CONFIG_DIR` is set.
* **Codex CLI:** SQLite projection databases can lag or desync from the raw JSONL files after client updates. Treat `sessions/**/*.jsonl` as the ground truth for transcript content, and use the SQLite state DB primarily for fast indexing and parent-child graph lookups.
* **Antigravity CLI:** Multiple sibling roots may exist on the same machine (`~/.gemini/antigravity/`, `~/.gemini/antigravity-cli/`, `~/.gemini/antigravity-ide/`), and Antigravity Desktop also writes `transcript_full.jsonl` in the same format. Avoid decoding legacy opaque `.pb` files—read `transcript_full.jsonl` (untruncated) over `transcript.jsonl` (truncated), and optionally surface `task.md` / `implementation_plan.md` as rich previews in `webtree`.

---

## 3. Keeping Track of Subagent Noise

Subagents are the single biggest source of clutter—and potential performance regressions—when scanning local CLI directories. Each CLI handles subagent persistence differently:

### Claude Code (Cleanest — Isolated Subdirectory)
* **How it's stored:** Subagent transcripts are written into a dedicated `<session-id>/subagents/` directory adjacent to the parent `<session-id>.jsonl` file.
* **How to handle in `webtree`:**
  * Only scan top-level `*.jsonl` files inside `projects/<encoded-path>/` for root conversations.
  * Inspect `<session-id>/subagents/` on demand to display a collapsible subagent count/tree under the parent session rather than listing them as standalone chats.

### Codex CLI (Highest Risk — Flat Rollouts & Massive Disk Bloat)
* **How it's stored:** Codex persists every spawned subagent or fork as a **standard top-level rollout `.jsonl` file** under `~/.codex/sessions/YYYY/MM/DD/`. Under default full-history fork modes (`fork_turns: "all"`), a single long-running parent thread can spawn hundreds or thousands of child rollout files, each duplicating the parent's full history and growing to hundreds of MBs.
* **How to handle in `webtree`:**
  * **Never** parse full Codex JSONL files during directory scans—only read the leading metadata header (first few lines) and file `mtime`/size.
  * Query Codex's state SQLite database for **spawn edges** (`parent_id` → `child_id`, `open` vs. `closed` status) to identify child rollouts.
  * Group child rollouts beneath their root thread in the UI (hidden by default behind a "Show subagents (N)" toggle) and skip indexing closed subagent bodies unless explicitly opened.

### Antigravity CLI (Moderate Risk — Flat Sibling UUIDs)
* **How it's stored:** Spawned subagents create brand-new sibling directories under `brain/<child-uuid>/` alongside top-level conversations.
* **How to handle in `webtree`:**
  * Cross-reference `conversation_summaries.db` and `cache/last_conversations.json` to distinguish user-initiated root conversations from internal subagent trajectories.
  * Fallback heuristic: flag trajectories that lack an initial user prompt or carry a parent trajectory reference in their header metadata as subagents, nesting them under the parent session when a parent ID is present.

---

## 4. Recommended Implementation Architecture for `webtree`

Use a **Hybrid Adapter + Lightweight Registry** architecture: passive per-CLI adapters give zero-friction discovery of all existing sessions, while an optional thin shell wrapper/hook guarantees 100% accurate repo attribution for edge cases like Antigravity.

### A. Unified Data Model
Replace the Claude-specific session object with a normalized `UnifiedSession` schema stored in a local cache (e.g., `~/.webtree/index.sqlite`):

```ts
export type CliProvider = "claude" | "codex" | "antigravity";

export interface UnifiedSession {
  id: string;                 // Native session/thread/UUID
  provider: CliProvider;
  repoRoot: string;           // Canonicalized `git rev-parse --show-toplevel` (or fallback cwd)
  gitBranch?: string;
  title: string;              // First user prompt or CLI-generated summary
  status: "active" | "idle" | "archived";
  isSubagent: boolean;
  parentSessionId?: string;   // Populated for nested subagents / forks
  subagentCount: number;
  createdAt: number;
  updatedAt: number;
  transcriptPath: string;     // Absolute path to primary JSONL
  artifactPaths?: string[];   // e.g., Antigravity task.md / implementation_plan.md
  resumeCommand: string;      // e.g., `claude --resume <id>`, `codex resume <id>`, `agy --conversation <id>`
}
```

### B. Provider Adapter Interface
Refactor the existing `~/.claude` scanner into a pluggable provider pattern so upstream schema changes stay isolated to one file per CLI:

```ts
export interface SessionProvider {
  name: CliProvider;
  getWatchPaths(): string[];                  // Respects CLAUDE_CONFIG_DIR, CODEX_HOME, ANTIGRAVITY_HOME
  scanIncremental(sinceMs: number): Promise<UnifiedSession[]>;
  parseSessionHeader(filePath: string): Promise<UnifiedSession null |>;
  loadTranscript(session: UnifiedSession): Promise<NormalizedMessage[]>;
}
```

**Implementation guidelines for each adapter:**
1. **`ClaudeProvider`:** Reuse existing `~/.claude/projects/` logic; add `CLAUDE_CONFIG_DIR` support, `uuid` → `parentUuid` active-branch resolution, and `<session-id>/subagents/` counting.
2. **`CodexProvider`:** Watch `~/.codex/sessions/` (with debouncing) + read-only queries against Codex's SQLite state DB to resolve parent-child spawn edges. Stream only the first 4–8 KB of each `.jsonl` file during indexing so multi-hundred-MB subagent rollouts never stall `webtree`.
3. **`AntigravityProvider`:** Watch `~/.gemini/antigravity-cli/brain/` (configurable to also include desktop `~/.gemini/antigravity/brain/` while ignoring `*-backup` folders). Resolve `repoRoot` by joining UUIDs against `conversation_summaries.db` and `cache/last_conversations.json`, and attach `task.md` / `implementation_plan.md` to `artifactPaths`.

### C. Canonical Repo Attribution (Solving Cross-CLI Grouping)
Because each CLI encodes working directories differently (dashes in Claude, raw `cwd` in Codex, `file:///` URIs in Antigravity), pass every discovered path through a single `resolveRepoRoot(rawPath)` utility:
1. Normalize symlinks (`fs.realpathSync`) and strip `file://` prefixes.
2. Walk up to the nearest `.git` directory (handling git worktrees by resolving the common repo root or tagging the worktree branch explicitly).
3. Group all sessions sharing the same canonical `repoRoot` into one repository card in the `webtree` UI, sorted by `updatedAt`, with provider badges (`Claude`, `Codex`, `AGY`) and a one-click copy/launch for `resumeCommand`.

### D. Optional Layer 2: Thin Launch Wrapper / Hook (`wt`)
To protect against Antigravity's missing `cwd` or future CLI format migrations, add an optional lightweight shell wrapper (or shell `preexec` hook) that logs session starts to `~/.webtree/registry.jsonl`:

```bash
# Example shell alias / wrapper
wt() {
  local repo_root=$(git rev-parse --show-toplevel 2>/dev/null || pwd)
  local branch=$(git rev-parse --abbrev-ref HEAD 2>/dev/null || echo "")
  printf '{"ts":%s,"cli":"%s","repoRoot":"%s","branch":"%s","cwd":"%s"}\n' \
    "$(date +%s000)" "$1" "$repo_root" "$branch" "$PWD" >> ~/.webtree/registry.jsonl
  command "$@"
}
```
When `AntigravityProvider` sees a newly created `brain/<uuid>/` folder whose `createdAt` falls within a few seconds of a `registry.jsonl` entry for `agy`, it can immediately bind that UUID to the exact `repoRoot` and `branch`—even if Antigravity's internal SQLite schema changes.

---

## 5. Phased Rollout Plan

1. **Phase 1 — Refactor Core & Extract `ClaudeProvider`:** Introduce `UnifiedSession`, `SessionProvider`, `resolveRepoRoot()`, and the `~/.webtree/index.sqlite` cache without changing existing Claude Code UX. Add subagent nesting via `<session-id>/subagents/`.
2. **Phase 2 — Add `CodexProvider`:** Implement header-only JSONL streaming + read-only SQLite spawn-edge lookup to filter subagent rollouts cleanly without memory spikes.
3. **Phase 3 — Add `AntigravityProvider` + Registry Fallback:** Scan `brain/<uuid>/.system_generated/logs/transcript_full.jsonl`, join workspace metadata from `conversation_summaries.db`, surface `.md` artifacts, and wire in the optional `wt` launch registry for resilient repo mapping.
4. **Phase 4 — UI Polish & Guardrails:** Add provider filter pills (`All | Claude | Codex | AGY`), a global "Hide Subagents" toggle (default ON), and a health/diagnostics panel that warns if an upstream CLI update breaks a parser instead of crashing the watcher.