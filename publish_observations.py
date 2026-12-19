"""Refresh the tracker variable from direct Amazon and JioMart checks. Never send alerts."""
import argparse
import collections
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time

import observations
import tracker


def publish(repo, raw):
    if not re.fullmatch(r'[A-Za-z0-9-]+/[A-Za-z0-9_.-]+', repo):
        raise ValueError('Expected owner/repository')
    owner = repo.split('/')[0]
    # Select an existing CLI login in isolation; never switch the active user or copy credentials.
    with tempfile.TemporaryDirectory() as directory:
        (Path(directory) / 'hosts.yml').write_text(
            f'github.com:\n    users:\n        {owner}:\n    user: {owner}\n', encoding='utf-8')
        env = {k:v for k,v in os.environ.items() if not k.startswith(('GH_', 'GITHUB_'))}
        env.update(GH_CONFIG_DIR=directory, GH_PROMPT_DISABLED='1', GH_HOST='github.com')

        def gh(*args, data=None):
            return subprocess.check_output(['gh', *args], env=env, input=data, text=True, timeout=20).strip()

        if gh('api', 'user', '--jq', '.login') != owner:
            raise RuntimeError('Repository owner login unavailable')
        gh('variable', 'set', 'TRACKER_OBSERVATIONS', '--repo', repo, data=raw)
        if gh('api', f'repos/{repo}/actions/variables/TRACKER_OBSERVATIONS', '--jq', '.value') != raw:
            raise RuntimeError('Observation readback failed')


def scan(repo):
    checked = int(time.time())
    rows = tracker.collect_all_rows(supplement_only=True)
    raw = observations.encode(rows, checked)
    if not observations.fresh(checked, int(time.time())):
        raise RuntimeError('Scan expired before publication')
    counts = collections.Counter(r['site'] for r in json.loads(raw)['rows'])
    if not counts:
        raise RuntimeError('No usable observations; previous data will expire normally')
    print('Observed:', dict(counts), 'at', checked)
    if repo:
        publish(repo, raw)
        print('Verified TRACKER_OBSERVATIONS')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo', help='Publish to owner/repository. Omit to scan without writing.')
    scan(parser.parse_args().repo)
