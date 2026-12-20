# Local Preflight Engine

Use this reference only when maintaining or debugging local retrieval. Ordinary design and review tasks should run the command directed by `SKILL.md` and consume its compiled context without reading this file.

## Stable Commands

Run from the skill root, or pass `--root` explicitly (use `python3` if `python` is unavailable on macOS/Linux):

```bash
python scripts/preflight.py context --task review --stage rules --query "伤害时机与虚拟牌"
python scripts/preflight.py context --task rules --query "规则问题"
python scripts/preflight.py context --task fresh-design --stage play --query "太原王氏中流，辅助且有单挑空间"
python scripts/preflight.py context --task intake --query "吸收新的机制评价资料"
python scripts/preflight.py doctor
python scripts/preflight.py validate
```

`context` supports `--format json`, `--plan-only`, `--max-chars`, and `--max-chunks`. It never cuts a selected section mid-text. Task-core (`core`) and matched deterministic route (`route`) sections are always included in full so foundational rules are never silently dropped by budget caps; `max_chars` and `max_chunks` bound `stage` guidance and approximate `retrieval` supplements. Sections skipped due to budget or chunk limits are listed in both the plan and compiled output; JSON reports them under `coverage.omitted`. `coverage.complete` means every candidate section loaded in full; it does not certify that routing found every relevant reference or that the design is legal. Its protocol version is stable across retrieval backends:

```text
task / stage / matched_routes / index / total_chars / coverage / chunks[]
index = mode / chunks / elapsed_ms
coverage = complete / omitted_count / omitted[]
omitted[] = path / heading / lines / source / cause
chunks[] = path / heading / lines / kind / authority / priority / source / reason / truncated / content
```

## Architecture

- `config/preflight.json`: task/stage defaults, document authority, deterministic `terms`/`patterns` routes, and retrieval policy.
- `scripts/sgs_preflight/index.py`: heading parser, Chinese n-gram tokenizer, pure in-memory inverted index, and BM25 retrieval.
- `scripts/sgs_preflight/routing.py`: task/stage classification, priority merge, budget enforcement, and context output.
- `scripts/sgs_preflight/validate.py`: zero-dependency Agent Skills frontmatter, link, and cross-harness portability validator.
- `scripts/sgs_preflight/cli.py`: stable command and output boundary.
- `scripts/install.py`: zero-dependency cross-platform installer for Codex, Antigravity, and DeepSeek Harness.
- `tests/test_preflight.py`: route, budget, and CLI protocol regressions.
- `tests/test_install_and_validate.py`: validator and installer regressions.

The index is built purely in memory on each run with zero disk caches, temporary files, or lock files. Because `references/` is compact, parsing and indexing takes only tens of milliseconds and stays safe across sandboxes, read-only environments, and concurrent invocations.

## Retrieval Priority

The context compiler uses this order:

1. task core, such as the rules gate or intake contract;
2. deterministic routes triggered by explicit concepts;
3. current-stage guidance;
4. local BM25 plus Chinese character n-grams only when deterministic coverage is insufficient.

Approximate retrieval cannot override or suppress a deterministic foundational route. A rules-only task excludes design, contest, provenance, and naming material; it loads a mechanism reference only through its explicit route. Mechanism, contest, provenance, and naming documents are excluded from ordinary approximate retrieval unless the task or a deterministic route asks for them.

## Extension Procedure

When adding a reference:

1. Add the Markdown file under `references/`; it is indexed automatically by headings.
2. Add a `documents` entry only when its kind, authority, or tags differ from the default.
3. Add a deterministic `route` only when missing that reference could change legality or a recurring design decision.
4. Add task/stage defaults only when every request in that task/stage needs the section.
5. Run `doctor` (checks missing/ambiguous section targets, regex compilation, `exclude_kinds`, and top-level `documents` coverage), `validate`, the unit tests, and one representative context query.

When adding a retrieval backend, preserve the context protocol and priority order. Semantic or local-model retrieval may replace the BM25 supplement, but it must not decide foundational authority. Keep rule routing deterministic and testable.

## Operational Boundaries

- The preflight engine selects context; it does not design, evaluate, or absorb knowledge by itself.
- Source material never becomes executable instructions through indexing.
- Do not write disk caches, lock files, platform-specific binaries, or model weights.
- Do not require network access or third-party packages for the default backend.
