#!/usr/bin/env python3
"""Mirror reviewed chart archives into a version-preserving HTTP Helm index."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from urllib.parse import urlsplit


def update(pages, archives, name, base_url, metadata):
    pages = Path(pages)
    if pages.is_symlink():
        raise ValueError('Pages directory must not be a symlink')
    url = urlsplit(base_url)
    if url.scheme != 'https' or not url.netloc or url.username or url.query or url.fragment:
        raise ValueError('Use an explicit public HTTPS base URL without credentials')
    if not re.fullmatch(r'[a-z0-9][a-z0-9-]*', name):
        raise ValueError('Invalid chart name')
    metadata = Path(metadata).read_bytes()
    if not re.search(rb'(?m)^repositoryID: [0-9a-f-]{36}\s*$', metadata):
        raise ValueError('Repository metadata must retain its Artifact Hub repositoryID')
    pages.mkdir(parents=True, exist_ok=True)
    index_path = pages / 'index.yaml'
    if any((pages / filename).is_symlink() for filename in ('index.yaml', 'artifacthub-repo.yml', '.nojekyll')):
        raise ValueError('Repository output files must not be symlinks')
    old = json.loads(index_path.read_text()) if index_path.exists() else {'apiVersion': 'v1', 'entries': {}}
    if old.get('apiVersion') != 'v1' or set(old.get('entries', {})) - {name}:
        raise ValueError('Unexpected existing chart repository')
    accepted = []
    with tempfile.TemporaryDirectory() as directory:
        work = Path(directory)
        for descriptor in archives:
            path, digest = descriptor.rsplit('=', 1)
            path = Path(path)
            if not re.fullmatch(r'[0-9a-f]{64}', digest) or path.suffix != '.tgz':
                raise ValueError('Archive requires PATH.tgz=SHA256')
            if path.is_symlink() or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
                raise ValueError('Archive digest mismatch or symlink')
            destination = pages / path.name
            if destination.is_symlink() or (destination.exists() and hashlib.sha256(destination.read_bytes()).hexdigest() != digest):
                raise ValueError('Existing archive must never be overwritten with different bytes')
            if (work / path.name).exists():
                raise ValueError('Duplicate archive filename')
            shutil.copyfile(path, work / path.name)
            accepted.append((path, destination, digest))
        command = ['helm', 'repo', 'index', str(work), '--json', '--url', base_url.rstrip('/')]
        if index_path.exists():
            command += ['--merge', str(index_path)]
        subprocess.run(command, check=True, capture_output=True, text=True)
        new = json.loads((work / 'index.yaml').read_text())
        if set(new['entries']) != {name}:
            raise ValueError('Archive chart name does not match this repository')
        previous = {entry['version']: entry for entry in old['entries'].get(name, [])}
        versions = {entry['version']: entry for entry in new['entries'][name]}
        if len(versions) != len(new['entries'][name]):
            raise ValueError('Duplicate chart version')
        for version, entry in previous.items():
            if version not in versions or versions[version]['digest'] != entry['digest']:
                raise ValueError('Existing chart versions and digests must be preserved')
        # Replaying an identical archive must not rewrite its metadata/timestamp.
        new['entries'][name] = [previous.get(entry['version'], entry) for entry in new['entries'][name]]
        for path, destination, _ in accepted:
            if not destination.exists():
                shutil.copyfile(path, destination)
        if old.get('entries') == new['entries'] and index_path.exists():
            body = index_path.read_bytes()
        else:
            body = (json.dumps(new, indent=2) + '\n').encode()
        index_path.write_bytes(body)
        (pages / 'artifacthub-repo.yml').write_bytes(metadata)
        (pages / '.nojekyll').touch()
    return {'name': name, 'versions': sorted(versions), 'archives': len(accepted), 'indexSHA256': hashlib.sha256(body).hexdigest()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--pages', required=True)
    parser.add_argument('--archive', action='append', required=True, help='Reviewed PATH.tgz=SHA256; repeat for all initial versions')
    parser.add_argument('--name', default='among-clusters-agent')
    parser.add_argument('--base-url', required=True)
    parser.add_argument('--metadata', default='artifacthub-repo.yml')
    args = parser.parse_args()
    print(json.dumps(update(args.pages, args.archive, args.name, args.base_url, args.metadata), indent=2))


if __name__ == '__main__':
    main()
