#!/usr/bin/env python3
"""以 pyproject.toml 为唯一版本来源，同步前端 package.json / package-lock.json。

用法：
    python scripts/sync_version.py            # 同步写入
    python scripts/sync_version.py --check    # 仅校验，不一致时退出码为 1
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PYPROJECT = ROOT / "pyproject.toml"
PACKAGE_JSON = ROOT / "web" / "package.json"
PACKAGE_LOCK = ROOT / "web" / "package-lock.json"


def read_project_version() -> str:
    source = PYPROJECT.read_text(encoding="utf-8")
    match = re.search(r"(?ms)^\[project\]\s*$.*?^version\s*=\s*[\"']([^\"']+)[\"']", source)
    if not match:
        raise SystemExit(f"未能在 {PYPROJECT} 中找到 [project].version")
    return match.group(1)


def load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def save_json(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="只校验版本是否一致，不修改文件")
    args = parser.parse_args()

    version = read_project_version()
    problems: list[str] = []

    package = load_json(PACKAGE_JSON)
    if package.get("version") != version:
        problems.append(f"{PACKAGE_JSON.relative_to(ROOT)}: {package.get('version')} != {version}")
        if not args.check:
            package["version"] = version
            save_json(PACKAGE_JSON, package)

    lock = load_json(PACKAGE_LOCK)
    if lock.get("version") != version:
        problems.append(f"{PACKAGE_LOCK.relative_to(ROOT)} 顶层: {lock.get('version')} != {version}")
        if not args.check:
            lock["version"] = version

    root_package = lock.get("packages", {}).get("")
    if root_package is not None and root_package.get("version") != version:
        problems.append(
            f"{PACKAGE_LOCK.relative_to(ROOT)} packages['']: {root_package.get('version')} != {version}"
        )
        if not args.check:
            root_package["version"] = version

    if args.check:
        if problems:
            print("版本不一致，请运行 python scripts/sync_version.py 同步：", file=sys.stderr)
            for problem in problems:
                print(f"  - {problem}", file=sys.stderr)
            return 1
        print(f"版本一致: {version}")
        return 0

    if not args.check:
        save_json(PACKAGE_LOCK, lock)

    if problems:
        print(f"已同步到 {version}:")
        for problem in problems:
            print(f"  - {problem}")
    else:
        print(f"版本已是 {version}，无需修改")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
