from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys
import time

from .index import load_config, load_index, normalize_text
from .routing import VALID_STAGES, VALID_TASKS, build_context, bundle_json
from .validate import validate_skill, validation_as_markdown


def default_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _read_query(arguments: argparse.Namespace) -> str:
    if getattr(arguments, "query_file", None):
        return Path(arguments.query_file).read_text(encoding="utf-8").strip()
    if getattr(arguments, "query", None):
        return str(arguments.query).strip()
    if not sys.stdin.isatty():
        return sys.stdin.read().strip()
    return ""


def _context(arguments: argparse.Namespace) -> int:
    root = Path(arguments.root).resolve()
    config = load_config(root)
    query = _read_query(arguments)
    if not query:
        raise SystemExit("context requires --query, --query-file, or stdin")

    index = load_index(root, config)
    defaults = config.get("defaults", {})
    bundle = build_context(
        config=config,
        index=index,
        query=query,
        requested_task=arguments.task,
        requested_stage=arguments.stage,
        max_chars=arguments.max_chars or int(defaults.get("max_chars", 12000)),
        max_chunks=arguments.max_chunks or int(defaults.get("max_chunks", 12)),
        search_chunks=arguments.search_chunks or int(defaults.get("search_chunks", 6)),
    )

    if arguments.format == "json":
        sys.stdout.write(bundle_json(bundle, include_content=not arguments.plan_only))
    else:
        sys.stdout.write(bundle.as_markdown(plan_only=arguments.plan_only))
    return 0


def _target_specs(config: dict) -> list[tuple[str, list[str], str]]:
    specs: list[tuple[str, list[str], str]] = []
    for task, task_config in config.get("tasks", {}).items():
        for target in task_config.get("required", []):
            specs.append((str(target["path"]), list(target.get("sections", [])), f"task:{task}"))
    for stage, targets in config.get("stages", {}).items():
        for target in targets:
            specs.append((str(target["path"]), list(target.get("sections", [])), f"stage:{stage}"))
    for route in config.get("routes", []):
        for target in route.get("targets", []):
            specs.append((str(target["path"]), list(target.get("sections", [])), f"route:{route['id']}"))
    return specs


