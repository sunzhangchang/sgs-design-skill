from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
from typing import Any
from urllib.parse import unquote


ALLOWED_FRONTMATTER_KEYS = {
    "name",
    "description",
    "license",
    "compatibility",
    "metadata",
    "allowed-tools",
}
STRICT_NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
TOP_LEVEL_KEY_RE = re.compile(r"^([A-Za-z0-9_-]+):(?:\s*(.*))?$")
NESTED_KEY_RE = re.compile(r"^\s+([A-Za-z0-9_-]+):(?:\s*(.*))?$")
MARKDOWN_LINK_RE = re.compile(r"!?\[[^\]]*\]\(([^)]+)\)")
INLINE_CODE_RE = re.compile(r"`[^`]*`")
FENCE_RE = re.compile(r"^\s*(```+|~~~+)")
SKILL_RUNTIME_ENTRIES = ("SKILL.md", "agents", "config", "references", "scripts")


@dataclass(frozen=True)
class ValidationFinding:
    code: str
    severity: str
    message: str
    path: str | None = None

    def as_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "code": self.code,
            "severity": self.severity,
            "message": self.message,
        }
        if self.path:
            payload["path"] = self.path
        return payload


@dataclass(frozen=True)
class FrontmatterResult:
    data: dict[str, Any]
    body: str
    errors: list[str]


def _unquote_yaml_scalar(raw: str) -> str:
    value = raw.strip()
    if len(value) >= 2 and value[0] == '"' and value[-1] == '"':
        inner = value[1:-1]
        return (
            inner.replace('\\"', '"')
            .replace("\\n", "\n")
            .replace("\\t", "\t")
            .replace("\\\\", "\\")
        )
    if len(value) >= 2 and value[0] == "'" and value[-1] == "'":
        return value[1:-1].replace("''", "'")
    return value


def parse_frontmatter(text: str) -> FrontmatterResult:
    errors: list[str] = []
    if text.startswith("\ufeff"):
        errors.append("SKILL.md starts with a UTF-8 BOM; save as UTF-8 without BOM.")
        text = text.lstrip("\ufeff")

    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        errors.append("SKILL.md must start with a YAML frontmatter block delimited by '---'.")
        return FrontmatterResult({}, text, errors)

    closing_index: int | None = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            closing_index = idx
            break
    if closing_index is None:
        errors.append("SKILL.md frontmatter is missing a closing '---' delimiter.")
        return FrontmatterResult({}, "", errors)

    frontmatter_lines = lines[1:closing_index]
    body = "\n".join(lines[closing_index + 1 :]).strip()
    data: dict[str, Any] = {}

    idx = 0
    while idx < len(frontmatter_lines):
        line = frontmatter_lines[idx]
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            idx += 1
            continue
        if line[0].isspace():
            errors.append(f"Unexpected indentation in frontmatter line {idx + 2}: {line!r}")
            idx += 1
            continue

        match = TOP_LEVEL_KEY_RE.match(line)
        if not match:
            errors.append(f"Malformed frontmatter line {idx + 2}: {line!r}")
            idx += 1
            continue

        key = match.group(1)
        raw_value = (match.group(2) or "").strip()
        if key in data:
            errors.append(f"Duplicate frontmatter key: '{key}'.")

        if raw_value in {">", ">-", ">+", "|", "|-", "|+"}:
            block_lines: list[str] = []
            idx += 1
            while idx < len(frontmatter_lines):
                next_line = frontmatter_lines[idx]
                if next_line.strip() == "":
                    block_lines.append("")
                    idx += 1
                    continue
                if next_line[0].isspace():
                    block_lines.append(next_line.strip())
                    idx += 1
                    continue
                break
            if raw_value.startswith(">"):
                joined = " ".join(part for part in block_lines if part).strip()
            else:
                joined = "\n".join(block_lines).strip()
            data[key] = joined
            continue

        if raw_value == "":
            nested: dict[str, str] = {}
            idx += 1
            while idx < len(frontmatter_lines):
                next_line = frontmatter_lines[idx]
                next_stripped = next_line.strip()
                if not next_stripped or next_stripped.startswith("#"):
                    idx += 1
                    continue
                if not next_line[0].isspace():
                    break
                nested_match = NESTED_KEY_RE.match(next_line)
                if not nested_match:
                    errors.append(
                        f"Malformed nested mapping in frontmatter line {idx + 2}: {next_line!r}"
                    )
                    idx += 1
                    continue
                nested_key = nested_match.group(1)
                nested_val = _unquote_yaml_scalar(nested_match.group(2) or "")
                nested[nested_key] = nested_val
                idx += 1
            data[key] = nested if nested else ""
            continue

        data[key] = _unquote_yaml_scalar(raw_value)
        idx += 1

    return FrontmatterResult(data, body, errors)


