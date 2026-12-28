"""Data-only Beets field expressions. No eval, compiler, reflection or dynamic imports.

Implements Beets-Flask docs/plugins/supported-plugins.md:68 with the item and
album field contract from Beets InlinePlugin.compile_inline. The interpreter
accepts fixed AST nodes and operates on projected metadata, never model instances.
"""
import ast
from collections import OrderedDict
import functools
import math
import operator
import re
import threading

from music_audio import Review, digest

TARGETS = ("title", "artist", "album", "albumartist", "genre", "date", "discnumber", "tracknumber")
FIELDS = TARGETS + ("musicbrainz_albumid", "musicbrainz_trackid", "musicbrainz_releasetrackid",
                    "musicbrainz_albumtype", "mb_albumid", "mb_trackid", "mb_releasetrackid",
                    "albumtype", "track", "tracktotal", "disc", "disctotal", "year", "month", "day",
                    "length", "bitrate", "samplerate", "bitdepth", "channels", "format", "filesize",
                    "composer", "label", "country", "catalognum", "bpm", "comp", "artist_sort",
                    "albumartist_sort", "albumstatus", "media", "language", "isrc",
                    "artist_credit", "albumartist_credit", "grouping", "subtitle", "disctitle",
                    "lyricist", "arranger", "script", "barcode", "asin", "mb_releasegroupid",
                    "mb_artistid", "mb_albumartistid", "original_year", "original_month", "original_day")
MULTI = {"artists": "artist", "albumartists": "albumartist", "genres": "genre",
         "albumtypes": "albumtype", "artists_sort": "artist_sort", "albumartists_sort": "albumartist_sort",
         "mb_artistids": "mb_artistid", "mb_albumartistids": "mb_albumartistid"}
FIELDS += tuple(MULTI)
NUMBERS = {"track", "tracktotal", "disc", "disctotal", "year", "month", "day", "length",
           "bitrate", "samplerate", "bitdepth", "channels", "filesize", "bpm",
           "original_year", "original_month", "original_day"}
FUNCTIONS = {"len": len, "int": int, "float": float, "str": str, "abs": abs,
             "round": round, "min": min, "max": max, "sum": sum, "bool": bool,
             "sorted": sorted, "all": all, "any": any, "set": frozenset, "list": list}
COMPREHENSIONS = (ast.ListComp, ast.SetComp, ast.GeneratorExp)
SEQUENCES = (list, tuple, str, frozenset)
SORT_KEYS = {"lower": str.lower, "upper": str.upper, "casefold": str.casefold}
METHODS = {fn.__name__: fn for fn in (
    str.strip, str.lstrip, str.rstrip, str.upper, str.lower, str.casefold,
    str.title, str.capitalize, str.swapcase, str.replace, str.split, str.rsplit,
    str.join, str.removeprefix, str.removesuffix, str.startswith, str.endswith,
    str.isdigit, str.isdecimal, str.isalpha, str.isalnum, str.isspace, str.islower,
    str.isupper, str.zfill, str.ljust, str.rjust, str.find, str.rfind, str.count,
)}
COMPARE = {ast.Lt: operator.lt, ast.LtE: operator.le, ast.Gt: operator.gt,
           ast.GtE: operator.ge, ast.Eq: operator.eq, ast.NotEq: operator.ne,
           ast.Is: operator.is_, ast.IsNot: operator.is_not,
           ast.In: lambda a,b: a in b, ast.NotIn: lambda a,b: a not in b}
BINARY = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
          ast.FloorDiv: operator.floordiv, ast.Div: operator.truediv, ast.Mod: operator.mod}
UNARY = {ast.UAdd: operator.pos, ast.USub: operator.neg, ast.Not: operator.not_}
LIMIT = 2048
_projections = OrderedDict()
_projection_lock = threading.Lock()


def ensure(ok, text="Nicht unterstützter Ausdruck. Feldnamen und erlaubte Funktionen prüfen."):
    if not ok:
        raise Review(text)


def limit(value):
    if type(value) is str:
        ensure(len(value) <= LIMIT, "Zwischenergebnis zu lang")
    elif type(value) in (float, int):
        ensure(math.isfinite(value) and abs(value) <= 10**12, "Zahlenbereich überschritten")
    elif type(value) in (list, tuple, frozenset):
        ensure(len(value) <= 80 and all(type(v) in (bool, float, int, str, dict) for v in value))
    else:
        ensure(type(value) in (bool, dict, type(None)))
    return value


