#!/usr/bin/env python3
"""Zero-dependency cross-platform installer for sanguosha-general-designer."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
from typing import Any, Mapping


SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from sgs_preflight.validate import read_skill_name, validate_skill


RUNTIME_ITEMS = ("SKILL.md", "agents", "config", "references", "scripts")
IGNORED_NAMES = {"__pycache__", ".DS_Store", "Thumbs.db"}
IGNORED_SUFFIXES = (".pyc", ".pyo", ".pyd")

TARGET_ALIASES: dict[str, str] = {
    "all": "all",
    "agents": "agents",
    "shared": "agents",
    "codex": "codex",
    "codex-home": "codex-home",
    "antigravity": "antigravity",
    "agy": "antigravity",
    "deepseek": "deepseek",
    "dsh": "deepseek",
    "deepseek-harness": "deepseek",
}


@dataclass(frozen=True)
class InstallTarget:
    labels: tuple[str, ...]
    root_dir: Path
    skill_dir: Path


def default_source_root() -> Path:
    return Path(__file__).resolve().parents[1]


def _is_junction(path: Path) -> bool:
    isjunction = getattr(os.path, "isjunction", None)
    if callable(isjunction):
        try:
            return bool(isjunction(path))
        except OSError:
            return False
    if os.name != "nt":
        return False
    try:
        st = os.lstat(path)
    except OSError:
        return False
    attrs = getattr(st, "st_file_attributes", 0)
    reparse = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x0400)
    return bool(attrs & reparse) and not path.is_symlink()


def _is_link_or_junction(path: Path) -> bool:
    return path.is_symlink() or _is_junction(path)


def _exists_or_link(path: Path) -> bool:
    return path.exists() or _is_link_or_junction(path)


def _link_target(path: Path) -> str | None:
    try:
        return str(os.readlink(path))
    except OSError:
        try:
            return str(path.resolve())
        except OSError:
            return None


def _remove_existing(path: Path) -> None:
    if _is_junction(path):
        os.rmdir(path)
        return
    if path.is_symlink():
        try:
            path.unlink()
        except OSError:
            os.rmdir(path)
        return
    if path.is_dir():
        shutil.rmtree(path)
        return
    path.unlink()


def _normalize_targets(raw_targets: list[str] | None) -> list[str]:
    if not raw_targets:
        return []
    normalized: list[str] = []
    for item in raw_targets:
        for part in item.split(","):
            token = part.strip().lower()
            if not token:
                continue
            if token not in TARGET_ALIASES:
                valid = ", ".join(sorted(TARGET_ALIASES))
                raise ValueError(f"Unknown target '{part}'. Valid targets: {valid}")
            canonical = TARGET_ALIASES[token]
            if canonical not in normalized:
                normalized.append(canonical)
    return normalized


def resolve_targets(
    skill_name: str,
    targets: list[str],
    scope: str,
    project: Path | None = None,
    custom_dests: list[Path] | None = None,
    home: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> list[InstallTarget]:
    env_map = os.environ if env is None else env
    home_dir = (Path.home() if home is None else home).expanduser()
    project_dir = (Path.cwd() if project is None else project).expanduser().resolve()

    expanded: list[tuple[str, Path]] = []
    selected = list(targets)
    if not selected and not custom_dests:
        selected = ["all"]

    for target in selected:
        if target == "all":
            if scope == "project":
                expanded.append(("codex+antigravity+deepseek", project_dir / ".agents" / "skills"))
            else:
                dsh_home = Path(env_map.get("DSH_HOME", "")).expanduser() if env_map.get("DSH_HOME") else home_dir / ".dsh"
                expanded.append(("codex", home_dir / ".agents" / "skills"))
                expanded.append(("antigravity", home_dir / ".gemini" / "config" / "skills"))
                expanded.append(("deepseek", dsh_home / "skills"))
        elif target in {"agents", "codex"}:
            if scope == "project":
                expanded.append((target, project_dir / ".agents" / "skills"))
            else:
                expanded.append((target, home_dir / ".agents" / "skills"))
        elif target == "codex-home":
            if scope == "project":
                expanded.append(("codex-home", project_dir / ".codex" / "skills"))
            else:
                codex_home = (
                    Path(env_map["CODEX_HOME"]).expanduser()
                    if env_map.get("CODEX_HOME")
                    else home_dir / ".codex"
                )
                expanded.append(("codex-home", codex_home / "skills"))
        elif target == "antigravity":
            if scope == "project":
                expanded.append(("antigravity", project_dir / ".agents" / "skills"))
            else:
                expanded.append(("antigravity", home_dir / ".gemini" / "config" / "skills"))
        elif target == "deepseek":
            if scope == "project":
                expanded.append(("deepseek", project_dir / ".dsh" / "skills"))
            else:
                dsh_home = (
                    Path(env_map["DSH_HOME"]).expanduser()
                    if env_map.get("DSH_HOME")
                    else home_dir / ".dsh"
                )
                expanded.append(("deepseek", dsh_home / "skills"))

    for dest in custom_dests or []:
        expanded.append(("custom", dest.expanduser()))

    merged: dict[str, tuple[list[str], Path]] = {}
    order: list[str] = []
    for label, root_dir in expanded:
        abs_root = root_dir.resolve(strict=False)
        key = str(abs_root).casefold() if os.name == "nt" else str(abs_root)
        if key not in merged:
            merged[key] = ([label], abs_root)
            order.append(key)
        elif label not in merged[key][0]:
            merged[key][0].append(label)

    return [
        InstallTarget(
            labels=tuple(merged[key][0]),
            root_dir=merged[key][1],
            skill_dir=merged[key][1] / skill_name,
        )
        for key in order
    ]


def _should_ignore(name: str) -> bool:
    return name in IGNORED_NAMES or name.endswith(IGNORED_SUFFIXES)


def _copy_runtime(source: Path, dest: Path) -> int:
    dest.mkdir(parents=True, exist_ok=True)
    copied_files = 0
    for item_name in RUNTIME_ITEMS:
        src_item = source / item_name
        if not src_item.exists():
            continue
        dst_item = dest / item_name
        if src_item.is_file():
            shutil.copy2(src_item, dst_item)
            copied_files += 1
            continue
        for dirpath, dirnames, filenames in os.walk(src_item):
            dirnames[:] = sorted(d for d in dirnames if not _should_ignore(d))
            rel_dir = Path(dirpath).relative_to(src_item)
            target_dir = dst_item / rel_dir
            target_dir.mkdir(parents=True, exist_ok=True)
            for filename in sorted(filenames):
                if _should_ignore(filename):
                    continue
                shutil.copy2(Path(dirpath) / filename, target_dir / filename)
                copied_files += 1
    return copied_files


def _create_link(source: Path, dest: Path) -> str:
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.symlink(source, dest, target_is_directory=True)
        return "symlink"
    except OSError as exc:
        if os.name != "nt":
            raise RuntimeError(
                f"Failed to create symlink {dest} -> {source}: {exc}. Use --mode copy instead."
            ) from exc
        proc = subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(dest), str(source)],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode == 0 and _exists_or_link(dest):
            return "junction"
        detail = (proc.stderr or proc.stdout or str(exc)).strip()
        raise RuntimeError(
            f"Failed to create symlink or Windows directory junction at {dest}: {detail}. "
            "Use --mode copy instead."
        ) from exc


def _same_or_inside_source(dest: Path, source: Path) -> bool:
    try:
        target = dest.resolve(strict=False)
        src = source.resolve()
    except OSError:
        return False
    if os.name == "nt":
        target = Path(str(target).casefold())
        src = Path(str(src).casefold())
    return target == src or target.is_relative_to(src)


def install_skill(
    source: Path,
    targets: list[InstallTarget],
    mode: str = "copy",
    force: bool = False,
    dry_run: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    source = source.resolve()
    if validate:
        validation = validate_skill(source)
        if not validation["ok"]:
            return {
                "ok": False,
                "action": "install",
                "error": "Skill validation failed; fix errors or pass --no-validate.",
                "validation": validation,
                "results": [],
            }

    skill_name = read_skill_name(source)
    results: list[dict[str, Any]] = []
    all_ok = True

    for target in targets:
        dest = target.skill_dir
        entry: dict[str, Any] = {
            "targets": list(target.labels),
            "destination": str(dest),
            "mode": mode,
            "dry_run": dry_run,
        }

        if _same_or_inside_source(dest, source) and not _is_link_or_junction(dest):
            entry["status"] = "error"
            entry["message"] = "Destination is the source repository or inside it; refusing to install."
            all_ok = False
            results.append(entry)
            continue

        already_exists = _exists_or_link(dest)
        if already_exists and not force:
            entry["status"] = "skipped"
            entry["message"] = "Already exists; pass --force to replace."
            all_ok = False
            results.append(entry)
            continue

        if dry_run:
            entry["status"] = "would-replace" if already_exists else "would-install"
            entry["message"] = f"Would install via {mode} mode."
            results.append(entry)
            continue

        try:
            if already_exists:
                _remove_existing(dest)
            if mode == "link":
                link_kind = _create_link(source, dest)
                entry["status"] = "installed"
                entry["link_kind"] = link_kind
                entry["message"] = f"Linked ({link_kind}) -> {source}"
            else:
                file_count = _copy_runtime(source, dest)
                entry["status"] = "installed"
                entry["copied_files"] = file_count
                entry["message"] = f"Copied {file_count} runtime files."
        except Exception as exc:  # noqa: BLE001
            entry["status"] = "error"
            entry["message"] = str(exc)
            all_ok = False

        results.append(entry)

    return {
        "ok": all_ok,
        "action": "install",
        "skill_name": skill_name,
        "source": str(source),
        "results": results,
    }


def uninstall_skill(
    source: Path,
    targets: list[InstallTarget],
    force: bool = False,
    dry_run: bool = False,
) -> dict[str, Any]:
    source = source.resolve()
    skill_name = read_skill_name(source)
    results: list[dict[str, Any]] = []
    all_ok = True

    for target in targets:
        dest = target.skill_dir
        entry: dict[str, Any] = {
            "targets": list(target.labels),
            "destination": str(dest),
            "dry_run": dry_run,
        }

        if not _exists_or_link(dest):
            entry["status"] = "not-installed"
            entry["message"] = "Nothing to remove."
            results.append(entry)
            continue

        if _same_or_inside_source(dest, source) and not _is_link_or_junction(dest):
            entry["status"] = "error"
            entry["message"] = "Destination is the source repository or inside it; refusing to remove."
            all_ok = False
            results.append(entry)
            continue

        if not _is_link_or_junction(dest) and not force:
            if not dest.is_dir() or not (dest / "SKILL.md").exists():
                entry["status"] = "error"
                entry["message"] = "Target is not a recognized skill directory; pass --force to remove."
                all_ok = False
                results.append(entry)
                continue
            try:
                installed_name = read_skill_name(dest)
            except Exception:  # noqa: BLE001
                installed_name = None
            if installed_name != skill_name:
                entry["status"] = "error"
                entry["message"] = (
                    f"Target skill name '{installed_name}' does not match '{skill_name}'; "
                    "pass --force to remove."
                )
                all_ok = False
                results.append(entry)
                continue

        if dry_run:
            entry["status"] = "would-remove"
            entry["message"] = "Would remove existing installation."
            results.append(entry)
            continue

        try:
            _remove_existing(dest)
            entry["status"] = "removed"
            entry["message"] = "Removed."
        except Exception as exc:  # noqa: BLE001
            entry["status"] = "error"
            entry["message"] = str(exc)
            all_ok = False

        results.append(entry)

    return {
        "ok": all_ok,
        "action": "uninstall",
        "skill_name": skill_name,
        "source": str(source),
        "results": results,
    }


def inspect_status(source: Path, targets: list[InstallTarget]) -> dict[str, Any]:
    source = source.resolve()
    skill_name = read_skill_name(source)
    results: list[dict[str, Any]] = []

    for target in targets:
        dest = target.skill_dir
        entry: dict[str, Any] = {
            "targets": list(target.labels),
            "destination": str(dest),
        }
        if not _exists_or_link(dest):
            entry["status"] = "not-installed"
        elif _is_junction(dest):
            entry["status"] = "linked"
            entry["link_kind"] = "junction"
            entry["link_target"] = _link_target(dest)
            entry["valid"] = (dest / "SKILL.md").exists() and validate_skill(dest)["ok"]
        elif dest.is_symlink():
            entry["status"] = "linked"
            entry["link_kind"] = "symlink"
            entry["link_target"] = _link_target(dest)
            entry["valid"] = (dest / "SKILL.md").exists() and validate_skill(dest)["ok"]
        elif dest.is_dir() and (dest / "SKILL.md").exists():
            entry["status"] = "copied"
            entry["valid"] = validate_skill(dest)["ok"]
        else:
            entry["status"] = "other"
            entry["valid"] = False
        results.append(entry)

    return {
        "ok": True,
        "action": "status",
        "skill_name": skill_name,
        "source": str(source),
        "results": results,
    }


def _format_text(payload: dict[str, Any]) -> str:
    lines = [
        f"# Sanguosha Skill Installer ({payload['action']})",
        "",
        f"- Skill: `{payload.get('skill_name', 'unknown')}`",
        f"- Result: `{'ok' if payload['ok'] else 'failed'}`",
    ]
    if payload.get("error"):
        lines.append(f"- Error: {payload['error']}")
    if payload.get("results"):
        lines.extend(["", "## Targets", ""])
        for item in payload["results"]:
            labels = ", ".join(item["targets"])
            extra = item.get("message") or ""
            if item.get("link_target"):
                extra = f"({item.get('link_kind', 'link')} -> {item['link_target']})"
            elif item["status"] == "copied":
                extra = f"(valid={item.get('valid')})"
            suffix = f" - {extra}" if extra else ""
            lines.append(f"- [{labels}] `{item['destination']}`: **{item['status']}**{suffix}")
    return "\n".join(lines).rstrip() + "\n"


def _add_common_target_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--target",
        action="append",
        help=(
            "Target harness (repeatable or comma-separated): "
            "all, agents/shared, codex, codex-home, antigravity/agy, deepseek/dsh."
        ),
    )
    parser.add_argument(
        "--scope",
        choices=("user", "project"),
        default="user",
        help="Install into user global directories (default) or a project directory.",
    )
    parser.add_argument(
        "--project",
        help="Project root directory when --scope project is used (defaults to current directory).",
    )
    parser.add_argument(
        "--dest",
        action="append",
        help="Explicit parent skills directory (skill will be installed under <dest>/<skill-name>).",
    )
    parser.add_argument("--format", choices=("text", "json"), default="text")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Install, inspect, or uninstall sanguosha-general-designer for Codex, Antigravity, and DeepSeek Harness.",
        epilog=(
            "Examples:\n"
            "  python scripts/install.py install --target all\n"
            "  python scripts/install.py install --target all --mode link --force\n"
            "  python scripts/install.py install --scope project --project /path/to/repo\n"
            "  python scripts/install.py status --target all\n"
            "  python scripts/install.py uninstall --target all"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--source", default=str(default_source_root()), help="Source skill directory.")
    subparsers = parser.add_subparsers(dest="command", required=True)

    install_parser = subparsers.add_parser("install", help="Install the skill to one or more harnesses.")
    _add_common_target_args(install_parser)
    install_parser.add_argument(
        "--mode",
        choices=("copy", "link"),
        default="copy",
        help="'copy' installs only runtime files (default); 'link' creates a symlink or Windows junction.",
    )
    install_parser.add_argument("--force", action="store_true", help="Replace an existing installation.")
    install_parser.add_argument("--dry-run", action="store_true", help="Preview changes without modifying files.")
    install_parser.add_argument("--no-validate", action="store_true", help="Skip SKILL.md validation before install.")

    uninstall_parser = subparsers.add_parser("uninstall", help="Remove the skill from one or more harnesses.")
    _add_common_target_args(uninstall_parser)
    uninstall_parser.add_argument("--force", action="store_true", help="Remove even if target directory is non-standard.")
    uninstall_parser.add_argument("--dry-run", action="store_true", help="Preview removals without modifying files.")

    status_parser = subparsers.add_parser("status", help="Inspect installation status across harnesses.")
    _add_common_target_args(status_parser)
    return parser


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8")

    parser = build_parser()
    args = parser.parse_args(argv)
    source = Path(args.source).resolve()
    skill_name = read_skill_name(source)
    normalized_targets = _normalize_targets(args.target)
    custom_dests = [Path(item) for item in (args.dest or [])]
    project_path = Path(args.project) if args.project else None
    targets = resolve_targets(
        skill_name=skill_name,
        targets=normalized_targets,
        scope=args.scope,
        project=project_path,
        custom_dests=custom_dests,
    )

    if args.command == "install":
        payload = install_skill(
            source=source,
            targets=targets,
            mode=args.mode,
            force=args.force,
            dry_run=args.dry_run,
            validate=not args.no_validate,
        )
    elif args.command == "uninstall":
        payload = uninstall_skill(
            source=source,
            targets=targets,
            force=args.force,
            dry_run=args.dry_run,
        )
    else:
        payload = inspect_status(source=source, targets=targets)

    if args.format == "json":
        sys.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    else:
        sys.stdout.write(_format_text(payload))
    return 0 if payload["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
