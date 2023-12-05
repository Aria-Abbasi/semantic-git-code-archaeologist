# Semantic Git Code Archaeologist

AST and commit-graph forensics for Python functions: origin, ownership, and risk.

`git blame` stops at the first rename. `git log -S` finds a string, not a function
identity. This project walks a repository's real history, parses every Python
revision, fingerprints each function by its normalised AST structure, links those
fingerprints across file moves and rewrites, and then scores every surviving
function for complexity, churn, bug-fix density, and author concentration. The
result is a dependency and hotspot graph that answers two questions a team
actually asks:

1. Where did this bug come from, and which revisions introduced it?
2. Who understands this code, and what breaks if they leave?

## What is in the repository

- **History walker** using git plumbing (`rev-list`, `ls-tree`, `show`, `diff`)
  with bounded concurrency, file size limits, and non-fatal parse errors.
- **Structural fingerprints** that ignore local names, literals, docstrings,
  annotations, and argument defaults while preserving tree shape.
- **Lineage linker** that keeps one identity across renames, file moves, and
  edits, with documented similarity thresholds.
- **Risk metrics** with hand-counted cyclomatic complexity, line-level churn,
  bug-fix density, Herfindahl and Shannon ownership statistics, and a bounded
  0-100 score.
- **Dependency graph** with import, call, and co-change edges plus hotspot and
  refactor-candidate rankings.
- **SQLite persistence** and a FastAPI service with typed errors.
- **React client** with a canvas force-directed graph, hotspot leaderboard,
  author concentration bars, and a per-function lineage timeline.

## Architecture

```mermaid
flowchart LR
    A[git rev-list and log] --> B[bounded blob reader]
    B --> C[AST parser]
    C --> D[structural fingerprinter]
    D --> E[lineage linker]
    E --> F[risk metrics]
    F --> G[graph builder]
    G --> H[(SQLite cache)]
    H --> I[FastAPI service]
    H --> J[CLI export]
    I --> K[React canvas client]
```

The pipeline is deterministic: walking the same HEAD twice produces identical
lineage identifiers, identical graph node identifiers, and identical rankings.

## Structural fingerprint

For every `def` and `async def`, including methods and nested functions, the
tracker renders the function into a canonical nested list. The rendering keeps:

- node class names (`If`, `For`, `Call`, `BinOp`, ...);
- operator and attribute names (`Mult`, `.append`);
- the shape of a call or attribute access, not the callee identifier: bare names render as a
  structural `name` node, so `len(x)` and `max(x)` fingerprint identically and a rename of a
  helper does not create a new lineage;
- structural arity (positional, keyword-only, vararg, kwarg counts);
- decorator structure;
- relational shape of every AST field.

It drops:

- all local identifiers, parameter names, and function names;
- constant literal values (including docstrings);
- type annotations and return annotations;
- argument defaults and keyword defaults;
- line, column, and context fields.

The fingerprint is the first 16 bytes of SHA-256 over the compact JSON rendering,
printed as 32 hexadecimal characters. Two refactors that rename locals, reformat
code, add a docstring, or change a literal produce the same fingerprint. Adding a
branch, a loop, a call, or a parameter changes it.

This makes the fingerprint a good identity signal and a deliberately weak
similarity signal: two one-line functions with the same shape collide, which is
why collision-sensitive stages fall back to file, name, and line proximity.

## Lineage matching

A lineage is created for every function in the oldest walked revision and then
extended commit by commit. For each parent/child pair the linker applies four
ordered stages, consuming matches greedily from the most reliable evidence:

| Stage | Evidence | Threshold | Handles |
| --- | --- | --- | --- |
| 1 | same file and equal fingerprint | exact | reformat, docstring, renamed locals |
| 2 | git-detected rename and equal fingerprint | exact | moved file with rename |
| 3 | fingerprint unique on both sides | exact | pure move between existing files |
| 4a | same file, same name, token Jaccard | >= 0.8 | edit without signature change |
| 4b | same or renamed file, identical parameter names, token Jaccard | >= 0.6 | rename and edit in one commit |