def binding(name, bound):
    ensure(re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_]{0,23}", name) and name not in ("db_obj", "items")
           and name not in bound, "Lokalen Variablennamen prüfen")
    return bound + (name,)


def check(node, depth=0, bound=()):
    """Validate all branches, including both sides of conditional expressions."""
    ensure(depth < 16, "Ausdruck zu tief verschachtelt")
    children = list(ast.iter_child_nodes(node))
    if isinstance(node, ast.Name):
        ensure(node.id in FIELDS or node.id in ("item", "db_obj", "items") or node.id in bound)
    elif isinstance(node, ast.Attribute):
        ensure(node.attr in FIELDS, "Nur lesbare Tagfelder verwenden")
    elif isinstance(node, COMPREHENSIONS):
        ensure(1 <= len(node.generators) <= 2)
        for loop in node.generators:
            ensure(not loop.is_async and isinstance(loop.target, ast.Name))
            check(loop.iter, depth + 1, bound)
            bound = binding(loop.target.id, bound)
            for predicate in loop.ifs:
                check(predicate, depth + 1, bound)
        check(node.elt, depth + 1, bound)
        return
    elif isinstance(node, ast.Constant):
        ensure(type(node.value) in (str, bool, int, float, type(None)))
        limit(node.value)
    elif isinstance(node, ast.Subscript):
        if isinstance(node.slice, ast.Constant) and type(node.slice.value) is str:
            ensure(node.slice.value in FIELDS)
    elif isinstance(node, ast.Compare):
        for op, right in zip(node.ops, node.comparators):
            if isinstance(op, (ast.Is, ast.IsNot)):
                ensure(isinstance(right, ast.Constant) and type(right.value) in (bool, type(None)))
    elif isinstance(node, ast.Call):
        ensure(len(node.args) <= 8)
        children = list(node.args)
        if isinstance(node.func, ast.Name):
            ensure(node.func.id in FUNCTIONS)
            allowed = {"sorted": ("key", "reverse"), "min": ("key", "default"),
                       "max": ("key", "default"), "sum": ("start",)}.get(node.func.id, ())
            ensure(len({kw.arg for kw in node.keywords}) == len(node.keywords))
            for kw in node.keywords:
                ensure(kw.arg in allowed)
                value = kw.value
                if kw.arg != "key":
                    children.append(value)
                elif isinstance(value, ast.Attribute):
                    ensure(isinstance(value.value, ast.Name) and value.value.id == "str"
                           and value.attr in SORT_KEYS)
                else:
                    ensure(isinstance(value, ast.Lambda))
                    a = value.args
                    ensure(len(a.args) == 1 and not (a.defaults or a.kwarg or a.vararg
                           or a.kwonlyargs or a.posonlyargs))
                    check(value.body, depth + 1, binding(a.args[0].arg, bound))
        else:
            ensure(not node.keywords and isinstance(node.func, ast.Attribute))
            if node.func.attr == "get":
                ensure(1 <= len(node.args) <= 2 and isinstance(node.args[0], ast.Constant)
                       and node.args[0].value in FIELDS)
            else:
                ensure(node.func.attr in METHODS)
            children.append(node.func.value)
    elif isinstance(node, ast.FormattedValue):
        ensure(node.conversion in (-1, 115))
        if node.format_spec:
            parts = node.format_spec.values
            ensure(len(parts) == 1 and isinstance(parts[0], ast.Constant)
                   and re.fullmatch(r"[<>^]?[0-9]{0,2}(?:\.[0-9])?[dsf]?", parts[0].value),
                   "Nur feste kurze Text- oder Zahlenformate verwenden")
    elif isinstance(node, ast.Slice):
        for part in (node.lower, node.upper, node.step):
            if isinstance(part, ast.Constant):
                ensure(type(part.value) is int and abs(part.value) <= 500, "Ungültiger Textausschnitt")
    else:
        ensure(type(node) in (
            ast.IfExp, ast.Load, ast.Compare, ast.And, ast.Or, ast.BoolOp, ast.BinOp,
            ast.UnaryOp, ast.Subscript, ast.List, ast.Tuple, ast.Set, ast.JoinedStr,
            *COMPARE, *BINARY, *UNARY))
    for child in children:
        check(child, depth + 1, bound)