def read_skill_name(root: Path) -> str:
    skill_md = root / "SKILL.md"
    if not skill_md.exists():
        raise ValueError(f"SKILL.md not found in {root}")
    parsed = parse_frontmatter(skill_md.read_text(encoding="utf-8"))
    name = parsed.data.get("name")
    if not isinstance(name, str) or not name.strip():
        raise ValueError(f"Valid frontmatter 'name' not found in {skill_md}")
    return name.strip()


def _iter_markdown_links(text: str) -> list[tuple[int, str]]:
    results: list[tuple[int, str]] = []
    in_fence = False
    fence_marker = ""
    for line_no, raw_line in enumerate(text.splitlines(), start=1):
        fence_match = FENCE_RE.match(raw_line)
        if fence_match:
            marker = fence_match.group(1)[0]
            if not in_fence:
                in_fence = True
                fence_marker = marker
            elif marker == fence_marker:
                in_fence = False
                fence_marker = ""
            continue
        if in_fence:
            continue
        cleaned = INLINE_CODE_RE.sub("", raw_line)
        for match in MARKDOWN_LINK_RE.finditer(cleaned):
            target = match.group(1).strip()
            if target.startswith("<") and target.endswith(">"):
                target = target[1:-1].strip()
            else:
                target = target.split()[0]
            results.append((line_no, target))
    return results


def _validate_markdown_links(root: Path, findings: list[ValidationFinding]) -> int:
    resolved_root = root.resolve()
    files: list[Path] = []
    skill_md = root / "SKILL.md"
    if skill_md.exists():
        files.append(skill_md)
    references_dir = root / "references"
    if references_dir.is_dir():
        files.extend(sorted(references_dir.rglob("*.md")))

    checked_links = 0
    for md_file in files:
        rel_file = md_file.relative_to(root).as_posix()
        try:
            text = md_file.read_text(encoding="utf-8")
        except UnicodeDecodeError as exc:
            findings.append(
                ValidationFinding("SV012", "error", f"File is not valid UTF-8: {exc}", rel_file)
            )
            continue
        for line_no, target in _iter_markdown_links(text):
            if not target or target.startswith(("#", "http://", "https://", "mailto:", "file://")):
                continue
            checked_links += 1
            path_part = unquote(target.split("#", 1)[0].split("?", 1)[0])
            if not path_part:
                continue
            candidate = (md_file.parent / path_part).resolve()
            if not candidate.is_relative_to(resolved_root):
                findings.append(
                    ValidationFinding(
                        "SV012",
                        "error",
                        f"Line {line_no}: link '{target}' points outside the skill root.",
                        rel_file,
                    )
                )
            elif not candidate.exists():
                findings.append(
                    ValidationFinding(
                        "SV012",
                        "error",
                        f"Line {line_no}: broken relative link '{target}'.",
                        rel_file,
                    )
                )
    return checked_links