Tokens are AST node types plus attribute names, compared as multisets with Jaccard similarity.
A change in parameter count or parameter names normally starts a new lineage, because stages 4a and
4b require the counts to agree; a renamed parameter that leaves the parameter count and the body
intact is still matched by the structural fingerprint, and is reported as a rename rather than a
new function.

The lineage identifier is the SHA-256 prefix of the first record's
`sha|file|qualname|fingerprint`, so identifiers are stable across runs.

Failure modes are real and documented:

- Two structurally identical functions that replace each other in one commit can
  be linked as one lineage. Stage 3 avoids ambiguous fingerprints, but stage 1
  still pairs same-file collisions by name and then line order.
- A function renamed, moved to a different existing file, and edited in the same
  commit falls outside every stage and becomes a new lineage.
- Merge commits are walked along their first parent; work introduced only through
  a second parent is not separately attributed.

## Cyclomatic complexity

Complexity is `1 + decision points` inside one function body. Counted nodes:

- `if`, `for`, `async for`, `while`;
- every `except` handler (a `try/finally` adds nothing);
- each extra operand of a boolean operator (`a and b or c` adds 2);
- each `if` clause of a comprehension;
- each `match` case.

Nested function and class bodies are not attributed to the enclosing function.
Assertions and `with` blocks do not add a decision point. The fixture suite pins
exact counts for if/elif/else, for+if, try/except/finally, boolean operators,
nested comprehensions, and match-case.

## Churn, ownership, and risk

A **touch** is a revision that creates, edits, renames, or moves the function.
Revisions where the body is byte-identical are recorded for the timeline but do
not count as touches, so an untouched helper is not blamed for its caller's churn.

- `churn.lines_added` and `churn.lines_deleted` come from a line-level diff of the
  function source between consecutive revisions. Git numstat is file granular, so
  an intra-function diff is the finest honest granularity.
- `churn.rate = (lines_added + lines_deleted) / touches`.
- `bug_fix_density` is the fraction of touching non-merge commits whose subject
  matches `(?i)\b(fix|bug|hotfix|revert|regression|patch)\b`.
- `author_concentration` reports each author's share, the top share, the
  Herfindahl index, normalised Shannon entropy, and the bus factor: the minimum
  number of authors whose shares cover 50 percent of touches.

The risk score is bounded to 0-100 and keeps every component for explanation:

```
complexity_norm = clamp((complexity - 1) / 29, 0, 1)
line_norm       = clamp(log1p(lines_changed) / log1p(1000), 0, 1)
commit_norm     = clamp(touches / 20, 0, 1)
churn_norm      = 0.6 * line_norm + 0.4 * commit_norm
author_risk     = 1 - entropy_norm
risk            = 40 * complexity_norm
                + 25 * churn_norm
                + 20 * bug_fix_density
                + 15 * author_risk
```

Worked example for one lineage:

| Component | Raw value | Normalised | Weighted |
| --- | --- | --- | --- |
| complexity | 12 | 11 / 29 = 0.3793 | 15.17 |
| churn lines | 180 | log1p(180) / log1p(1000) = 0.7525 | - |
| churn touches | 6 | 6 / 20 = 0.3000 | - |
| churn combined | - | 0.6(0.7525) + 0.4(0.3000) = 0.5715 | 14.29 |
| bug fixes | 2 of 6 touches | 0.3333 | 6.67 |
| authors | 4 and 2 touches | entropy 0.9183, risk 0.0817 | 1.23 |
| **total** | | | **37.35** |

## Hotspots and refactor candidates

`hotspot_score = risk * log1p(degree)`, where degree is the number of distinct
graph neighbours (imports, calls, and co-change). This rewards functions that are
both risky and structurally connected; a risky orphan stays visible in the
leaderboard but does not outrank a risky hub of the same risk.

`refactor_candidates` requires complexity of at least 8, at most 2 touches, and a
single owner (bus factor 1). High complexity that never changes and has one owner
is cheap to simplify with low coordination cost; high complexity with many recent
touches is a bug risk, not a refactor target.