@functools.lru_cache(maxsize=64)
def parse(text):
    ensure(0 < len(text) <= 512 and text.isprintable(), "Ausdruck mit 1 bis 512 Zeichen eingeben")
    try:
        tree = ast.parse(text.strip(), mode="eval").body
        ensure(sum(1 for _ in ast.walk(tree)) <= 100, "Ausdruck zu umfangreich")
        check(tree)
        return tree
    except (SyntaxError, RecursionError, OverflowError):
        raise Review("Syntax des Ausdrucks prüfen") from None


def scalar(value):
    ensure(type(value) in (int, float, str, bool, type(None)))
    return value


def method(name, value, args):
    ensure(type(value) is str)
    if name in ("zfill", "ljust", "rjust"):
        ensure(args and type(args[0]) is int and 0 <= args[0] <= 500, "Feldbreite 0 bis 500 wählen")
    if name == "join":
        ensure(len(args) == 1 and type(args[0]) in (tuple, list, str))
        seq = args[0]
        ensure(len(seq) <= 80 and all(type(s) is str for s in seq)
               and sum(map(len, seq)) + max(0, len(seq)-1)*len(value) <= LIMIT)
    if name == "replace":
        ensure(len(args) in (2, 3) and type(args[0]) is str and type(args[1]) is str)
        n = value.count(args[0])
        if len(args) == 3 and args[2] >= 0:
            n = min(n, args[2])
        ensure(len(value) + (len(args[1])-len(args[0]))*n <= LIMIT)
    return METHODS[name](value, *args)


