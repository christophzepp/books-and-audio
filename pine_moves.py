"""Rebind changed PinePods enclosures using an account-scoped, read-only host proof.

No requests to arbitrary feed/media hosts. Only addresses in the personal native
catalog are eligible. The host sees digests and integer IDs. All actual progress
changes still go through the ordinary compare-and-swap and transfer journals.
"""
import json
import os
from collections import Counter

import pine_identity_alias as alias
from pinepods_client import RequestError
from podcast_review import PREFIX, check_pending
from podcast_status_sync import StatusCoordinator, state_key, version_receipt
from podcast_sync import encode, fingerprint, guard, same
from podcast_variant_proof import native_binding
from tracking_alias import read_json

REQUEST = '_pine_move_request:'
MOVE = '_pine_move:'
AUDIT = '_pine_move_audit:'
MISSING = {'episode_missing', 'episode_identity_unresolved', 'media_identity_mismatch'}
MAX_AGE = 3600


def enabled():
    return os.environ.get('BA_AUTO_PODCAST_ADDRESS') == '1'


class Refused(ValueError):
    pass


def require(condition):
    if not condition:
        raise Refused('Die geänderte Audio-Adresse ist noch nicht eindeutig bestätigt.')


def history(mapping, actions):
    return alias.source_history_evidence(mapping, actions)


def check_retired(bridge, mapping, actions, target):
    """Changes to ANY retired receipt, including resets, suspend the new route."""
    pin = bridge.load(MOVE + mapping['id'])
    if not pin:
        return
    require(pin['source'] == fingerprint([mapping['feed_url'], mapping['enclosure_url'], mapping['abs_guid']])
            and pin['target'] == fingerprint([target['feed_url'], target['enclosure_url']]))
    for old in pin['retired']:
        require(history(old, actions) == old['actions'])


def position_binding(mapping, account, target, record, snapshot):
    signature = [target['feed_url'], target['enclosure_url'], mapping['duration'], account]
    if record:
        signature.append(alias.fingerprint(record))
    pine = fingerprint(signature)
    return dict(pinepods=dict(position=snapshot['position'], status=snapshot['status'],
                             missing=snapshot['missing'], fingerprint=pine),
                gpodder=dict(position=snapshot['gpodder_position'], status=snapshot['gpodder_status'],
                             missing=snapshot['gpodder_missing'], fingerprint=fingerprint([pine, 'gpodder'])))


def new_alias(m, n, target, source_actions, previous, proof, observed):
    source = {k: m[k] for k in ('podcast_id','episode_id','abs_library','feed_url','enclosure_url','duration')}
    source.update(mapping_fingerprint=m['fingerprint'], jellyfin_fingerprint=m['jf']['fingerprint'], guid=m['abs_guid'])
    dest = dict(target, guid=m['abs_guid'], duration=n['duration'], user_id=n['user_id'],
                podcast_id=n['podcast_id'], episode_id=n['episode_id'])
    evidence = dict(method='personal_native_database_guid', observed_at=observed,
                    source_report_sha256=fingerprint(source), native_report_sha256=fingerprint(proof),
                    bindings_sha256=alias.binding_evidence_fingerprint(source, dest, n['account'], source_actions))
    record = dict(schema=1, kind='pine_episode_alias', enabled=True, revision=previous.get('revision',0)+1,
                  mapping_id=m['id'], source=source, target=dest, account=n['account'],
                  source_history=source_actions, evidence=evidence, evidence_sha256=alias.fingerprint(evidence))
    alias.resolve_alias(record, m, abs_guid=m['abs_guid'], account=n['account'], native=n)
    return record


