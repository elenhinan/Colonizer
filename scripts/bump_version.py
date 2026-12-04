#!/usr/bin/env python3
"""
Bump Colonizer's version in webdaemon/version.py, commit the change, and create
a matching annotated (or GPG-signed) Git tag vMAJOR.MINOR.PATCH.
"""

import argparse
import os
import re
import subprocess
import sys

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VERSION_FILE = os.path.join(REPO_ROOT, 'webdaemon', 'version.py')
SEMVER_RE = re.compile(r'^v?(\d+)\.(\d+)\.(\d+)$')
VERSION_LINE_RE = re.compile(r"^__version_info__\s*=\s*\([^\)]*\)", re.MULTILINE)


def _git(args, check=True):
	return subprocess.run(['git'] + args, cwd=REPO_ROOT, capture_output=True, text=True, check=check)


def parse_version(raw: str):
	m = SEMVER_RE.match(raw.strip())
	if not m:
		raise ValueError(f"Invalid version '{raw}'. Expected MAJOR.MINOR.PATCH (e.g. 2.4.0).")
	return m.group(1), m.group(2), m.group(3)


def update_version_file(major: str, minor: str, patch: str, notes=None) -> str:
	with open(VERSION_FILE, 'r', encoding='utf-8') as f:
		content = f.read()

	new_line = f"__version_info__ = ('{major}', '{minor}', '{patch}')"
	if not VERSION_LINE_RE.search(content):
		raise RuntimeError(f"Could not find __version_info__ in {VERSION_FILE}")

	updated = VERSION_LINE_RE.sub(new_line, content, count=1)

	if notes:
		if not updated.endswith('\n'):
			updated += '\n'
		updated += f"# v{major}.{minor}.{patch}\n"
		for note in notes:
			updated += f"# - {note}\n"

	with open(VERSION_FILE, 'w', encoding='utf-8') as f:
		f.write(updated)

	return f"{major}.{minor}.{patch}"


def main(argv=None):
	parser = argparse.ArgumentParser(description='Bump webdaemon/version.py and create matching vX.Y.Z Git tag.')
	parser.add_argument('version', help='Target version in MAJOR.MINOR.PATCH format (e.g. 2.4.0)')
	parser.add_argument('-m', '--note', action='append', default=[], help='Optional changelog bullet to append to version.py (repeatable)')
	parser.add_argument('-s', '--sign', action='store_true', help='Create a GPG-signed Git tag (git tag -s)')
	parser.add_argument('--no-git', action='store_true', help='Only update webdaemon/version.py without committing or tagging')
	args = parser.parse_args(argv)

	major, minor, patch = parse_version(args.version)
	ver_str = f"{major}.{minor}.{patch}"
	tag_name = f"v{ver_str}"

	if not args.no_git:
		status = _git(['status', '--porcelain']).stdout.strip()
		if status:
			print("ERROR: Working tree is not clean. Commit or stash changes first:\n" + status, file=sys.stderr)
			sys.exit(1)

		existing_tag = _git(['tag', '-l', tag_name]).stdout.strip()
		if existing_tag == tag_name:
			print(f"ERROR: Git tag '{tag_name}' already exists.", file=sys.stderr)
			sys.exit(1)

	update_version_file(major, minor, patch, notes=args.note)
	print(f"Updated {os.path.relpath(VERSION_FILE, REPO_ROOT)} -> {ver_str}")

	if args.no_git:
		return

	_git(['add', os.path.relpath(VERSION_FILE, REPO_ROOT)])
	_git(['commit', '-m', f'Bump version to {ver_str}'])
	tag_flag = '-s' if args.sign else '-a'
	_git(['tag', tag_flag, tag_name, '-m', f'Release {tag_name}'])
	print(f"Created commit and Git tag '{tag_name}'.")
	print(f"When ready to trigger the GitHub Release workflow, run:\n  git push origin HEAD && git push origin {tag_name}")


if __name__ == '__main__':
	main()
