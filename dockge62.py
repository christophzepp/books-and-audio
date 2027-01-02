"""Read-only, optional Dockge evidence. Paths and commands cannot be supplied over IPC.

Install alongside ntfy_host35.py. The operator sets ntfy35.dockge62 to the
trusted Dockge container name locally, in addition to confirm_inventory.
Only compare names of services. Never send Compose contents, env or paths.
"""
import hashlib
import json
import os
import re

NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}")
PROJECT = re.compile(r"[a-z0-9][a-z0-9_-]{0,127}")
CID = re.compile("[0-9a-f]{64}")
FILES = ("compose.yaml", "compose.yml", "docker-compose.yaml", "docker-compose.yml")
ROOT = "/opt/stacks"
QUIET = 300

# Resolve the configured instance once, then use its exact ID for the probe.
# Project binding is checked for *every* surviving instance, including stopped
# containers, so a different project using the same name cannot vouch for it.
BIND = "\t".join(("{{.Id}}", "{{.Name}}", "{{.Config.Image}}",
                  '{{range .Mounts}}{{if eq .Destination "/opt/stacks"}}{{.Type}}:{{.Source}}{{end}}{{end}}'))
ORIGIN = "\t".join(["{{.Id}}"] + [
    '{{with .Config.Labels}}{{json (index . "com.docker.compose.project.' + key + '")}}{{end}}'
    for key in ("working_dir", "config_files")])

# Dockge already has read access to its own definitions. No shell, Compose
# execution, env expansion, interpolation, include resolution or model export.
# Keep all profiles, even disabled ones. Unknown YAML must fail closed locally.
READ = r"""
const fs = require('node:fs'), yaml = require('yaml');
const base = '/opt/stacks', project = /^[a-z0-9][a-z0-9_-]{0,127}$/,
      service = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$/;
const uid = Number(process.argv[1]), gid = Number(process.argv[2]);
const stat = p => fs.lstatSync(p, {bigint: true});
function check(ok) { if (!ok) throw new Error('incomplete'); }
function meta(s, dir) {
  check(dir ? s.isDirectory() : s.isFile() && s.nlink === 1n);
  check((s.uid === 0n || Number(s.uid) === uid) && !(s.mode & 2n));
  check(!(s.mode & 16n) || s.gid === 0n || Number(s.gid) === gid);
  return [s.dev,s.ino,s.ctimeNs,s.mtimeNs,s.size].join(':');
}
function get(path, before) {
  check(before.size > 0n && before.size <= 524288n);
  const marker = meta(before,false);
  const fd = fs.openSync(path, fs.constants.O_RDONLY|fs.constants.O_NOFOLLOW|fs.constants.O_NONBLOCK);
  try {
    check(meta(fs.fstatSync(fd,{bigint:true}),false) === marker);
    const bytes = Buffer.alloc(Number(before.size) + 1);
    check(fs.readSync(fd, bytes) === Number(before.size));
    check(meta(fs.fstatSync(fd,{bigint:true}),false) === marker);
    return new TextDecoder('utf-8',{fatal:true}).decode(bytes.subarray(0,-1));
  } finally { fs.closeSync(fd); }
}
function inspect(p) {
  const d = base+'/'+p, marker = meta(stat(d),true), entries = fs.readdirSync(d);
  const defs = entries.filter(n=>/^(?:docker-)?compose\.ya?ml$/.test(n));
  check(!entries.some(n=>/^(?:docker-)?compose\.override\.ya?ml$/i.test(n)));
  let file = '', revision = '', names = [];
  if (defs.length === 0) {
    // Decommissioned project directory. A renamed file or COMPOSE_FILE
    // indirection is ambiguous, not evidence that the project was removed.
    check(!entries.some(n=>/\.ya?ml$|^\.env$|compose/i.test(n)));
  } else {
    check(defs.length === 1);
    file = defs[0];
    const path = d+'/'+file, before = stat(path);
    revision = meta(before,false);
    const doc = yaml.parseDocument(get(path,before),{strict:true,uniqueKeys:true});
    check(!doc.errors.length && !doc.warnings.length && yaml.isMap(doc.contents));
    check(!doc.has('include') && !doc.has('<<') && (!doc.has('name') || doc.get('name') === p));
    const services = doc.get('services',true);
    check(yaml.isMap(services) && services.items.length > 0 && services.items.length <= 512);
    for (const {key, value} of services.items) {
      check(yaml.isScalar(key) && typeof key.value === 'string' && service.test(key.value));
      check(yaml.isMap(value) && (value.has('image') || value.has('build') || value.has('extends') || value.has('<<')));
      names.push(key.value);
    }
    check(meta(stat(path),false) === revision);
  }
  check(meta(stat(d),true) === marker);
  return [file,marker,revision,names.sort()];
}
const root = meta(stat(base),true), entries = fs.readdirSync(base);
check(entries.length <= 2048);
const result = Object.create(null);
for (const p of entries) {
  if (!project.test(p)) continue;
  try { result[p] = inspect(p); } catch { result[p] = null; }
}
check(meta(stat(base),true) === root);
process.stdout.write(JSON.stringify([root,result]));
"""


def _require(ok):
    if not ok:
        raise ValueError("Dockge-Bestandsnachweis unvollständig.")


def _fingerprint(*parts):
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()[:32]


def _changed(marker):
    _require(isinstance(marker, str) and re.fullmatch(r"[0-9]{1,24}(?::[0-9]{1,24}){4}", marker))
    return max(int(i) for i in marker.split(":")[2:4]) // 10**9