def evaluate(text, data, items=(), *, condition=False, budget=None):
    """No executable Python objects enter the data namespace."""
    env = {}
    steps = 6000

    def visit(node):
        nonlocal steps
        steps -= 1
        ensure(steps >= 0, "Ausdruck zu aufwendig")
        if budget is not None:
            budget[0] -= 1
            ensure(budget[0] >= 0, "Regeln zu aufwendig. Weniger Titel oder einfachere Ausdrücke wählen.")
        return limit(dispatch(node))

    def sequence(seq):
        ensure(type(seq) in SEQUENCES and len(seq) <= 80, "Höchstens 80 Elemente auswerten")
        # A proposal can be confirmed in a different worker with a different
        # hash seed. Stable iteration keeps equal sort keys reproducible.
        if type(seq) is frozenset:
            return sorted(seq, key=lambda x: (type(x).__name__, x))
        return seq

    def iterate(node, index=0):
        if index == len(node.generators):
            yield visit(node.elt)
            return
        loop = node.generators[index]
        name = loop.target.id
        for element in sequence(visit(loop.iter)):
            env[name] = element
            try:
                if all(visit(pred) for pred in loop.ifs):
                    yield from iterate(node, index + 1)
            finally:
                del env[name]

    def sort_key(key):
        if isinstance(key, ast.Attribute):
            return SORT_KEYS[key.attr]
        name = key.args.args[0].arg

        def project(element):
            env[name] = element
            try:
                return visit(key.body)
            finally:
                del env[name]
        return project

    def dispatch(node):
        if isinstance(node, ast.Name):
            if node.id in env:
                return env[node.id]
            if node.id == "items":
                return items
            if node.id in ("item", "db_obj"):
                return data
            return data.get(node.id, 0 if node.id in NUMBERS else "")
        if isinstance(node, ast.Attribute):
            obj = visit(node.value)
            ensure(type(obj) is dict and node.attr in FIELDS)
            return obj[node.attr]
        if isinstance(node, COMPREHENSIONS):
            results = []
            for entry in iterate(node):
                ensure(len(results) < 80, "Höchstens 80 Ergebnisse je Liste")
                results.append(entry)
            return frozenset(results) if isinstance(node, ast.SetComp) else results
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, ast.JoinedStr):
            return "".join(visit(x) for x in node.values)
        if isinstance(node, ast.FormattedValue):
            value = scalar(visit(node.value))
            spec = visit(node.format_spec) if node.format_spec else ""
            return format(str(value) if node.conversion == 115 else value, spec)
        if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
            values = [scalar(visit(s)) for s in node.elts]
            if isinstance(node, ast.Set):
                return frozenset(values)
            return tuple(values) if isinstance(node, ast.Tuple) else values
        if isinstance(node, ast.IfExp):
            return visit(node.body if visit(node.test) else node.orelse)
        if isinstance(node, ast.Compare):
            left = visit(node.left)
            for op, child in zip(node.ops, node.comparators):
                right = visit(child)
                if not COMPARE[type(op)](left, right):
                    return False
                left = right
            return True
        if isinstance(node, ast.BoolOp):
            for part in node.values:
                result = visit(part)
                if bool(result) == isinstance(node.op, ast.Or):
                    return result
            return result
        if isinstance(node, ast.UnaryOp):
            return UNARY[type(node.op)](visit(node.operand))
        if isinstance(node, ast.BinOp):
            a, b = visit(node.left), visit(node.right)
            if isinstance(node.op, ast.Add) and type(a) is str and type(b) is str:
                return a + b
            if isinstance(node.op, ast.Mult) and str in (type(a), type(b)):
                text, count = (a,b) if type(a) is str else (b,a)
                ensure(type(count) is int and 0 <= count <= 500 and len(text)*count <= LIMIT)
                return text * count
            ensure(type(a) in (float, int) and type(b) in (float, int))
            return BINARY[type(node.op)](a, b)
        if isinstance(node, ast.Subscript):
            subject = visit(node.value)
            sl = node.slice
            if isinstance(sl, ast.Slice):
                parts = [visit(x) if x else None for x in (sl.lower, sl.upper, sl.step)]
                ensure(all(x is None or type(x) is int and abs(x) <= 500 for x in parts))
                return subject[slice(*parts)]
            key = visit(sl)
            ensure(type(key) is int or type(subject) is dict and key in FIELDS)
            return subject[key]
        if isinstance(node, ast.Call):
            if (isinstance(node.func, ast.Name) and node.func.id in ("any", "all")
                    and len(node.args) == 1 and isinstance(node.args[0], ast.GeneratorExp)):
                return FUNCTIONS[node.func.id](iterate(node.args[0]))
            args = [visit(arg) for arg in node.args]
            if isinstance(node.func, ast.Attribute):
                if node.func.attr == "get":
                    subject = visit(node.func.value)
                    ensure(type(subject) is dict)
                    return subject.get(*args)
                return method(node.func.attr, visit(node.func.value), args)
            name = node.func.id
            kwargs = {kw.arg: sort_key(kw.value) if kw.arg == "key" else visit(kw.value)
                      for kw in node.keywords}
            ensure(type(kwargs.get("reverse", False)) is bool)
            if name in ("set", "sorted", "list", "all", "any", "sum") or (
                    name in ("min", "max") and len(args) == 1):
                if args:
                    args[0] = sequence(args[0])
                if name == "sum":
                    ensure(all(type(v) in (int, float, bool) for v in args[0]))
                    ensure(type(args[1] if len(args) > 1 else kwargs.get("start", 0)) in (int, float))
            if name in ("str", "int", "float", "abs", "bool", "len"):
                ensure(len(args) == 1)
                if name == "str":
                    scalar(args[0])
            if name == "round":
                ensure(len(args) in (1, 2) and (len(args) == 1 or abs(args[1]) <= 12))
            return FUNCTIONS[name](*args, **kwargs)
        raise Review("Nicht unterstützte Vorlage")
    try:
        result = visit(parse(text))
        if condition:
            return bool(result)
        value = str(scalar(result)) if result is not None else ""
        ensure(len(value) <= 500 and (not value or value.isprintable()), "Ergebnis muss als Tag speicherbar sein")
        return value
    except Review:
        raise
    except (ArithmeticError, KeyError, IndexError, ValueError, TypeError, RecursionError):
        raise Review("Feldwert, Zahl, Format oder Ausschnitt prüfen") from None


def projected(values, entry=None):
    """Use Beets field names for catalog records, and normalize EasyTag input names."""
    entry = entry or {}
    proof = entry.get("proof", {})
    tags = {k: values.get(k, 0 if k in NUMBERS else "") for k in FIELDS if k not in MULTI}

    def num(raw, pos=0, sep="/"):
        parts = str(raw or "").split(sep)
        return int(parts[pos]) if pos < len(parts) and re.fullmatch(r"[0-9]{1,6}", parts[pos]) else 0
    for name in ("disc", "track"):
        if tags[name + "number"]:
            tags[name] = num(tags[name + "number"])
            tags[name + "total"] = num(tags[name + "number"], 1) or tags[name + "total"]
        elif tags[name]:
            tags[name + "number"] = str(tags[name])
    for i, name in enumerate(("year", "month", "day")):
        tags[name] = num(tags["date"], i, "-") or tags[name]
        tags["original_" + name] = num(values.get("originaldate"), i, "-") or tags["original_" + name]
    if not tags["date"] and tags["year"]:
        tags["date"] = str(tags["year"])
    for short, key in (("mb_trackid", "trackid"), ("mb_albumid", "albumid"),
                       ("mb_releasetrackid", "releasetrackid"), ("albumtype", "albumtype")):
        long = "musicbrainz_" + key
        tags[short] = tags[long] = tags[long] or tags[short] or ""
    if entry:
        length = proof.get("samples", 0) / (proof.get("rate") or 1)
        tags.update(length=length, filesize=entry.get("size", 0),
                    bitrate=int(entry.get("size", 0)*8/length) if length else 0,
                    samplerate=proof.get("rate", 0), bitdepth=proof.get("bits", 0),
                    channels=proof.get("channels", 0), format=entry["ext"][1:].upper())
    for key in NUMBERS:
        if type(tags[key]) not in (int, float):
            tags[key] = num(tags[key])
    out = {k: v if type(v) in (str, int, float, bool) else "" for k, v in tags.items()}
    out["comp"] = str(out["comp"]).lower() in ("1", "true", "yes")
    for plural, single in MULTI.items():
        raw = values.get(plural) or values.get(single) or out[single]
        if type(raw) not in (tuple, list):
            raw = [raw]
        out[plural] = [v[:500] for v in raw[:80] if type(v) is str and v]
        if out[plural] and not out[single]:
            out[single] = out[plural][0]
    return out


