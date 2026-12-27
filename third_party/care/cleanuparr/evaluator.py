"""Port of Cleanuparr's FilenameEvaluator.MatchesPattern, combined for efficient batch checks.
Cleanuparr contributors, GPL v3. See LICENSE and FilenameEvaluator.cs in this directory.
Modified for Python by Books & Audio. Sort suffixes into one tuple, trim empty lines and handle '*'.
"""
from functools import lru_cache
from pathlib import Path


LISTS = ('blacklist', 'blacklist_permissive', 'whitelist', 'whitelist_with_subtitles')


@lru_cache(maxsize=4)
def _load(source):
    if source not in LISTS:
        raise ValueError('Unknown list')
    lines = Path(__file__).with_name(source).read_text(encoding='utf-8-sig').splitlines()
    exact, starts, ends, inside = set(), [], [], []
    for line in lines:
        pattern = line.strip().casefold()
        if not pattern:
            continue
        if pattern.startswith('*') and pattern.endswith('*'):
            inside.append(pattern[1:-1])
        elif pattern.startswith('*'):
            ends.append(pattern[1:])
        elif pattern.endswith('*'):
            starts.append(pattern[:-1])
        else:
            exact.add(pattern)
    return exact, tuple(starts), tuple(ends), inside


def blocked(filename, source):
    exact, starts, ends, inside = _load(source)
    if not any((exact, starts, ends, inside)):
        return False
    name = filename.casefold()
    hit = (name in exact or name.startswith(starts) or name.endswith(ends)
           or any(text in name for text in inside))
    return not hit if source.startswith('whitelist') else hit
