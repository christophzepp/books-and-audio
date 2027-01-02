"""Incremental, read-only Docker inventory and anonymous registry checks."""
from collections import defaultdict
import re

import hibiscus38
import releases35
from ntfy_host35 import NAME, public_image
from operations22 import digest

# Each tick checks at most one manifest (including its platform) or one stable
# version family. No credentials, image layers, Docker mutations, or tag guessing.
PLATFORM = re.compile(r"[a-z0-9][a-z0-9._-]{0,31}")
PIN = re.compile(r"sha256:[a-f0-9]{64}")
RETRY_DELAYS = (900, 1800, 3600, 7200, 14400, 21600)


def plan(rows, containers=(), *, hibiscus_reference=""):
    """Pure inventory reconciliation, also usable on a saved host snapshot.

    Different installations of the same image on the same platform share *one*
    registry observation. Each installation keeps its own comparison evidence.
    """
    if hibiscus_reference and not hibiscus38.REFERENCE.fullmatch(hibiscus_reference):
        raise ValueError("Ungültige Hibiscus-Referenz")
    names = set(containers)
    if not all(isinstance(n, str) and NAME.fullmatch(n) for n in names):
        raise ValueError("Ungültige Containerliste")
    installed = {}
    tasks = {}
    groups = defaultdict(list)
    for row in rows:
        name = row["name"]
        if not NAME.fullmatch(name):
            raise ValueError("Ungültiger Containername")
        names.add(name)
        parts = public_image(row["image"])
        known = row.get("digests", [])
        compare_only = row.get("compare_only") is True
        system, arch, variant = row["os"], row["architecture"], row.get("variant", "")
        if (not parts or parts[:2] != (row["target"], row["tag"])
                or not all(PLATFORM.fullmatch(x) for x in (system, arch, variant or "none"))
                or not isinstance(known, list) or len(known)>16
                or (not known and not (compare_only and row.get("id") and parts[1] and not parts[2]))
                or (compare_only and known)
                or not all(PIN.fullmatch(d) for d in known)
                or row.get("id") and not PIN.fullmatch(row["id"])):
            continue  # never infer registry ownership from a name alone
        target, tag, pinned = parts
        if pinned and pinned not in known:
            continue
        platform = "/".join(filter(None, (system, arch, variant)))
        spec = (target, tag or pinned, platform)
        key = digest(spec)
        ref = target + (":" + tag if tag else "") + ("@" + pinned if pinned else "")
        version = digest([target, tag]) if releases35.version_tag(tag) else ""
        reference = hibiscus_reference if target == hibiscus38.IMAGE else ""
        if reference:
            # Local proof and upstream releases must never reuse a registry result.
            key = digest(["local", reference, ref, platform])
            version = digest(["vendor", reference, ref])
        entry = dict(image=ref, platform=platform, manifest=key, version=version, compare_only=compare_only,
                     id=row.get("id", ""), digests=[pinned] if pinned else sorted(set(known)))
        if name in installed:
            if entry != installed[name]:
                raise ValueError("Widersprüchliche Containerbestände")
            continue
        installed[name] = entry
        groups[(ref, platform)].append(name)
        tasks[key] = dict(target=target, tag=tag, pin=pinned if not tag else "",
                          os=system, arch=arch, variant=variant, sample=name)
        if version:
            tasks[version] = dict(target=target, tag=tag, stable=True)
        if reference:
            entry["reference"] = reference
            tasks[key].update(reference=reference, members=groups[(ref, platform)])
            tasks[version].update(reference=reference)
    # Invalidate the local proof on replacement even midway through a scan.
    for key, task in list(tasks.items()):
        if "members" in task:
            members = sorted(task["members"])
            fresh = digest([key, [(n, installed[n]["id"], installed[n]["digests"]) for n in members]])
            tasks[fresh] = tasks.pop(key)
            for name in members:
                installed[name]["manifest"] = fresh
    return dict(installed=installed, groups=groups, tasks=tasks, unverified=sorted(names - installed.keys()))


def _event(key, title, body, kind="update"):
    return dict(id=digest(key), title=title, message=body, priority=4 if kind == "problem" else 3, kind=kind)


def receipt_target(target, tag, change, candidate, names):
    """Keep installed reference, change type and upstream candidate separate."""
    import hashlib
    if not tag or not candidate or not names or change not in ("tag", "digest"):
        return None
    key = hashlib.sha256("|".join((target,tag,change,candidate)).encode()).hexdigest()
    return {"key":key, "members":sorted(set(names))}


