"""Assemble a versioned historical source tree without importing any of it."""
import argparse
import hashlib
import json
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def assemble(study, development=False):
    if study not in ('study-1', 'study-2'):
        raise ValueError(study)
    parent = Path(tempfile.mkdtemp(prefix='tara-archive-'))
    target = parent / 'tara_worklogs_duel'
    target.mkdir()
    for source in (ROOT / 'common', ROOT / study / 'src'):
        for item in source.iterdir():
            if not item.is_file() or item.suffix not in ('.py', '.json', '.md'):
                continue
            if development and item.name in ('parallel.py', 'tests_parallel.py'):
                continue
            with (target / item.name).open('xb') as out:
                out.write(item.read_bytes())
    verify(target, study, development)
    return parent


def verify(target, study, development=False):
    for config in (ROOT / study / 'configs').glob('*.json'):
        manifest = json.loads(config.read_text())
        if development and config.stem == 'full':
            continue
        raw = 'source_sha256' in manifest
        for name, expected in manifest['source_sha256' if raw else 'implementation_sha256'].items():
            path = target / name
            data = path.read_bytes() if raw else json.dumps(path.read_text(), ensure_ascii=False).encode()
            if hashlib.sha256(data).hexdigest() != expected:
                raise ValueError(f'{config.name} source mismatch for {name}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('study', choices=['study-1', 'study-2'])
    parser.add_argument('--development', action='store_true')
    args = parser.parse_args()
    print(assemble(args.study, args.development))
