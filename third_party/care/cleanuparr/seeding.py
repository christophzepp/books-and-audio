"""Python adaptation of Cleanuparr SeedingRuleEvaluator (GPLv3, see LICENSE).
Changes by Books & Audio: tri-state evaluation. Missing telemetry never implies permission.
Threshold order from SeedingRulesCleanupService.ShouldCleanDownload. Pure simulation only.
"""
import math


def number(v):
    return type(v) in (float, int) and -1e15 < v < 1e15 and math.isfinite(v)


def _values(rule, key):
    raw = rule.get(key)
    if not isinstance(raw, list) or not all(isinstance(s, str) and s.strip() for s in raw):
        raise ValueError('Unvollständige Seedregel')
    return {s.casefold() for s in raw}


def _matches(sample, rule):
    if sample['category'].casefold() not in _values(rule, 'categories'):
        return False
    unknown = False
    patterns = _values(rule, 'trackerPatterns')
    if patterns:
        if not sample.get('tracker'):
            unknown = True
        elif not sample['tracker'].casefold().endswith(tuple(patterns)):
            # An active tracker does not establish that there are no other trackers.
            if not sample.get('completeTrackers'):
                unknown = True
            else:
                return False
    any_tags, all_tags = _values(rule, 'tagsAny'), _values(rule, 'tagsAll')
    if any_tags or all_tags:
        if sample.get('tags') is None:
            unknown = True
        else:
            tags = {t.casefold() for t in sample['tags']}
            if (any_tags and any_tags.isdisjoint(tags)) or not all_tags <= tags:
                return False
    privacy = str(rule.get('privacyType')).lower()
    if privacy not in ('both', '2'):
        if type(sample.get('private')) is not bool or privacy not in ('public', 'private', '0', '1'):
            unknown = True
        elif sample['private'] != (privacy in ('private','1')):
            return False
    return None if unknown else True


def match(sample, rules):
    if any(type(r.get('priority')) is not int for r in rules):
        raise ValueError('Fehlende Priorität')
    winner = None
    for rule in sorted(rules, key=lambda x:x['priority']):
        if winner and rule['priority'] != winner['priority']:
            break
        matches = _matches(sample, rule)
        if matches is None or (matches and winner):
            raise ValueError('Regelzuordnung unklar')
        if matches:
            winner = rule
    return winner


def evaluate(sample, rule):
    ratio, seconds = sample.get('ratio'), sample.get('seconds')
    seeder, inactive = sample.get('seeders'), sample.get('inactive')
    for test in ('maxRatio','minSeedTime','maxSeedTime'):
        if not number(rule.get(test)):
            raise ValueError('Unvollständiger Grenzwert')
    for test in ('minSeeders', 'maxInactiveDays'):
        if rule.get(test) is not None and not number(rule[test]):
            raise ValueError('Unvollständiger Grenzwert')
    if (rule.get('minSeeders') or 0) > 0:
        if not number(seeder) or seeder < rule['minSeeders']:
            return 'Seeder fehlen oder unter Mindestwert'
    if rule.get('maxInactiveDays') is not None and rule['maxInactiveDays'] >= 0:
        if not number(inactive) or inactive < rule['maxInactiveDays']:
            return 'Noch aktiv oder letzte Aktivität unbekannt'
    if not number(seconds) or seconds < 0:
        return 'Seeddauer unbekannt'
    if (rule['maxRatio'] >= 0 and number(ratio) and ratio >= rule['maxRatio']
            and seconds >= 3600*rule['minSeedTime']):
        return 'Zielverhältnis und Mindestzeit erreicht'
    if 0 <= 3600*rule['maxSeedTime'] <= seconds:
        return 'Maximale Seeddauer erreicht'
    return 'Schwelle nicht nachgewiesen'