def inventory(rows, run, container, now):
    """Build fresh per-project attestations, never a list of mandatory services."""
    _require(isinstance(container, str) and NAME.fullmatch(container))
    dockge = rows[container]
    ident = dockge["id"]
    _require(CID.fullmatch(ident) and dockge["status"] == "running" and dockge["health"] != "unhealthy")
    info = run(["docker", "inspect", "--type", "container", "--format", BIND, ident]).strip().split("\t")
    _require(len(info) == 4 and info[:2] == [ident, "/" + container]
             and re.fullmatch(r"(?:docker\.io/)?louislam/dockge(?::[\w.-]+)?(?:@sha256:[0-9a-f]{64})?", info[2])
             and info[3] == "bind:" + ROOT)
    bound = {row["id"]: row["target"].split("/", 1) for row in rows.values() if row["target"]}
    _require(bound and len(bound) <= 1024 and all(CID.fullmatch(k) for k in bound))
    origins = run(["docker", "inspect", "--type", "container", "--format", ORIGIN, *bound], 9)
    members = {}
    pending = dict(bound)
    for line in origins.splitlines():
        cid, wd, conf = line.split("\t")
        p, service = pending.pop(cid)
        members.setdefault(p, []).append((service, cid, json.loads(wd), json.loads(conf)))
    _require(not pending)
    # A Docker group already has write privileges over Dockge and its files.
    import grp
    try:
        gid = grp.getgrnam("docker").gr_gid
    except KeyError:
        gid = -1
    text = run(["docker", "exec", ident, "node", "--max-old-space-size=96", "-e", READ,
                str(os.geteuid()), str(gid)], 12)
    root, raw = json.loads(text)
    _require(type(raw) is dict and 0 < len(raw) <= 1024)
    projects, excluded = {}, []
    for p, item in raw.items():
        _require(PROJECT.fullmatch(p))
        if item is None:
            excluded.append(p)
            continue
        file, directory, revision, names = item
        _require(type(names) is list and len(names) <= 512 and all(NAME.fullmatch(k) for k in names)
                 and sorted(set(names)) == names)
        live = members.get(p, [])
        changed = _changed(directory)
        if file:
            _require(file in FILES and names)
            changed = max(changed, _changed(revision))
            path = ROOT + "/" + p
            if any(wd != path or conf != path + "/" + file or s not in names for s, _, wd, conf in live):
                excluded.append(p)
                continue
        elif names or revision or live:
            excluded.append(p)
            continue
        projects[p] = [_fingerprint(ident, p, item, sorted(live)), changed, names]
    # The observer also checks ps before/after its original status inspection.
    # Require the same exact identities again after reading Dockge.
    _require({row["id"] for row in rows.values()} == set(run(["docker", "ps", "-aq", "--no-trunc"]).split()))
    _require(any(item[2] for item in projects.values()))
    return dict(state="ready", at=now, root=_fingerprint(ident, root), changed=_changed(root),
                projects=projects, excluded=sorted(excluded))


class Catalogue:
    """An incomplete Docker inventory or untrusted project never warrants removal."""
    def __init__(self, data, now):
        self.now = now
        self.snapshot = {}
        self.targets = {r["target"] for r in data["rows"].values() if r["target"]}
        self.live = {s.split("/", 1)[0] for s in self.targets}
        raw = data.get("dockge62")
        if not (isinstance(raw, dict) and raw.get("state") == "ready" and raw.get("at") == now):
            return
        try:
            _require(re.fullmatch("[a-f0-9]{32}", raw["root"]) and type(raw["changed"]) is int)
            projects, excluded = raw["projects"], raw["excluded"]
            _require(type(projects) is dict and projects and type(excluded) is list
                     and all(PROJECT.fullmatch(p) for p in list(projects) + excluded)
                     and not set(projects).intersection(excluded))
            for token, changed, names in projects.values():
                _require(re.fullmatch("[a-f0-9]{32}", token) and type(changed) is int
                         and type(names) is list and all(NAME.fullmatch(n) for n in names))
        except (ValueError, KeyError, TypeError):
            return
        self.snapshot = raw

    def summary(self):
        if not self.snapshot:
            return dict(state="unavailable")
        return dict(state="ready", projects=sum(bool(item[2]) for item in self.snapshot["projects"].values()),
                    excluded=len(self.snapshot["excluded"]))

    def declared(self, target):
        p, _, service = target.partition("/")
        return bool(self.snapshot and service in self.snapshot["projects"].get(p, [None, None, []])[2])

    def removal(self, old):
        p, _, service = old["target"].partition("/")
        if (not self.snapshot or not PROJECT.fullmatch(p) or not NAME.fullmatch(service)
                or not CID.fullmatch(old["id"]) or p in self.snapshot["excluded"]):
            return None
        entry = self.snapshot["projects"].get(p)
        if entry:
            token, changed, services = entry
            if service in services:
                return None
            if services:
                # A survivor bound to this exact project and Compose file must
                # corroborate the new service list. Never infer from ps alone.
                if p not in self.live:
                    return None
            elif p in self.live or not (old.get("managed62") or old.get("down") and old.get("missing")):
                return None
        else:
            # Entire directory gone: require previously witnessed membership.
            if p in self.live or not old.get("managed62"):
                return None
            token, changed = self.snapshot["root"], self.snapshot["changed"]
        if 0 < changed <= self.now - QUIET:
            return token
        return None
