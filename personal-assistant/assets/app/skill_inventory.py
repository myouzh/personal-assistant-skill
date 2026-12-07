"""Read the workspace's generated inventory and compare its local skill entry points."""

import hashlib
import json
import os
import re
from pathlib import Path

SOURCE = "插件 Skill 安装/SKILLS.md"
LOCAL_SOURCE = "本机技能目录"
DIRECTORIES = {
    "共享目录": ".agents",
    "Codex": ".codex",
    "Claude Code": ".claude",
    "Cursor": ".cursor",
    "Gemini": ".gemini",
    "WorkBuddy": ".workbuddy",
    "CodeBuddy": ".codebuddy",
}
ROW = re.compile(r"^\|\s*`\$([^`|]+)`\s*\|\s*(.*?)\s*\|\s*$")


def parse_manifest(text):
    count = re.search(r"^共\s*(\d+)\s*个技能", text, re.M)
    entries = {}
    for line in text.splitlines():
        match = ROW.fullmatch(line.strip())
        if match:
            name, paths = match.groups()
            locations = re.findall(r"`([^`]+)`", paths)
            if name in entries or not locations:
                raise ValueError("技能名称重复或缺少入口")
            entries[name] = locations
    if count is None or len(entries) != int(count[1]):
        raise ValueError("清单行数与来源声明不一致")
    return entries


def read_inventory(root, home=None):
    home = home or Path.home()
    result = {"source": SOURCE, "message": "", "skills": []}
    manifest = root / SOURCE
    try:
        entries = parse_manifest(manifest.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        if manifest.is_symlink():
            result["message"] = "技能清单的链接目标不存在。"
            return result
        entries = None
        result["source"] = LOCAL_SOURCE
    except (OSError, ValueError) as exc:
        result["message"] = f"无法读取技能清单：{exc}"
        return result

    # Keep the manifest's scope. Skills installed only in another client are not new inventory rows.
    items = {name: {} for name in entries or {}}
    fingerprints = {}

    def add(name, path, directory):
        label = "~/" + path.relative_to(home).as_posix() if path.is_relative_to(home) else str(path)
        if label in items[name]:
            return
        try:
            real = path.resolve(strict=True)
            if real not in fingerprints:
                fingerprints[real] = hashlib.sha256(
                    real.read_bytes().replace(b"\r\n", b"\n")
                ).hexdigest()
            digest = fingerprints[real]
        except (OSError, RuntimeError):
            digest = None
        items[name][label] = (directory, digest)

    directories = {folder: label for label, folder in DIRECTORIES.items()}
    for name, locations in (entries or {}).items():
        for location in locations:
            parts = location.replace("\\", "/").split("/")
            if (
                len(parts) != 5
                or parts[0] != "~"
                or parts[1] not in directories
                or parts[2] != "skills"
                or parts[3] in (".", "..", "")
                or parts[4] != "SKILL.md"
            ):
                result["message"] = "清单含有无法识别的入口路径。"
                return result
            add(name, home.joinpath(*parts[1:]), directories[parts[1]])

    for label, folder in DIRECTORIES.items():
        if entries is not None and label in ("共享目录", "Codex"):
            continue
        directory = home / folder / "skills"
        if label == "Claude Code" and home == Path.home() and os.environ.get("CLAUDE_CONFIG_DIR"):
            directory = Path(os.environ["CLAUDE_CONFIG_DIR"]).expanduser() / "skills"
        for path in directory.glob("*/SKILL.md"):
            if path.parent.name.startswith("."):
                continue
            try:
                with path.open("rb") as f:
                    header = (
                        f.read(8192).decode("utf-8-sig", errors="replace").replace("\r\n", "\n")
                    )
            except OSError:
                continue
            name = path.parent.name
            if header.startswith("---\n"):
                meta = header[4:].split("\n---", 1)[0]
                match = re.search(r"^name:[ \t]*(.+)$", meta, re.M)
                if match:
                    name = match[1].strip().strip("'\042")
            if entries is None:
                items.setdefault(name, {})
            if name in items:
                add(name, path, label)
    for name, locations in sorted(items.items(), key=lambda item: item[0].casefold()):
        # A single deterministic entry for every reader, even when native copies diverge.
        ordered = sorted(locations, key=lambda p: (list(DIRECTORIES).index(locations[p][0]), p))
        entry = next((p for p in ordered if locations[p][1]), None)
        reference = locations[entry][1] if entry else None
        copies = [
            {
                "directory": locations[p][0],
                "path": p,
                "status": "无法读取"
                if not locations[p][1]
                else "说明一致"
                if locations[p][1] == reference
                else "说明不同",
            }
            for p in ordered
        ]
        result["skills"].append({"name": name, "entry": entry, "copies": copies})
    if entries is None and not items:
        result["message"] = "本机技能目录中尚未找到可读的技能。"
    return result


def sync_inventory(db, root):
    inventory = read_inventory(root)
    db.execute(
        """INSERT INTO config(key,value) VALUES('skill_inventory',?)
                ON CONFLICT(key) DO UPDATE SET value=excluded.value WHERE value<>excluded.value""",
        (json.dumps(inventory, ensure_ascii=False),),
    )
    return inventory


def inventory_snapshot(db):
    row = db.execute("SELECT value FROM config WHERE key='skill_inventory'").fetchone()
    return (
        json.loads(row[0]) if row else {"source": SOURCE, "skills": [], "message": "等待首次扫描。"}
    )