def _doctor(arguments: argparse.Namespace) -> int:
    started = time.perf_counter()
    root = Path(arguments.root).resolve()
    config = load_config(root)
    index = load_index(root, config)
    findings: list[dict[str, str]] = []

    route_ids = [str(route.get("id", "")) for route in config.get("routes", [])]
    duplicates = sorted({route_id for route_id in route_ids if route_ids.count(route_id) > 1})
    for route_id in duplicates:
        findings.append({"severity": "error", "message": f"duplicate route id: {route_id}"})

    known_kinds = {"mechanism", "reference"} | {
        str(meta.get("kind", "reference")) for meta in config.get("documents", {}).values()
    }
    for path in config.get("documents", {}):
        if not (root / path).exists():
            findings.append({"severity": "error", "message": f"document metadata references missing file: {path}"})

    for ref_file in sorted((root / "references").glob("*.md")):
        rel = ref_file.relative_to(root).as_posix()
        if rel not in config.get("documents", {}):
            findings.append(
                {"severity": "error", "message": f"top-level reference missing from documents metadata: {rel}"}
            )

    known_tasks = set(config.get("tasks", {}))
    for task_name, task_config in config.get("tasks", {}).items():
        for kind in task_config.get("exclude_kinds", []):
            if kind not in known_kinds:
                findings.append(
                    {"severity": "error", "message": f"task {task_name} excludes unknown kind: {kind}"}
                )

    for group_name, specs in (
        ("classifiers", config.get("classifiers", [])),
        ("intent_classifiers", config.get("intent_classifiers", [])),
    ):
        for classifier in specs:
            task = str(classifier.get("task", ""))
            if task not in known_tasks:
                findings.append({"severity": "error", "message": f"classifier references unknown task: {task}"})
            for pattern in classifier.get("patterns", []):
                try:
                    re.compile(normalize_text(str(pattern)))
                except re.error as exc:
                    findings.append(
                        {"severity": "error", "message": f"{group_name} ({task}) invalid regex {pattern!r}: {exc}"}
                    )

    known_stages = set(config.get("stages", {}))
    for classifier in config.get("stage_classifiers", []):
        stage = str(classifier.get("stage", ""))
        if stage not in known_stages:
            findings.append({"severity": "error", "message": f"classifier references unknown stage: {stage}"})
        for pattern in classifier.get("patterns", []):
            try:
                re.compile(normalize_text(str(pattern)))
            except re.error as exc:
                findings.append(
                    {"severity": "error", "message": f"stage_classifiers ({stage}) invalid regex {pattern!r}: {exc}"}
                )

    for route in config.get("routes", []):
        route_id = str(route.get("id", ""))
        has_matcher = bool(route.get("terms")) or bool(route.get("patterns"))
        if not route_id or not has_matcher or not route.get("targets"):
            findings.append(
                {
                    "severity": "error",
                    "message": f"route requires id, terms/patterns, and targets: {route_id or '<empty>'}",
                }
            )
        for pattern in route.get("patterns", []):
            try:
                re.compile(normalize_text(str(pattern)))
            except re.error as exc:
                findings.append(
                    {"severity": "error", "message": f"route {route_id} invalid regex {pattern!r}: {exc}"}
                )
        for task in route.get("tasks", []):
            if task not in known_tasks:
                findings.append(
                    {"severity": "error", "message": f"route {route_id} references unknown task: {task}"}
                )

    for path, sections, owner in _target_specs(config):
        absolute = root / path
        if not absolute.exists():
            findings.append({"severity": "error", "message": f"{owner} references missing file: {path}"})
            continue
        for section in sections:
            matched = index.chunks_for_target(path, [str(section)])
            if not matched:
                findings.append(
                    {
                        "severity": "error",
                        "message": f"{owner} references missing section: {path}#{section}",
                    }
                )
            elif len(matched) > 1:
                headings_list = ", ".join(chunk.heading for chunk in matched)
                findings.append(
                    {
                        "severity": "error",
                        "message": f"{owner} section '{path}#{section}' matched multiple sections: {headings_list}",
                    }
                )

    error_count = sum(1 for finding in findings if finding["severity"] == "error")
    result = {
        "protocol_version": 1,
        "ok": error_count == 0,
        "index": {
            "mode": "memory",
            "chunks": index.chunk_count,
            "elapsed_ms": round(index.elapsed_ms, 3),
        },
        "checked_targets": len(_target_specs(config)),
        "checked_documents": len(config.get("documents", {})),
        "elapsed_ms": round((time.perf_counter() - started) * 1000, 3),
        "findings": findings,
    }

    if arguments.format == "json":
        sys.stdout.write(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    else:
        lines = [
            "# Sanguosha Preflight Doctor",
            "",
            f"- Result: `{'pass' if result['ok'] else 'fail'}`",
            f"- Indexed chunks: `{index.chunk_count}`",
            f"- Checked targets: `{result['checked_targets']}`",
            f"- Checked documents: `{result['checked_documents']}`",
            f"- Elapsed: `{result['elapsed_ms']:.1f} ms`",
        ]
        if findings:
            lines.extend(["", "## Findings", ""])
            lines.extend(f"- **{item['severity'].upper()}**: {item['message']}" for item in findings)
        sys.stdout.write("\n".join(lines).rstrip() + "\n")
    return 0 if result["ok"] else 1


def _validate(arguments: argparse.Namespace) -> int:
    root = Path(arguments.root).resolve()
    result = validate_skill(root)
    if arguments.format == "json":
        sys.stdout.write(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    else:
        sys.stdout.write(validation_as_markdown(result))
    if not result["ok"]:
        return 1
    if arguments.strict and result["counts"]["warning"] > 0:
        return 1
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Deterministic in-memory local preflight for the Sanguosha design skill."
    )
    parser.add_argument("--root", default=str(default_root()), help="Skill root directory.")
    subparsers = parser.add_subparsers(dest="command", required=True)

    context_parser = subparsers.add_parser("context", help="Route and compile focused references.")
    context_parser.add_argument("--query")
    context_parser.add_argument("--query-file")
    context_parser.add_argument("--task", choices=sorted(VALID_TASKS), default="auto")
    context_parser.add_argument("--stage", choices=sorted(VALID_STAGES), default="auto")
    context_parser.add_argument("--max-chars", type=int)
    context_parser.add_argument("--max-chunks", type=int)
    context_parser.add_argument("--search-chunks", type=int)
    context_parser.add_argument("--plan-only", action="store_true")
    context_parser.add_argument("--format", choices=("markdown", "json"), default="markdown")
    context_parser.set_defaults(handler=_context)

    doctor_parser = subparsers.add_parser("doctor", help="Validate routes and indexed sections.")
    doctor_parser.add_argument("--format", choices=("markdown", "json"), default="markdown")
    doctor_parser.set_defaults(handler=_doctor)

    validate_parser = subparsers.add_parser(
        "validate", help="Validate SKILL.md frontmatter, links, and cross-harness portability."
    )
    validate_parser.add_argument("--strict", action="store_true", help="Fail on warnings as well as errors.")
    validate_parser.add_argument("--format", choices=("markdown", "json"), default="markdown")
    validate_parser.set_defaults(handler=_validate)
    return parser


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8")
    parser = build_parser()
    arguments = parser.parse_args(argv)
    return int(arguments.handler(arguments))
