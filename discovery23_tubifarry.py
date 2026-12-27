"""Local audio export rules. The rule grammar uses the upstream expressions."""
import operator
import re
from third_party.discovery import tubifarry as upstream
from music_audio import Review

LOSSY = {'mp3':(64,320),'aac':(64,320),'opus':(32,510),'vorbis':(64,500),
         'mp4':(64,320),'wma':(48,320),'ogg':(64,500),'amr':(5,12)}
LOSSLESS = {'flac','alac','wav','aiff'}
SOURCE = set(LOSSY) | LOSSLESS | {'ape','ac3','eac3','midi'}
GROUPS = {'all','lossy','lossless'}
COMPARE = {':':operator.eq, '=':operator.eq, '!=':operator.ne, '<':operator.lt, '<=':operator.le,
           '>':operator.gt, '>=':operator.ge}
SAMPLE = {44100,48000,88200,96000,176400,192000}


def parse(source, target):
    if not all(isinstance(s,str) and 1<=len(s)<=80 for s in (source, target)):
        raise Review('Kurze Quell- und Zielregel eingeben')
    left = re.fullmatch(upstream.SOURCE, source.strip().lower())
    right = re.fullmatch(upstream.TARGET, target.strip().lower())
    if not left or not right or left[1] not in SOURCE | GROUPS or right[1] not in LOSSLESS | set(LOSSY):
        raise Review('Audioformat oder Schreibweise ungültig')
    if left[1] in GROUPS and left[2]:
        raise Review('Für Formatgruppen sind keine Bedingungen möglich')
    constraints = []
    for op, value in re.findall(upstream.CONDITION, left[2]):
        op = op[1:] if op.startswith(':') and len(op)>1 else op
        if not 0 < int(value) <= 1000000:
            raise Review('Ungültige Quellbedingung')
        constraints.append((op,int(value)))
    quality = int(right[2]) if right[2] else None
    sample = int(right[3]) if right[3] else None
    cbr = bool(right[4])
    if right[1] in LOSSLESS:
        if left[1] in set(LOSSY) | {'all','lossy','ac3','eac3'} or cbr:
            raise Review('Kein Hochrechnen verlustbehafteter Daten oder CBR für verlustfreie Ziele')
        if quality in SAMPLE and sample is None:
            quality,sample = None,quality
        if quality not in (None,16,24,32) or sample not in SAMPLE | {None}:
            raise Review('Bittiefe oder Abtastrate ungültig')
    else:
        low, high = LOSSY[right[1]]
        if sample or (quality is not None and not low<=quality<=high):
            raise Review('Bitrate oder Abtastrate passt nicht zum Ziel')
    return dict(codec=left[1], constraints=constraints, output=right[1],
                quality=quality, sample=sample, cbr=cbr)


def rules(raw):
    if not isinstance(raw, list) or not 1<=len(raw)<=30:
        raise Review('1 bis 30 Regeln angeben')
    seen = set()
    for pair in raw:
        if not isinstance(pair,dict) or set(pair)!={'key','value'}:
            raise Review('Regelpaar fehlt')
        rule = parse(pair['key'], pair['value'])
        key = pair['key'].lower().strip()
        if key in seen:
            raise Review('Doppelte Quelle')
        seen.add(key)
        yield rule


def test_rules(p):
    codec = p['codec'].strip().lower()
    if codec not in SOURCE or type(p['quality']) is not int or type(p['sample']) is not int:
        raise Review('Quellformat wählen')
    tag = p.get('tag','').lower().strip()
    candidates = list(rules(p['rules']))
    selected = None
    if tag=='no-conversion':
        return dict(note='Künstler-Tag verhindert Konvertierung')
    if tag:
        if tag.count('->')==1:
            selected = parse(*tag.split('->'))
        else:
            found = re.fullmatch(upstream.ARTIST_TAG, tag)
            if not found:
                raise Review('Künstler-Tag ungültig')
            selected = parse(codec,found[1]+(':'+found[2] if found[2] else ''))
    group = 'lossless' if codec in LOSSLESS | {'ape'} else 'lossy'
    for row in ([selected] if selected else []) + sorted(candidates,key=lambda x:
            3 if x['codec']=='all' else 2 if x['codec'] in GROUPS else 0 if x['constraints'] else 1):
        if row['codec'] not in (codec,group,'all'):
            continue
        if row['constraints'] and not any(COMPARE[op](p['sample'] if val>=8000 else p['quality'], val)
                                          for op,val in row['constraints']):
            continue
        return dict(note='Künstler-Tag' if row is selected else 'Passende Regel', rule=row)
    return dict(note='Keine passende Regel')


def handle(db, api, ctx, action, p):
    if action=='rules':
        return test_rules(p)
    import discovery23_export as export
    return export.handle(db, api, ctx, action, p)