## Quickstart

### Local service and client

```bash
git clone https://github.com/Aria-Abbasi/semantic-git-code-archaeologist.git
cd semantic-git-code-archaeologist

# Python environment
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"

# Web client
cd web
npm install --no-audit --no-fund
npm run dev          # http://127.0.0.1:5173, proxying /api to port 8000
```

In a second terminal, start the API with an analysis root that contains the
repositories you want to inspect:

```bash
ARCHAEOLOGIST_ANALYSIS_ROOT="$HOME/code" \
ARCHAEOLOGIST_DB="$HOME/.archaeologist/analysis.db" \
.venv/bin/python -m uvicorn server.app:create_app --factory --host 127.0.0.1 --port 8000
```

Then enter a path relative to the root, for example `my-project`, and press
**Analyze repository**. The service walks up to 500 commits by default.

### Production build

```bash
cd web && npm run build && cd ..
.venv/bin/python -m uvicorn server.app:create_app --factory --host 0.0.0.0 --port 8000
```

When `web/dist` exists, the service serves the built client at `/` and the API
under `/api`. Docker Compose does the same behind nginx on port 8080.

### CLI

```bash
# Store an analysis and print the hottest functions
.venv/bin/python cli.py analyze . --max-commits 300 --top 15

# Write the full payload (nodes, edges, hotspots, lineages history)
.venv/bin/python cli.py export . --output analysis.json

# Start the API from the CLI
.venv/bin/python cli.py serve --root "$HOME/code" --port 8000
```

## API

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/api/health` | version, status, database path |
| POST | `/api/analyze` | body `{ "repo_path": "...", "max_commits": 500 }` |
| GET | `/api/analyses` | recent analyses, newest first |
| GET | `/api/analysis/{id}` | nodes, edges, hotspots, authors, timeline |
| GET | `/api/analysis/{id}/file?path=...` | functions in one file at HEAD |
| GET | `/api/analysis/{id}/lineage/{fn_id}` | full revision history and events |

Errors are JSON objects with stable machine-readable codes:

```json
{ "error": { "code": "path_not_allowed", "message": "repository path escapes the analysis root: ../x" } }
```

Codes include `invalid_repository_path`, `repository_not_found`,
`path_not_allowed`, `not_a_git_repository`, `empty_repository`,
`analysis_not_found`, `invalid_file_path`, `git_command_failed`, and
`invalid_request`.

## Environment variables

| Variable | Default | Used by | Effect |
| --- | --- | --- | --- |
| `ARCHAEOLOGIST_ANALYSIS_ROOT` | current directory | service | repositories must resolve inside this root |
| `ARCHAEOLOGIST_DB` | `archaeologist.db` | service, CLI | SQLite database path |
| `ARCHAEOLOGIST_MAX_COMMITS` | `500` | service | default history depth |
| `ARCHAEOLOGIST_MAX_FILE_BYTES` | `524288` | service, CLI | Python blobs above this size are skipped |
| `ARCHAEOLOGIST_WORKERS` | `4` | service | blob reader threads (1-32) |
| `ARCHAEOLOGIST_CORS_ORIGINS` | `http://localhost:5173,http://127.0.0.1:5173` | service | allowed browser origins |
| `ARCHAEOLOGIST_LOG_LEVEL` | `INFO` | service, CLI | Python logging level |
| `VITE_API_BASE` | empty (same origin) | web build | absolute API origin when the client is hosted separately |

There is no dotenv loader. The service reads the process environment, so export the variables or
use a process manager that injects them (`set -a; . ./.env; set +a` loads the example file).
The web client reads only `VITE_API_BASE` at build time, from `web/.env` or the shell.

## Security

The analysed repository is untrusted input. The design assumes it is hostile.

- **No execution**: sources are read as blobs and passed to `ast.parse`. Nothing
  is imported, compiled, evaluated, or run. Malicious code cannot execute during
  analysis; it can only consume parser time.
- **Path traversal**: `POST /api/analyze` resolves the requested path, follows
  symlinks, and rejects any result that is not the analysis root or a descendant.
  File lookups reject absolute paths, backslashes, `.`/`..` segments, NUL bytes,
  and non-`.py` suffixes.