def _query(task, installed, prior, *, published=None):
    target, tag = task["target"], task["tag"]
    reference = task.get("reference")
    if reference:
        expected, pin = reference.split("@")
        if tag != expected:
            raise releases35.ReleaseError("Hibiscus-Version geändert. Installierte Version und Referenz prüfen.")
        if not task.get("stable"):
            if any(pin not in installed[name]["digests"] for name in task["members"]):
                raise releases35.ReleaseError("Lokaler Hibiscus-Digest fehlt oder weicht von der bestätigten Referenz ab.")
            return dict(local_verified=True), [], 0
    if task.get("stable"):
        old = prior.get("versions", {})
        versions, events, info = (hibiscus38.stable(tag, old) if reference else
                                  releases35.stable(target, tag, old, published=published))
        proof = {k: info[k] for k in ("project", "digest", "archive_sha256", "github_retry_after") if k in info}
        return dict(versions=versions, newer=info["newer"], latest=info["latest"], **proof), events, info.get("retry_after", 0)
    example = installed[task["sample"]]
    result = releases35.compare_image(
        target, tag, task["os"], task["arch"], installed_digest=",".join(example["digests"]),
        installed_id=example["id"], variant=task["variant"], pin=task["pin"], cached=prior
    )
    return {k: result[k] for k in ("digest", "platform_digest", "config_id")}, [], result.get("retry_after", 0)


def _differs(installed, remote):
    if installed.get("compare_only"):
        return installed["id"] not in {remote["config_id"], remote["digest"], remote["platform_digest"]}
    if installed["id"]:
        return installed["id"] != remote["config_id"]
    return not {remote["digest"], remote["platform_digest"]}.intersection(installed["digests"])


def _view(plan, statuses, results, remaining, pauses, now):
    rows = []
    updates = {}
    for (image, platform), group in sorted(plan["groups"].items()):
        names = sorted(group)
        item = plan["installed"][names[0]]
        key, version = item["manifest"], item["version"]
        current, stable = results.get(key, {}), results.get(version, {})
        problem = current.get("error") or stable.get("error")
        detail = []
        targets = [n for n in names if plan["installed"][n].get("compare_only")]
        if targets:
            detail.append("Vergleich per Image-ID ohne Herkunftsbeleg für " + ", ".join(targets))
        changed = []
        keys = [key] + ([version] if version else [])
        waiting = any(k in remaining for k in keys)
        retries = []
        for k in keys:
            if k in remaining:
                continue
            result = results.get(k, {})
            retry_at = _retry_at(plan["tasks"][k], result, pauses)
            if retry_at:
                retries.append(dict(check="Manifest" if k == key else "Version",
                                    failures=result.get("failures", 1), at=retry_at))
        if current.get("config_id"):
            changed = [n for n in names if _differs(plan["installed"][n], current)]
            if changed:
                detail.append("Abweichender Inhalt für " + ", ".join(changed))
            if not current.get("error") and key not in remaining and changed:
                updates.setdefault(key, ([], current["config_id"]))[0].extend(changed)
        if "@" in image:
            detail.append("Digest festgelegt")
        local = bool(item.get("reference"))
        if local:
            detail.append("Lokaler Image-Vergleich · Keine öffentliche Registry-Prüfung")
            if current.get("local_verified") and not current.get("error") and key not in remaining:
                detail.append("Installierter Digest bestätigt")
            if stable.get("archive_sha256") and not stable.get("error") and version not in remaining:
                detail.append("Anwendung beim Hersteller " + stable["latest"] + " (kein Docker-Release)")
        elif stable.get("project") and not stable.get("error") and version not in remaining:
            detail.append("GitHub-Release " + stable["latest"] + " mit GHCR-Manifest bestätigt")
        elif stable.get("newer"):
            detail.append("Neuere stabile Version " + stable["latest"])
        if current.get("error"):
            detail.append("Manifest · " + current["error"])
        if stable.get("error"):
            detail.append("Version · " + stable["error"])
        if any(u in remaining and _available(plan["tasks"][u], pauses) > now for u in keys):
            detail.append("Abfragepause der Quelle")
        state = ("Ausstehend" if waiting else "Prüffehler" if problem else
                 "Programm-Update" if local and stable.get("newer") else "Lokal geprüft" if local else
                 "Update" if changed or stable.get("newer") else "Aktuell")
        rows.append(dict(image=image, platform=platform, containers=names,
                         inactive=[n for n in names if statuses.get(n) not in (None, "running")],
                         state=state, detail=" · ".join(detail),
                         last=max(current.get("last", 0), stable.get("last", 0))))
        if retries:
            rows[-1]["retries"] = retries
    for name in plan["unverified"]:
        rows.append(dict(image="Lokal / privat / unbelegt", platform="", containers=[name],
                         inactive=[name] if statuses.get(name) not in (None, "running") else [],
                         state="Ohne Registry", detail="Keine bestätigte öffentliche Referenz.", last=0))
    return rows, updates