def _validate_symlinks(root: Path, findings: list[ValidationFinding]) -> None:
    resolved_root = root.resolve()
    for entry_name in SKILL_RUNTIME_ENTRIES:
        entry = root / entry_name
        if not entry.exists() and not entry.is_symlink():
            continue
        candidates: list[Path] = [entry]
        if entry.is_dir() and not entry.is_symlink():
            for dirpath, dirnames, filenames in os.walk(entry, followlinks=False):
                dirnames[:] = [d for d in dirnames if d != "__pycache__"]
                base = Path(dirpath)
                candidates.extend(base / d for d in dirnames)
                candidates.extend(base / f for f in filenames)
        for path in candidates:
            if path.is_symlink():
                target = path.resolve()
                if not target.is_relative_to(resolved_root):
                    findings.append(
                        ValidationFinding(
                            "SV013",
                            "error",
                            f"Symlink points outside skill root: {target}",
                            path.relative_to(root).as_posix(),
                        )
                    )


def _validate_openai_yaml(root: Path, findings: list[ValidationFinding]) -> None:
    yaml_path = root / "agents" / "openai.yaml"
    if not yaml_path.exists():
        return
    rel = "agents/openai.yaml"
    try:
        text = yaml_path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        findings.append(ValidationFinding("SV014", "error", f"Invalid UTF-8: {exc}", rel))
        return

    if not re.search(r"^interface:\s*$", text, re.MULTILINE):
        findings.append(
            ValidationFinding("SV014", "warning", "Missing top-level 'interface:' section.", rel)
        )
        return

    for required_field in ("display_name", "short_description"):
        if not re.search(rf"^\s+{required_field}:\s+\S", text, re.MULTILINE):
            findings.append(
                ValidationFinding(
                    "SV014",
                    "warning",
                    f"Missing 'interface.{required_field}' in agents/openai.yaml.",
                    rel,
                )
            )

    for icon_field in ("icon_small", "icon_large"):
        match = re.search(rf"^\s+{icon_field}:\s*(.+)$", text, re.MULTILINE)
        if match:
            icon_value = _unquote_yaml_scalar(match.group(1))
            icon_path = (root / icon_value).resolve()
            if not icon_path.is_relative_to(root.resolve()) or not icon_path.exists():
                findings.append(
                    ValidationFinding(
                        "SV014",
                        "error",
                        f"Icon '{icon_value}' declared by interface.{icon_field} does not exist.",
                        rel,
                    )
                )