def decision(states, old, baseline, *, status_only, primary):
    """Return a proven goal or None for agreement. Absence can never request a reset."""
    local, jf, native, receipt = (states[k] for k in ('abs','jf','pinepods','gpodder'))
    agrees = (lambda x,y: x['status']==y['status']) if status_only else same
    require(same(local,jf))
    for peer in ('abs','jf','pinepods'):
        prior = baseline.get(peer) or {}
        if prior.get('status') in ('finished','in_progress') and not prior.get('missing'):
            require(not states[peer].get('missing'))
    if old and not old['missing']:
        require(old['status'] == native['status'] or old['status'] == local['status'])
        if old['status'] == 'in_progress' and not status_only:
            require(any(s['status']=='in_progress' and abs(s['position']-old['raw_position']) <= 1
                        for s in (local,native)))
    if not receipt['missing']:
        require(agrees(receipt,native))
    if not agrees(local,native):
        # A new positive primary action may have arrived after the address
        # changed. Do not silently override an independent local edit.
        require(primary=='pinepods' and native['status']!='not_started' and not native['missing']
                and all(k in baseline and same(baseline[k],states[k]) for k in ('abs','jf')))
    if agrees(local,native) and agrees(receipt,native):
        return None
    require(native['status']!='not_started' and not native['missing'])
    if status_only:
        require(native['status']=='finished')  # no invented seconds on a different cut
    return dict(status=native['status'],position=native['position'])