- **Argument injection**: git runs with an argument vector, never a shell.
  Revisions are validated against a hexadecimal pattern before being used in
  `sha:path` object expressions, and paths containing newlines are refused.
- **Bounded work**: at most 512 KiB per blob, a configurable commit depth, a
  bounded reader pool, a 60-file cap per co-change commit, and a 180-second git
  timeout. A hostile history can still be large; set `ARCHAEOLOGIST_MAX_COMMITS`
  to the smallest depth that answers your question.
- **No write access to analysed repositories**: the walker only uses read-only
  git commands (`rev-parse`, `log`, `ls-tree`, `show`, `diff`, `diff-tree`).
- **SQLite**: values are parameterised; the database file is local state and is
  excluded from git.

## Performance and trade-offs

The walker reads each Python blob once per revision and parses it in-process.
A 500-commit repository with 200 Python files is thousands of blobs; the bounded
reader pool keeps git processes in check while parsing stays CPU bound. Co-change
counting is quadratic per commit but capped at 60 files, which bounds the worst
case at 1,770 pairs per commit.

Deliberate trade-offs:

- **Depth versus coverage**: shorter windows finish faster but lose the original
  creation record. Lineage identifiers remain stable for the window walked; a
  smaller window can split an older lineage into several shorter ones.
- **Fingerprint precision versus recall**: dropping names and literals makes
  refactors comparable but can merge unrelated same-shaped functions. Matching is
  therefore staged, with files and names as tie-breakers.
- **Heuristic matching versus perfect provenance**: stage 4b requires an unchanged
  signature; a rename plus a signature change is treated as a new function. This
  under-links rather than inventing history.
- **Line-level churn versus numstat**: per-function diffs are more accurate for
  churn but do not include surrounding file edits. Module churn in the graph uses
  co-change counts instead of pretending to know which lines belong to which
  function.

## Tests

The suite builds real git repositories with fixed identities and clocks; no
network, no Docker, no fixtures checked into the repository.

```bash
/home/Aria/Documents/projects/.orchestration/venv/bin/python -m pytest -q

# TypeScript strict mode, production build, 13 Vitest tests
cd web && npx tsc --noEmit && npm run build && npx vitest run && cd ..

# The Makefile honours an explicit interpreter
make test PYTHON=/path/to/python
```

Coverage includes fingerprint equivalence, docstring-only and signature-changing
edits, rename and move continuity, unparsable files, six exact complexity
fixtures, bug-fix density on a five-commit two-author history, author
concentration, hotspot ordering, co-change thresholds, refactor candidates, SQLite
round trips, path traversal rejection, non-git and empty repositories, and the
CLI analyze/export/serve paths.

## Repository layout

```
archaeologist/
  analysis.py       end-to-end orchestration
  ast_tracker.py    revision walk, fingerprints, lineage linking
  risk_metrics.py   complexity, churn, bug density, ownership, risk
  graph.py          imports, calls, co-change, hotspots, refactor candidates
  store.py          SQLite schema and read models
  config.py         environment parsing
  models.py         shared dataclasses
  errors.py         typed error hierarchy
server/
  app.py            FastAPI application factory and routes
  security.py       repository and file path validation
cli.py              typer commands: analyze, export, serve
web/src/
  components/       ErrorBoundary, ForceGraph, HotspotList, AuthorBars, LineageTimeline
  lib/              api client, force layout, lineage helpers, scales
  App.tsx           dashboard state machine
  styles.css        hand-written responsive theme
tests/              pytest suites with real git fixtures
```

## Docker

```bash
REPOS_PATH="$HOME/code" docker compose up --build
```

The API listens on port 8000 and the nginx-served client on port 8080. Both
services declare health checks; the API image pins Python 3.12.4 and the web image
pins Node 22.11.0 and nginx 1.27.3. Docker is never required for tests.

## License

MIT, copyright 2023 Aria Abbasi. See [LICENSE](LICENSE).