def validate_skill(root: Path) -> dict[str, Any]:
    root = root.resolve()
    findings: list[ValidationFinding] = []
    skill_md = root / "SKILL.md"
    skill_name: str | None = None
    description_len: int | None = None

    if not skill_md.exists():
        findings.append(ValidationFinding("SV001", "error", "SKILL.md not found at skill root.", "SKILL.md"))
    else:
        try:
            content = skill_md.read_text(encoding="utf-8")
        except UnicodeDecodeError as exc:
            findings.append(
                ValidationFinding("SV001", "error", f"SKILL.md is not valid UTF-8: {exc}", "SKILL.md")
            )
            content = None

        if content is not None:
            parsed = parse_frontmatter(content)
            for err in parsed.errors:
                code = "SV002" if "delimiter" in err or "BOM" in err or "start with" in err else "SV003"
                findings.append(ValidationFinding(code, "error", err, "SKILL.md"))

            data = parsed.data
            unexpected_keys = sorted(set(data) - ALLOWED_FRONTMATTER_KEYS)
            if unexpected_keys:
                findings.append(
                    ValidationFinding(
                        "SV005",
                        "error",
                        f"Unexpected SKILL.md frontmatter key(s): {', '.join(unexpected_keys)}. "
                        f"Allowed keys: {', '.join(sorted(ALLOWED_FRONTMATTER_KEYS))}.",
                        "SKILL.md",
                    )
                )
            if "compatibility" in data:
                findings.append(
                    ValidationFinding(
                        "SV006",
                        "warning",
                        "Frontmatter uses 'compatibility', which older Codex validators may reject.",
                        "SKILL.md",
                    )
                )

            raw_name = data.get("name")
            if not isinstance(raw_name, str) or not raw_name.strip():
                findings.append(
                    ValidationFinding("SV004", "error", "Frontmatter requires non-empty 'name'.", "SKILL.md")
                )
            else:
                skill_name = raw_name.strip()
                if len(skill_name) > 64 or not STRICT_NAME_RE.match(skill_name):
                    findings.append(
                        ValidationFinding(
                            "SV007",
                            "error",
                            f"Invalid skill name '{skill_name}': must be 1-64 chars kebab-case "
                            "matching ^[a-z0-9]+(?:-[a-z0-9]+)*$.",
                            "SKILL.md",
                        )
                    )
                elif root.name != skill_name:
                    findings.append(
                        ValidationFinding(
                            "SV008",
                            "warning",
                            f"Directory name '{root.name}' differs from skill name '{skill_name}'. "
                            f"Install into a folder named '{skill_name}' for Codex/Antigravity/DeepSeek Harness.",
                            "SKILL.md",
                        )
                    )

            raw_desc = data.get("description")
            if not isinstance(raw_desc, str) or not raw_desc.strip():
                findings.append(
                    ValidationFinding(
                        "SV004", "error", "Frontmatter requires non-empty 'description'.", "SKILL.md"
                    )
                )
            else:
                desc = raw_desc.strip()
                description_len = len(desc)
                if description_len > 1024:
                    findings.append(
                        ValidationFinding(
                            "SV009",
                            "error",
                            f"Description length {description_len} exceeds 1024-character spec limit.",
                            "SKILL.md",
                        )
                    )
                elif description_len > 500:
                    findings.append(
                        ValidationFinding(
                            "SV010",
                            "warning",
                            f"Description length {description_len} exceeds DeepSeek Harness default "
                            "catalog limit (500 characters).",
                            "SKILL.md",
                        )
                    )
                if "<" in desc or ">" in desc:
                    findings.append(
                        ValidationFinding(
                            "SV010",
                            "warning",
                            "Description contains '<' or '>', which can interfere with XML skill wrappers.",
                            "SKILL.md",
                        )
                    )

            if not parsed.body:
                findings.append(
                    ValidationFinding("SV011", "error", "SKILL.md body is empty.", "SKILL.md")
                )

    checked_links = _validate_markdown_links(root, findings)
    _validate_symlinks(root, findings)
    _validate_openai_yaml(root, findings)

    config_path = root / "config" / "preflight.json"
    if config_path.exists():
        try:
            json.loads(config_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            findings.append(
                ValidationFinding(
                    "SV015", "error", f"Invalid config/preflight.json: {exc}", "config/preflight.json"
                )
            )

    counts = {
        severity: sum(1 for item in findings if item.severity == severity)
        for severity in ("error", "warning", "info")
    }
    return {
        "protocol_version": 1,
        "ok": counts["error"] == 0,
        "root": str(root),
        "skill_name": skill_name,
        "description_length": description_len,
        "checked_links": checked_links,
        "counts": counts,
        "findings": [item.as_dict() for item in findings],
    }


def validation_as_markdown(result: dict[str, Any]) -> str:
    lines = [
        "# Sanguosha Skill Validation",
        "",
        f"- Result: `{'pass' if result['ok'] else 'fail'}`",
        f"- Skill name: `{result['skill_name'] or 'unknown'}`",
        f"- Description length: `{result['description_length'] if result['description_length'] is not None else 'n/a'}`",
        f"- Checked relative links: `{result['checked_links']}`",
        f"- Errors: `{result['counts']['error']}`",
        f"- Warnings: `{result['counts']['warning']}`",
    ]
    if result["findings"]:
        lines.extend(["", "## Findings", ""])
        for item in result["findings"]:
            location = f" (`{item['path']}`)" if item.get("path") else ""
            lines.append(
                f"- **{item['severity'].upper()} {item['code']}**{location}: {item['message']}"
            )
    return "\n".join(lines).rstrip() + "\n"