def _provider(task):
    if task.get("reference"):
        return hibiscus38.HOST if task.get("stable") else ""
    return task["target"].split("/")[0]


def _available(task, pauses):
    until = pauses.get(_provider(task), 0)
    if task.get("stable") and releases35.stable_project(task["target"], task["tag"]):
        until = max(until, pauses.get("github", 0))
    return until


def _retry_at(task, result, pauses):
    """Derive the next catch-up from durable evidence, including pre-62 errors."""
    if not result.get("error") or not _provider(task):
        return 0
    failures = result.get("failures", 1)
    delay = RETRY_DELAYS[min(failures, len(RETRY_DELAYS)) - 1]
    return max(result.get("last", 0) + delay, _available(task, pauses))


def step(rows, containers, old, now, cooldown, preview=False, *, local_ids=None, hibiscus_reference="",
         retry_only=False, clock=None):
    """Advance exactly one job, persisting progress and retiring obsolete jobs."""
    p = plan(rows, containers, hibiscus_reference=hibiscus_reference)
    tasks = p["tasks"]
    results = {k: v for k, v in old.get("results", {}).items() if k in tasks}
    cycle = old.get("cycle", 0)
    if old.get("recheck"):
        results = {k: dict(v, cycle=-1) if v.get("error") else v for k, v in results.items()}
    elif not old.get("more") and not preview and not retry_only:
        cycle += 1
    remaining = {k for k in tasks if results.get(k, {}).get("cycle") != cycle}
    pauses = dict(cooldown)
    events = []
    before = old.get("identities", {})
    identities = {n: digest([e["image"], e["platform"], e["id"] or e["digests"]])
                  for n, e in p["installed"].items()}
    identities.update({name: (local_ids or {}).get(name,"local") for name in p["unverified"]})
    if old and identities != before and not preview:
        for label, selection in (
            ("Neu", identities.keys() - before.keys()),
            ("Geändert", {n for n in identities.keys() & before.keys() if identities[n] != before[n]}),
            ("Entfernt", before.keys() - identities.keys()),
        ):
            if selection:
                events.append(_event([label, now, sorted(selection)], "Image-Bestand · " + label,
                                     ", ".join(sorted(selection))))
    # Oldest first, regardless of inventory order or restarts. A provider with a
    # cooldown cannot starve independent registries.
    if retry_only:
        # A new container, or the successful half of a versioned image, must
        # never turn a retry into a fleet-wide scan. Re-read shared limits now.
        eligible = [k for k, result in results.items() if k not in remaining
                    and 0 < _retry_at(tasks[k], result, pauses) <= now]
    else:
        eligible = [k for k in remaining if _available(tasks[k], pauses) <= now]
    if eligible and not preview:
        k = min(eligible, key=lambda x: (results.get(x, {}).get("last", 0), bool(tasks[x].get("stable")), x))
        task, old_result = tasks[k], results.get(k, {})
        provider = _provider(task)
        ref = task["target"] + (":" + task["tag"] if task["tag"] else "@" + task["pin"])
        check_label = "Version" if task.get("stable") else "Manifest"
        published = None
        if task.get("stable") and (project := releases35.stable_project(task["target"], task["tag"])):
            # Share only a recent successful observation in this inventory pass.
            # Scheduled GitHub watches have separate filters, pages and baselines.
            published = next((r for key, r in results.items()
                              if r.get("cycle") == cycle and not r.get("error")
                              and r.get("project") == project and tasks[key]["tag"] == task["tag"]
                              and 0 <= now - r["last"] <= 120), None)
        try:
            result, extra, delay = _query(task, p["installed"], old_result, published=published)
            github_wait = result.pop("github_retry_after", 0)
            if extra and task.get("stable") and not task.get("reference"):
                members = [name for name, row in p["installed"].items() if row["version"] == k]
                claim = receipt_target(task["target"], task["tag"], "tag", result["latest"], members)
                extra = [dict(e, drydock=claim) if e["kind"] == "update" else e for e in extra]
            events.extend(extra)
            if old_result.get("error"):
                events.append(_event([k, now, "ok"], "Image-Prüfung wieder verfügbar",
                                     ref + " · " + check_label, "recovery"))
        except releases35.ReleaseError as exc:
            delay = exc.retry_after
            provider = exc.provider or provider
            github_wait = exc.github_retry_after
            failures = old_result.get("failures", 1 if old_result.get("error") else 0) + 1
            result = dict(old_result, error=str(exc)[:180], failures=failures)
            if not old_result.get("error"):
                events.append(_event([k, now, "error"], "Image-Prüfung fehlgeschlagen",
                                     ref + " · " + check_label + " · " + result["error"], "problem"))
        # Count provider pauses from receipt even after a slow paginated poll.
        if clock:
            now = max(now, clock())
        if github_wait:
            pauses["github"] = max(pauses.get("github", 0), now + github_wait)
        if delay and provider:
            pauses[provider] = max(pauses.get(provider, 0), now + delay)
        results[k] = dict(result, cycle=cycle, last=now)
        remaining.discard(k)
    view, updates = _view(p, containers, results, remaining, pauses, now)
    for row in view:
        if row["state"]=="Ohne Registry" and row["containers"][0] in (local_ids or {}):
            row.update(detail="Lokale Image-ID wird auf Änderungen geprüft. Kein Versionsvergleich.",last=now)
    previous = old.get("updates", {})
    changes = {k: v for k, v in previous.items() if k in tasks and (k in remaining or results[k].get("error"))}
    for key, (names, config_id) in updates.items():
        names.sort()
        task = tasks[key]
        ref = task["target"] + (":" + task["tag"] if task["tag"] else "@" + task["pin"])
        stamp = digest([names, [config_id]])
        changes[key] = stamp
        if previous.get(key) != stamp and results[key].get("last") and key in old.get("results", {}):
            action = _event([ref, stamp], "Neues Container-Image · " + ref,
                            "Andere Version verfügbar für " + ", ".join(names))
            action["drydock"] = receipt_target(task["target"], task["tag"], "digest",
                                                results[key].get("digest"), names)
            events.append(action)
    inactive = sum(len(r["inactive"]) for r in view)
    errors = sum(bool(r.get("error")) for r in results.values())
    apps = sum(r["state"] == "Programm-Update" for r in view)
    summary = (f"{len(identities)} Container ({inactive} inaktiv), {len(p['groups'])} Image-/Plattformgruppen, "
               f"{len(p['unverified'])} ohne Registry · {len(tasks)-len(remaining)}/{len(tasks)} Prüfungen, "
               f"{sum(r['state'] == 'Update' for r in view)} Updates, "
               + (f"{apps} Programm-Update{'s' if apps != 1 else ''}, " if apps else "") + f"{errors} Fehler.")
    more = bool(remaining) and (not retry_only or bool(old.get("more")))
    retry_at = min((entry["at"] for row in view for entry in row.get("retries", [])), default=0)
    details = dict(inventory=view, summary=summary, more=more, registry_pauses=pauses, retry_at=retry_at)
    if pauses.get("github", 0) > cooldown.get("github", 0):
        # The controller applies a new delay from completion of the network call.
        details["github_retry_after"] = pauses["github"] - now
    if more:
        details["retry_after"] = max(0, min(_available(tasks[k], pauses) for k in remaining) - now)
    if errors and not more:
        details["partial"] = f"{errors} Image-Prüfungen nicht erfolgreich. Details im Image-Bestand."
    return dict(cycle=cycle, more=more, identities=identities, results=results, updates=changes), events, details


