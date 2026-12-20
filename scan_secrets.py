#!/usr/bin/env python3
"""Local secret scanner: reports locations only; never prints secret values or sends data."""
from __future__ import annotations
import argparse
import re
from pathlib import Path

SKIP_DIRS = {'.git', '.venv', 'venv', 'node_modules', '__pycache__', 'dist', 'build'}
MAX_FILE_BYTES = 2 * 1024 * 1024
RULES = [
    ('cloud-key', re.compile(r'(?<![A-Z0-9])(?:AKIA|ASIA)[A-Z0-9]{16}(?![A-Z0-9])')),
    ('github-token', re.compile(r'\b(?:gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]{20,})\b')),
    ('slack-token', re.compile(r'\bxox[baprs]-[A-Za-z0-9-]{10,}\b')),
    ('jwt-like', re.compile(r'\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b')),
    ('secret-assignment', re.compile(
        r'''(?i)\b(?:api[_-]?key|access[_-]?token|refresh[_-]?token|client[_-]?secret|secret[_-]?key|password)\b\s*[:=]\s*["']?([A-Za-z0-9._~+/=-]{12,})'''
    )),
]

def scan(root: Path) -> int:
    hits = 0
    for path in root.rglob('*'):
        if path.is_symlink() or not path.is_file() or any(part in SKIP_DIRS for part in path.parts):
            continue
        try:
            if path.stat().st_size > MAX_FILE_BYTES:
                continue
            text = path.read_text(encoding='utf-8', errors='ignore')
        except (OSError, UnicodeError):
            continue
        for line_no, line in enumerate(text.splitlines(), 1):
            for label, rule in RULES:
                if rule.search(line):
                    print(f'{label}\t{path}:{line_no}\t[value redacted]')
                    hits += 1
    print(f'Findings: {hits} (values were not displayed)')
    return hits

def main() -> int:
    parser = argparse.ArgumentParser(description='Find likely exposed secrets locally without printing values.')
    parser.add_argument('path', nargs='?', default='.', help='directory to scan (default: current directory)')
    args = parser.parse_args()
    root = Path(args.path).resolve()
    if not root.is_dir():
        parser.error(f'not a directory: {root}')
    scan(root)
    return 0

if __name__ == '__main__':
    raise SystemExit(main())