def validate(rules):
    ensure(type(rules) is list and len(rules) <= 8, "Bis zu acht Vorlagen wählen")
    for rule in rules:
        ensure(type(rule) is dict and set(rule) - {"scope"} == {"field", "when", "value"}
               and rule.get("scope", "item") in ("item", "album")
               and rule["field"] in TARGETS and type(rule["when"]) is str and type(rule["value"]) is str,
               "Ziel, Bedingung und Vorlage prüfen")
        if rule["when"]:
            parse(rule["when"])
        parse(rule["value"])
    return rules


def fields(db, ctx, c, params):
    import care25_library as lib

    slot = lib.STORE + ".inline32." + lib.scope(c)
    saved = db.get(slot, {})
    if params is not None:
        ensure(params.get("confirm") is True and params.get("revision") == digest([slot,saved]),
               "Vorlagen neu laden und Änderung bestätigen")
        name = params.get("name")
        ensure(type(name) is str and re.fullmatch(r"[\w -]{1,48}", name) and name.strip()
               and name not in ("__proto__", "constructor", "prototype"), "Vorlagenname prüfen")
        if params.get("remove") is True:
            ensure(name in saved, "Vorlage nicht gefunden")
            del saved[name]
        else:
            saved[name] = validate(params.get("rules"))
            ensure(saved[name] and len(saved) <= 24, "1 bis 24 Vorlagen mit Regeln speichern")
        db.put(slot, saved)
    return dict(presets=saved, revision=digest([slot,saved]), fields=FIELDS, targets=TARGETS,
                methods=sorted(METHODS), functions=sorted(FUNCTIONS),
                scopes=["item", "album"], multi=sorted(MULTI))


def metadata(entry):
    """Include writable fields that the compact audio proof does not store."""
    import mutagen
    import care24_media

    tags = dict(entry["proof"]["tags"])
    if entry["ext"] in (".flac", ".mp3"):
        with care24_media.audio(entry) as (source, identity):
            cache_key = identity, entry["hash"], digest(tags)
            with _projection_lock:
                cached = _projections.get(cache_key)
                if cached is not None:
                    _projections.move_to_end(cache_key)
            if cached is not None:
                ensure(care24_media.stamp(source.fileno()) == identity, "Arbeitskopie geändert")
                return dict(cached)
            probe = mutagen.File(source, easy=True)
            ensure(probe is not None, "Metadaten nicht verfügbar")
            for name in (*FIELDS, "originaldate"):
                values = probe.get(name, [])
                if name in MULTI:
                    values = values or probe.get(MULTI[name], [])
                    if values:
                        ensure(len(values) <= 80 and all(len(str(v)) <= 500 for v in values),
                               "Mehrfachfeld zu lang. Höchstens 80 Werte mit je 500 Zeichen verwenden.")
                        tags[name] = tuple(str(v) for v in values)
                    continue
                if values and not tags.get(name):
                    tags[name] = str(values[0])[:501]
            for key, raw in (("comp", "compilation"), ("artist_sort", "artistsort"),
                             ("albumartist_sort", "albumartistsort"), ("catalognum", "catalognumber"),
                             ("mb_artistid", "musicbrainz_artistid"),
                             ("mb_albumartistid", "musicbrainz_albumartistid"),
                             ("mb_releasegroupid", "musicbrainz_releasegroupid")):
                values = probe.get(raw, [])
                if values and not tags.get(key):
                    tags[key] = str(values[0])[:500]
            ensure(care24_media.stamp(source.fileno()) == identity, "Arbeitskopie geändert")
            # Keep one full selection in memory, never the file, cover or open handle.
            if sum(len(s) for value in tags.values()
                   for s in (value if type(value) is tuple else (str(value),))) <= 8192:
                with _projection_lock:
                    _projections[cache_key] = dict(tags)
                    while len(_projections) > 80:
                        _projections.popitem(last=False)
    return tags


