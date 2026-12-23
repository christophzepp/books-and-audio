"""Approved partition of an inbound package. No destructive changes to a registered title."""
from collections import defaultdict
from pathlib import PurePosixPath

from series22_rules import check_chapters, clean, digest, groups, render
from series_files import components, open_dir
import series_listenarr as n
import series_imports as intake


def partitions(row):
    return [dict(group, id=digest(group)) for group in groups(row.get('files', []))]


def prepare(row, cfg, payload):
    if not row.get('package') or row['id'].isdigit() or row.get('state') != 'conflict':
        raise ValueError('Ein registrierter Titel benötigt vor der Aufteilung getrennte Katalogzuordnungen.')
    decisions = payload.get('parts')
    if not isinstance(decisions, list) or not 1 < len(decisions) <= 100:
        raise ValueError('Mindestens zwei Kapitelgruppen auswählen.')
    remaining = {group['id']: group for group in partitions(row)}
    targets = defaultdict(list)
    for entry in decisions:
        if not isinstance(entry, dict) or entry.get('id') not in remaining:
            raise ValueError('Kapitel fehlen oder wurden doppelt ausgewählt.')
        group = remaining.pop(entry['id'])
        edition = clean(entry.get('edition', ''))
        season = clean(entry.get('season', ''))
        book = dict(row['book'], title=clean(entry.get('title'), required=True), format=group['format'].upper())
        override = dict(mode='assign', number=clean(entry.get('number'), required=True),
                        edition=edition, season=season)
        target = render(book, cfg, override)
        targets[str(target)].extend(group['files'])
    if remaining or len({n.identity(t) for t in targets}) != len(targets) or len(targets)<2:
        raise ValueError('Jede Gruppe genau einem Ziel zuordnen. Fassungen durch unterschiedliche Zusätze trennen.')
    leftovers = []
    for name in row['files']:
        path = PurePosixPath(name)
        if path.suffix.casefold() in intake.AUDIO:
            continue
        owners = [target for target,tracks in targets.items()
                  if any(path.parent in PurePosixPath(track).parents for track in tracks)]
        if len(owners)==1:
            targets[owners[0]].append(name)
        elif path.suffix.lower() in ('.jpg','.jpeg','.png','.webp') and payload.get('art') is True:
            for target in owners:
                targets[target].append(name)
        else:
            leftovers.append({'path':row['source']+'/'+name,'reason':'Begleitdatei ohne eindeutiges Ziel erhalten'})
    for names in targets.values():
        check_chapters({name:False for name in names}, names)
    return dict(targets=dict(targets),leftovers=leftovers,package=row['package'],done={})


def publish(root, original, files, row, archive, db, ctx):
    from series22 import get, records, save
    from series22_import import verified_copy
    from series_publication import clear_stage
    split = row['split']
    if (row['state'] != 'approved' or split['package'] != digest([row['id'],row['version'],files])
            or not ctx['maintenance']()):
        raise n.Defer('Aufteilung hat sich geändert. Neue Vorschau erforderlich.')
    reserved = set()
    for other in records(db).values():
        if other['id'] != row['id']:
            reserved.update(n.identity(other.get(k)) for k in ('target','source'))
            reserved.update(n.identity(t) for t in other.get('split',{}).get('targets',{}))
    def path(target):
        return components(str(n.exact_path(target).relative_to(n.ROOT)))
    def proof(target):
        return digest([row['id'],split['package'],target])
    # Test the entire publication before writing anything. A previous successful
    # sub-job is verified in place. Never overwrite or merge an existing folder.
    for target, names in split['targets'].items():
        if n.identity(target) in reserved:
            raise n.Defer('Ein Teilziel ist inzwischen reserviert')
        try:
            with open_dir(root, path(target)) as dst:
                if target in split['done']:
                    if digest(intake.manifest(dst)) != split['done'][target]:
                        raise n.Defer('Bestätigtes Teilziel wurde verändert')
                elif not archive.publication(proof(target)):
                    raise n.Defer('Ein Teilziel ist belegt')
        except FileNotFoundError:
            if target in split['done']:
                raise n.Defer('Bestätigtes Teilziel fehlt')
    intake.exclude_from_libraries(root)
    for target, names in split['targets'].items():
        if target in split['done']:
            continue
        if not ctx['maintenance']():
            raise n.Defer('Aufteilung wartet auf ein neues Wartungsfenster')
        part = {name:files[name] for name in names}
        if intake.selected_manifest(original,files) != files:
            raise n.Defer('Quelle seit Freigabe geändert')
        key = proof(target)
        # Independent staging isolates editions even when the producer later
        # modifies its own copy. Only a verified target can be marked complete.
        with open_dir(root,['.series-work']) as work:
            folder = 'part-' + key
            with open_dir(work,[folder],create=True) as stage:
                copied = verified_copy(original,stage,part)
                if intake.selected_manifest(original,files) != files:
                    raise n.Defer('Quelle während der Aufteilung geändert')
                if get(db, 'version', 0) != row['version'] or not ctx['maintenance']():
                    raise n.Defer('Freigabe oder Wartungsfenster vor Aufteilung geändert')
                intake.publish_files(root,key,stage,path(target),copied,whole_folder=True,archive=archive)
                with open_dir(root,path(target)) as destination:
                    verified = intake.manifest(destination)
                    if verified != copied:
                        raise n.Defer('Teilziel konnte nicht bestätigt werden')
                    split['done'][target]=digest(verified)
                    save(db,row)
            dirs={str(p) for name in copied for p in PurePosixPath(name).parents if str(p)!='.'}
            clear_stage(work,folder,copied,dirs)
    archive.mark(row['id'],'done')
    row.update(state='aligned',reason='Aufteilung bestätigt',leftovers=split['leftovers'])
    return True
