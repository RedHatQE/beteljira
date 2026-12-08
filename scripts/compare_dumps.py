"""Compare betelgeuse and beteljira collection dumps for parity reporting."""
import collections
import json
import sys

DEFAULT_KEYS = {
    'title', 'description', 'caseautomation', 'casecomponent', 'caseimportance',
    'caselevel', 'caseposneg', 'parametrized', 'subtype1', 'testtype', 'upstream',
    'markers',
}


def load(path):
    return json.load(open(path))


def main():
    if len(sys.argv) < 3 or len(sys.argv[1:]) % 2:
        sys.exit(__doc__)
    for i in range(1, len(sys.argv), 2):
        name = sys.argv[i]
        betelgeuse = load(sys.argv[i])
        beteljira = load(sys.argv[i + 1])
        only_b = set(betelgeuse) - set(beteljira)
        only_j = set(beteljira) - set(betelgeuse)
        diffs = []
        for key in set(betelgeuse) & set(beteljira):
            bf, jf = betelgeuse[key], beteljira[key]
            for field in set(jf) - DEFAULT_KEYS:
                if field in bf and str(bf[field]) != str(jf[field]):
                    diffs.append((key, field))
        counts = collections.Counter(d[1] for d in diffs)
        print(f'=== {name}')
        print(f'  tests: betelgeuse={len(betelgeuse)} beteljira={len(beteljira)} '
              f'missing={len(only_b)} extra={len(only_j)} mismatched_fields={dict(counts)}')


if __name__ == '__main__':
    main()