class Moves:
    def __init__(self, c, mappings):
        self.c, self.b, self.mappings = c, c.b, mappings
        self.guids = Counter((m.get('feed_url'),m.get('abs_guid')) for m in mappings
                             if isinstance(m.get('abs_guid'), str))
        self.queued = {key[len(REQUEST):]:json.loads(data) for key,data in self.b.db.execute(
            "SELECT id,value FROM state WHERE id GLOB '_pine_move_request:*'")}
        self.path = os.environ.get('BA_PINE_MOVE_PROOF','/tracking-proof/pine-moves.json')
        self.proof = read_json(self.path,2*1024*1024) if self.queued else {}
        self.feeds = None
        self.catalogs = {}

    def evidence(self, key, *, fresh=False):
        req = self.queued.get(key)
        if not req or not self.proof:
            return None
        data = read_json(self.path,2*1024*1024) if fresh else self.proof
        seen = data.get('observed_at')
        if (data.get('schema') != 1 or data.get('scope') != req.get('scope')
                or type(seen) is not int or not 0 <= self.b.clock()-seen <= MAX_AGE
                or not isinstance(data.get('rows'),dict)):
            return None
        row = data['rows'].get(fingerprint(req))
        if (not isinstance(row,dict) or row.get('guid')!=req['guid']
                or type(row.get('episode_id')) is not int or row['episode_id']<=0
                or req['episode_id'] not in (None,row['episode_id'])):
            return None
        return row

    def request(self,m):
        c, b, key = self.c, self.b, m['id']
        check_pending(b,key)
        account = c.pine.identity
        alias.account_identity(account)
        require(not m.get('_pine_unavailable') and c.accounts == b.load('_podcast_accounts'))
        feed = alias.url(m['feed_url'])
        guid = alias.text(m.get('abs_guid'))
        require(guid.strip() == guid and self.guids[feed,guid]==1)
        core, status = b.load(key), b.load(state_key(key))
        require(not any(core.get(x) for x in ('pending','manual_choice','candidate'))
                and not any(status.get(x) for x in ('pending','candidate','reviewed_source')))
        identity = fingerprint([m['fingerprint'],m['jf']['fingerprint']])
        require(not set(core)-{'last_error'} or core.get('mapping') == identity)
        raw = core.get('pine_raw') or (status.get('raw') or {}).get('pinepods') or {}
        uid, eid = account['native_user_id'], raw.get('native_episode_id')
        if raw or status or core.get('pine_enrolled') or key in c.history:
            require(raw.get('native_user_id')==uid and alias.positive_id(eid))
        if self.feeds is None:
            from rpodder_catalog27 import _feeds
            self.feeds = list(_feeds(c.pine,uid).values())
        shows = [i for i,f in self.feeds if f==feed]
        require(len(shows)==1)
        return dict(schema=1,scope=fingerprint([account['base_url'].rstrip('/'),account['username']]),
                    user_id=uid,podcast_id=shows[0],episode_id=eid,feed=fingerprint(feed),guid=fingerprint(guid))

    def schedule(self, m, reason):
        if reason not in MISSING:
            return
        try:
            request = self.request(m)
        except (ValueError,TypeError,KeyError,RuntimeError,RequestError):
            return
        if request != self.queued.get(m['id']):
            self.b.save(REQUEST+m['id'],request)

    def discard(self,key):
        if key in self.queued:
            with self.b.db:
                if self.b.load(REQUEST+key) == self.queued[key]:
                    self.b.db.execute('DELETE FROM state WHERE id IN (?,?)',(REQUEST+key,'_pine_move_wait:'+key))

    def previous(self,m,req,core,status,note,record,cache):
        active = m
        if record:
            require(not status and not note and self.c.alias_record(dict(m))==record)
            active = record['target']
            require(active['episode_id']==req['episode_id'] and active['podcast_id']==req['podcast_id'])
        if status:
            require(status.get('binding') and status.get('enrolled') and not core.get('pine_raw'))
            if note:
                require(note['binding']==status['binding'] and note['version']==status['version'])
            active = note.get('route') or note.get('native_identity') or (cache.get('binding') or {}).get('native')
            require(active and active['native_episode_id']==req['episode_id']
                    and active['native_user_id']==req['user_id'] and active['native_podcast_id']==req['podcast_id'])
            native = note.get('native_identity') or active
            require(native.get('abs_guid',m['abs_guid'])==m['abs_guid']
                    and native.get('account',self.c.pine.identity)==self.c.pine.identity)
        else:
            require(not note)
            if core.get('pine_raw'):
                old = position_binding(m,self.c.pine.identity,active,record,core['pine_raw'])
                require(all(core['baseline'][k]['fingerprint']==old[k]['fingerprint'] for k in old))
        require(active['feed_url']==m['feed_url'])
        return dict(feed_url=active['feed_url'],enclosure_url=active['enclosure_url'])

    def check_claims(self,keys,eid):
        # Also protect mappings whose files have left the rotating library.
        for other,value in self.b.db.execute("SELECT id,value FROM state WHERE id GLOB '_podcast:*' OR id GLOB '_podcast_status:*' OR id GLOB '_pine_alias:*' OR id GLOB '_pine_transition:*'"):
            if other in keys:continue
            row=json.loads(value)
            peer=row.get('pine_raw') or (row.get('raw') or {}).get('pinepods') or row.get('route') or {}
            require(peer.get('native_episode_id')!=eid and (row.get('target') or {}).get('episode_id')!=eid)

    def resolve(self,m):
        """Called only by the applying worker, inside the ordinary file-check budget."""
        from episode_editor import check_route_available, route_proof
        from podcast_variant_proof import current_media_guard
        key, b, c = m['id'], self.b, self.c
        evidence = self.evidence(key)
        if not evidence:
            return False
        from structural_conflicts import pending_edit
        if pending_edit(b,key,b.load(key),b.load(state_key(key))):
            return False  # recovery or explicit user decisions always take precedence
        from podcast_media_queue import CURRENT, FileCheckScheduled, require_file_check
        wait_id = '_pine_move_wait:' + key
        waiting = dict(proof=evidence, mapping=m['fingerprint'], jf=m['jf']['fingerprint'])
        if CURRENT.get() and b.load(wait_id)==waiting:
            require_file_check(b,m)
        guard(b)
        c.account_guard(False)
        req = self.request(m)
        if req != self.queued[key]:
            self.discard(key)
            return False
        keys = [key,state_key(key),PREFIX+key,alias.state_key(key),'_pine_variant_proof:'+key,MOVE+key,REQUEST+key]
        saved = [b.load(k) for k in keys]
        core, status, note, record, cache, pin, queued = saved
        require(queued==req)
        old = self.previous(m,req,core,status,note,record,cache)
        uid, pid, eid = req['user_id'],req['podcast_id'],evidence['episode_id']
        feed = m['feed_url']
        if feed not in self.catalogs:
            self.catalogs[feed] = c.pine._native_catalog(feed,uid)
        pod, urls, _ = self.catalogs[feed]
        matches = [u for u,ids in urls.items() if ids==[eid] and u]
        require(pid==pod and len(matches)==1)
        if old['enclosure_url']==matches[0]:
            self.discard(key)
            return False
        require(old['enclosure_url'] not in urls)
        dest = dict(feed_url=feed,enclosure_url=matches[0])
        require(fingerprint([feed,matches[0]])==evidence['source'])
        route = dict(dest,native_episode_id=eid,native_user_id=uid,native_podcast_id=pid)
        check_route_available(b,key,self.mappings,route)
        self.check_claims(keys,eid)
        c.verify_mapping(dict(m,_pine_reviewed_feed=True))
        require(m['jf']['id'] not in c.jf.active_ids())
        n = c.pine.inspect_episode_metadata(feed,matches[0],m['duration'])
        identity = native_binding(n,dict(m,**dest),c.pine.identity)
        require(all(identity[k]==v for k,v in route.items())
                and n['metadata'].get('episodeguid',m['abs_guid'])==m['abs_guid'])
        actions = c.pine.actions(feed)['actions']
        check_retired(b,m,actions,old)
        original = history(m,actions)
        if record:alias.verify_source_history(record,actions)
        require((note.get('route') or {}).get('old_actions',original)==original)
        retired = list(pin.get('retired',[]))
        # Returning to a previously used URL is safe only when its saved
        # action history still matches (check_retired and original above).
        retired = [entry for entry in retired if entry['enclosure_url']!=matches[0]]
        historic = history(old,actions)
        if old['enclosure_url']!=m['enclosure_url']:
            retired.append(dict(old,actions=historic))
        require(len(retired)<=100)
        def selection(rows):
            return [x for x in rows if x['podcast']==feed and x['episode'] in {
                m['enclosure_url'],old['enclosure_url'],matches[0]}]
        require(all(not x.get('guid') or x['guid']==m['abs_guid'] for x in selection(actions)))
        past = c.pine._read_variant_gpodder(feed,old['enclosure_url'])
        raw_old = core.get('pine_raw') or (status.get('raw') or {}).get('pinepods') or {}
        if raw_old:
            require(raw_old.get('gpodder_revision')==past['revision'])
        else:
            require(historic['count']==0)
        changes = {}
        local = dict(m,_pine_selected=False)
        variant = bool(status) or abs(n['duration']-m['duration'])>2
        if variant:
            require(c.cfg.get('pinepods_variant_status_only') or note.get('approved_by')=='user')
            route['verified_guid']=fingerprint(m['abs_guid'])
            if matches[0]!=m['enclosure_url']:
                route['old_actions']=original
            current_media_guard(b)
            try:
                proof=route_proof(c,local,route,refresh=False,validating_move=True)
            except FileCheckScheduled:
                if b.load(wait_id)!=waiting:
                    b.save(wait_id,waiting)
                raise
            require(proof['native_identity']==identity and proof['own_duration']==n['duration'])
            previous_source=note.get('source_snapshot') or (cache.get('binding') or {}).get('source')
            if status and previous_source:
                require(previous_source==proof['source_snapshot'])
            sc=StatusCoordinator(c)
            states,raw=sc.read(local,proof)
            binding=sc.binding(m,proof)
            version=version_receipt(proof)
            changes[PREFIX+key]=dict(mode='personal_route',approved_by=note.get('approved_by','automatic'),
                binding=binding,version=version,route=route,source_snapshot=proof['source_snapshot'],
                native_identity=identity,previous_core=note.get('previous_core',core))
            updated=dict(schema=2,binding=binding,version=version,baseline=states,raw=raw,enrolled=True)
            changes[state_key(key)]=updated
        else:
            new=None
            if dest['enclosure_url']!=m['enclosure_url']:
                new=new_alias(m,n,dest,original,record,evidence,self.proof['observed_at'])
                changes[alias.state_key(key)]=new
            snapshot=c.pine.read_episode(feed,matches[0],m['duration'],guid=m['abs_guid'])
            require(snapshot['native_episode_id']==eid and snapshot['native_user_id']==uid)
            if new:snapshot=dict(snapshot,alias_fingerprint=alias.fingerprint(new))
            states,raw=c.read(local)
            states.update(position_binding(m,c.pine.identity,dest,new,snapshot))
            raw.update(pinepods=snapshot,gpodder={k:snapshot.get(k) for k in ('gpodder_position',
                'gpodder_status','gpodder_missing','gpodder_revision','gpodder_raw_position','updated_at','device','action')})
        previous=core.get('baseline',{})
        require(all(k not in previous or previous[k]['fingerprint']==states[k]['fingerprint'] for k in ('abs','jf')))
        goal=decision(states,past,status.get('baseline') or previous,status_only=variant,primary=c.cfg.get('primary_source'))
        next_core=dict(mapping=fingerprint([m['fingerprint'],m['jf']['fingerprint']]),
                       baseline={k:states[k] for k in ('abs','jf')},pine_raw=None)
        if variant:
            if goal:updated['reviewed_source']=dict(target=goal['status'],snapshot=fingerprint(raw))
        else:
            next_core.update(pine_enrolled=True,baseline=states,pine_raw=snapshot)
            if new:next_core['pine_alias_fingerprint']=alias.fingerprint(new)
            if goal:next_core['manual_choice']=dict(goal=goal,snapshot=fingerprint(raw))
        changes[key]=next_core
        audit_id=AUDIT+fingerprint([key,old,dest,pin.get('audit')])
        changes[audit_id]=dict(schema=1,episode_id=key,at=b.clock(),proof=evidence,request=req,
             observed_at=self.proof['observed_at'],old=old,previous=pin.get('audit'),
             core=core,status=status,approval=note,alias=record)
        changes[MOVE+key]=dict(schema=1,source=fingerprint([feed,m['enclosure_url'],m['abs_guid']]),
                               target=evidence['source'],retired=retired,audit=audit_id)
        now=c.pine.actions(feed)['actions']
        require(history(old,now)==historic and history(m,now)==original and history(dest,now)==history(dest,actions))
        check_retired(b,m,now,old)
        c.verify_mapping(dict(m,_pine_reviewed_feed=True))
        require(c.pine.inspect_episode_metadata(feed,matches[0],m['duration'])==n
                and c.read(local)[1]=={k:raw[k] for k in ('abs','jf')}
                and m['jf']['id'] not in c.jf.active_ids() and self.evidence(key,fresh=True)==evidence)
        with b.db:
            b.db.execute('BEGIN IMMEDIATE')
            check_pending(b,key)
            self.check_claims(keys,eid)
            require(saved==[b.load(k) for k in keys] and not b.load(audit_id)
                    and b.load('_podcast_accounts')==c.accounts)
            for name,value in changes.items():
                b.db.execute('INSERT OR REPLACE INTO state(id,value) VALUES(?,?)',(name,encode(value)))
            if record and alias.state_key(key) not in changes:
                b.db.execute('DELETE FROM state WHERE id=?',(alias.state_key(key),))
            b.db.execute('DELETE FROM state WHERE id IN (?,?,?)',(REQUEST+key,'_podcast_conflict:'+key,wait_id))
        c.invalidate_observations(dict(m,_pine_route=dest),metadata=True,reload_action_history=True)
        b.event(key,'podcast_address_updated',dict(title=m['title'],show=m['show'],
                mode='status_only' if variant else 'position'))
        return True
