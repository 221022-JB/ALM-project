"""Read-only review of a parent-bound design extension outside the repository."""
import argparse
from hashlib import sha256
import gzip
import json
from pathlib import Path

from .design import restore_overlay
from .discovery import external_report
from .full import read
from .knowledge import digest


class Review:
    def __init__(self, root: Path, revision: int, expected: str):
        self.root = external_report(root).resolve()
        self.design = self.root / 'design'
        self.head = read(self.design / f'revision-{revision:03}.json.gz')
        if digest(self.head) != expected or self.head['extension'] != revision:
            raise ValueError('unknown design head')
        self.suffix = f'-{revision:03}'
        self.parts = {}
        for key, checksum in self.head['objects'].items():
            if not key or not all(ch.isalnum() or ch in '_-' for ch in key):
                raise ValueError('invalid object name')
            value = read(self.design / (key + '.json.gz'))
            if digest(value) != checksum:
                raise ValueError('changed checkpoint: ' + key)
            self.parts[key] = value
        self.base = self.parts['baseline']
        self.index = read(self.root / 'index.json.gz')
        if (self.base['summary']['head'] != self.head['parent']
                or self.base['summary'] != self.index['summary']
                or digest(self.index) != self.head['index']):
            raise ValueError('incompatible baseline')
        with gzip.open(self.root / 'assessment-001.json.gz') as stream:
            checksum = sha256(stream.read()).hexdigest()
        user = read(self.root / 'assessment-002.json')
        if (checksum != self.head['assessment'] or checksum != user['parent']
                or digest(user) != self.head['user_delta']):
            raise ValueError('assessment changed')
        self.registry = self.part('registry')
        self.plans = self.part('transformation')
        self.resolution = self.part('resolution')
        self.rules = restore_overlay(
            {k: dict(source=v['before']) for k, v in self.base['rules'].items()},
            self.registry['overlay'])

    def part(self, key):
        return self.parts[key + self.suffix]

    def rule(self, rid: str) -> dict:
        return dict(original=self.base['rules'].get(rid),
                    physical=self.index['rules'].get(rid),
                    knowledge=self.rules[rid], design=self.plans['matrix'][rid])

    def issue(self, key: str) -> dict:
        request = self.resolution['requests'][key]
        return dict(request=request, prior=self.base['evidence'][key],
                    impacts={i: self.resolution['impacts'][i] for i in request['issues']})

    def verify(self) -> dict:
        matrix = self.plans['matrix']
        requests = self.resolution['requests']
        impacts = self.resolution['impacts']
        programs = self.plans['programs']
        if (matrix.keys() != self.rules.keys() or requests.keys() != self.base['evidence'].keys()
                or impacts.keys() != self.index['requests'].keys()
                or programs.keys() != self.base['titles'].keys()):
            raise ValueError('incomplete projection')
        for key, entry in requests.items():
            prior = self.base['evidence'][key]
            if digest(prior) != entry['original'] or set(entry['issues']) != prior['issues'].keys():
                raise ValueError('lost history: ' + key)
            for iid in entry['issues']:
                impact = impacts[iid]
                if (impact['group'] != key or impact['state'] != entry['state']
                        or digest(prior['issues'][iid]) != impact['before']
                        or not set(impact['rules']) <= matrix.keys()):
                    raise ValueError('broken impact: ' + iid)
        for name, plan in programs.items():
            for field, targets in [('rules', matrix), ('logic', self.plans['logic']),
                                   ('units', self.plans['unit_logic'])]:
                if not set(plan[field]) <= targets.keys():
                    raise ValueError('broken program: ' + name)
        return dict(programs=len(programs), rules=len(matrix), impacts=len(impacts),
                    requests=len(requests), units=len(self.plans['unit_logic']),
                    logic=len(self.plans['logic']), head=digest(self.head))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    parser.add_argument('revision', type=int)
    parser.add_argument('expected')
    mode = parser.add_mutually_exclusive_group()
    for name in ('rule', 'request', 'program', 'source'):
        mode.add_argument('--' + name)
    args = parser.parse_args()
    w = Review(args.directory, args.revision, args.expected)
    result = w.verify()
    if args.rule:
        result = w.rule(args.rule)
    if args.request:
        result = w.issue(args.request)
    if args.program:
        result = w.plans['programs'][args.program]
    if args.source:
        result = w.registry['source_impact'][args.source]
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