def poll(ops, watches, old, now, cooldown, preview=False, *, status=None, hibiscus_reference="",
         retry_only=False):
    """Read only complete Docker snapshots. A gap must never remove containers."""
    rows, statuses, local_ids = [], {}, {}
    with ops.transaction(False) as con:
        for watch in watches:
            data = ops.get("ntfy35.images." + watch["id"], {}, con)
            source = (status or {}).get(watch["id"], {})
            if data.get("disabled"):
                return old, [], dict(more=True, retry_after=60, partial="Image-Bestand am Host deaktiviert.")
            if (source.get("error") or "containers" not in data
                    or not 0 <= now - data.get("at", 0) <= max(180, watch["minutes"] * 120)):
                return old, [], dict(more=True, retry_after=60, partial="Aktueller Docker-Bestand fehlt.",
                                     summary="Letzter vollständiger Stand bleibt erhalten.")
            rows.extend(data["rows"])
            statuses.update(data["containers"])
            local_ids.update(data.get("local_ids", {}))
    if not watches:
        return old, [], dict(more=True, retry_after=60, partial="Zuerst eine Docker-Prüfung aktivieren.")
    try:
        return step(rows, statuses, old, now, cooldown, preview, local_ids=local_ids,
                    hibiscus_reference=hibiscus_reference, retry_only=retry_only, clock=ops.clock)
    except (ValueError, KeyError, TypeError):
        # Two overlapping Docker filters may briefly straddle a replacement.
        return old, [], dict(more=True, retry_after=60, partial="Docker-Bestand unvollständig oder widersprüchlich.",
                             summary="Letzter vollständiger Stand bleibt erhalten.")