def original(entry, record, source=None):
    source = metadata(entry) if source is None else source
    fields = source | record
    for plural, single in MULTI.items():
        if single in record and record[single] != source.get(single):
            fields.pop(plural, None)
    return projected(fields, entry)


def album_snapshot(items):
    """Only expose shared album values. Never pick an arbitrary track's metadata."""
    ensure(0 < len(items) <= 80, "1 bis 80 Aufnahmen eines Albums auswählen")
    for field in ("album", "albumartist", "mb_albumid"):
        ensure(len({row[field].strip().casefold() for row in items if row[field]}) <= 1,
               "Für eine Albumregel nur eine Ausgabe auswählen")
    first = items[0]
    ensure(all(item["album"] for item in items) or all(item["mb_albumid"] for item in items),
           "Für Albumregeln fehlen gemeinsame Albumdaten")
    shared = {k: first[k] for k in FIELDS if all(item[k] == first[k] for item in items)}
    return projected(shared)


def values(rows, opts, changes, *, live=False, before=None):
    """Use one immutable item snapshot for all rules. Zeroing remains last."""
    import care25_tags as tags

    if live:
        ensure(not opts.get("expression", "").startswith("@"),
               "Lokale Hostvorlagen nur über die manuelle Importvorschau prüfen")
    rules = opts.get("rules32", [])
    validate(rules)
    ensure(all(type(data) is dict for data in changes.values()), "Änderungen pro Titel prüfen")
    for data in changes.values():
        tags.safe_tags(data)
    extra = {"date", "musicbrainz_albumtype"}
    read_all = (rules or opts["albumtype"] or opts["expression"] or opts["scrub"]
                or extra.intersection(opts["zero"]))
    source = [metadata(row) if read_all or extra.intersection(changes.get(row["id"], {}))
              else row["proof"]["tags"] for row in rows]
    if before is not None:
        before.extend(source)
    base = [tags.tags(dict(row, proof=dict(row["proof"], tags=raw)),
                      dict(opts, zero=[]), changes.get(row["id"]))
            for row, raw in zip(rows, source, strict=True)]
    items = ([original(entry, record, raw) for entry, record, raw in zip(rows, base, source, strict=True)]
             if rules else base)
    # 80 selected tracks times eight rules with conditions can otherwise multiply
    # the per-expression allowance into several million interpreter operations.
    budget = [300000]

    def apply_rule(rule, subject):
        if rule["when"] and not evaluate(rule["when"], subject, items, condition=True, budget=budget):
            return None
        return evaluate(rule["value"], subject, items, budget=budget)

    album = None
    album_values = {}
    for index, rule in enumerate(rules):
        if rule.get("scope") == "album":
            album = album or album_snapshot(items)
            album_values[index] = apply_rule(rule, album)
    result = []
    for item, record in zip(items, base):
        out = dict(record)
        for index, rule in enumerate(rules):
            value = album_values[index] if index in album_values else apply_rule(rule, item)
            if value is not None:
                out[rule["field"]] = value
        out.update({k: "" for k in opts["zero"]})
        result.append(tags.safe_tags(out))
    tags.validate_plan(source, result)
    return result


def preview(db, p):
    import care25_library as lib
    import care25_tags as tags
    rows = lib.entries(db, p)
    opts = tags.validate(p.get("actions", tags.ACTIONS))
    changes = p.get("changes", {})
    ensure(type(changes) is dict and set(changes) <= set(p["ids"]), "Änderungen zuordnen")
    before = []
    results = values(rows, opts, changes, live=True, before=before)
    data = []
    for row, old, output in zip(rows, before, results, strict=True):
        diff = {k: [old.get(k, ""), output[k]] for k in tags.FIELDS
                if k in output and output[k] != old.get(k, "")}
        data.append(dict(id=row["id"], name=row["name"], diff=diff))
    return dict(rows=data, changed=sum(bool(x["diff"]) for x in data))

