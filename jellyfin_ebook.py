"""Same-file EPUB reading progress, with a durable journal and readback checks."""
import copy
from contextlib import nullcontext
import hashlib
import math
from pathlib import Path
import uuid
from bookorbit_scope import baseline_needed, mark_agreement
import bookstart_review
from datetime import datetime, timezone
from epub_index_cache import EpubIndexCache, verified_bytes
from jellyfin_audio import choose, same, encode
from folder_manager import translate
from io_policy import integrity_due, settings as io_settings
from io_metrics import increment


def reading(bo, file_id):
    r=bo._request('GET','/api/v1/reading-progress?fileId='+bo._id(file_id),'/api/v1/reading-progress')
    if not isinstance(r,dict) or len(r.get('items',[]))!=1 or r['items'][0]['fileId']!=file_id:
        raise RuntimeError('Incomplete BookOrbit reading progress')
    return r['items'][0]


def write_reading(bo,file_id,old,cfi,percentage):
    w=dict(fileId=file_id,kind='text',percentage=percentage,text={'cfi':cfi,'page':None},
           kobo=old.get('kobo'),koreader=old.get('koreader'))
    if old.get('updatedAt'):w['editedAt']=old['updatedAt']
    r=bo._request('PUT','/api/v1/reading-progress','/api/v1/reading-progress',payload={'writes':[w]})
    if len(r.get('results',[]))!=1 or r['results'][0].get('fileId')!=file_id or r['results'][0].get('status')!='saved':
        raise RuntimeError('BookOrbit reading write superseded or unconfirmed')


class EbookCoordinator:
    def __init__(self,bridge):self.b=bridge;self.jf=bridge.jellyfin

    def read_raw(self,m):
        """Read application identities and progress without touching media paths."""
        d=self.b.bo.detail(m['bo_id'])
        files=[f for f in d['files'] if f['id']==m['file_id']]
        if len(files)!=1 or files[0]['absolutePath']!=m['bo_path'] or files[0]['sizeBytes']!=m['size']:
            raise ValueError('BookOrbit EPUB identity changed')
        items=self.jf.items(ids=[m['jf_id']],types='Book')
        if len(items)!=1:raise ValueError('Jellyfin EPUB identity changed')
        item=items[0]
        if item.get('Id')!=m['jf_id'] or item.get('Path')!=m['jf_path'] or item.get('Type')!='Book':
            raise ValueError('Jellyfin EPUB identity changed')
        p=reading(self.b.bo,m['file_id']);u=item['UserData'];rs=d.get('readStatus')
        status=(rs or {}).get('status');point=(p.get('text') or {}).get('cfi')
        if status not in (None,'unread','want_to_read','reading','rereading','read'):raise ValueError('Unsupported BookOrbit reading status')
        if not point and p.get('percentage',0)>0:raise ValueError('BookOrbit reading position has no CFI')
        tick=u.get('PlaybackPositionTicks')
        if type(tick) is not int or not 0<=tick<=10000000:raise ValueError('Invalid Jellyfin reading position')
        if type(u.get('Played')) is not bool:raise ValueError('Invalid Jellyfin completion flag')
        raw=dict(progress=p,status=rs,jf={k:u.get(k) for k in ('PlaybackPositionTicks','Played','PlayCount','LastPlayedDate')})
        generation=None
        generation_reader=getattr(self.b,'media_observation_generation',getattr(self.b,'media_generation',None))
        if generation_reader:
            try:
                generation=generation_reader('ebooks')
                if not isinstance(generation,str) or not generation:return raw,None
            except (OSError,ValueError):
                # Missing generation evidence cannot grant the idle shortcut;
                # the ordinary media guard must validate the current mount.
                return raw,None
        cfg=getattr(self.b,'config',{})
        source={k:m.get(k) for k in ('bo_id','bo_library_id','file_id','bo_path','jf_path','jf_id','sha256','size','local_path')}
        binding=hashlib.sha256(encode(dict(schema=2,mapping=source,book={k:d.get(k) for k in ('id','libraryId')},
            file=files[0],item={k:item.get(k) for k in ('Id','Path','Type')},
            folders=[{k:r.get(k) for k in ('id','kind','active','paths')} for r in cfg.get('folder_mappings',[]) if r.get('kind')=='ebooks' and r.get('active',True)],
            account=dict(bo_url=cfg.get('bo_url'),jellyfin={k:cfg.get('jellyfin',{}).get(k) for k in ('url','user_id','username','version')}),
            generation=generation)).encode()).hexdigest()
        return raw,binding

    def read(self,m,e,raw=None):
        if raw is None:raw,_=self.read_raw(m)
        p=raw['progress'];u=raw['jf'];rs=raw['status']
        status=(rs or {}).get('status');point=(p.get('text') or {}).get('cfi')
        bi=e.bo_to_index(point) if point else 0
        bs='finished' if status=='read' else 'in_progress' if status in ('reading','rereading') or point else 'not_started'
        tick=u.get('PlaybackPositionTicks');ji=e.ticks_to_index(tick)
        js='finished' if u['Played'] else 'in_progress' if tick or u.get('PlayCount') else 'not_started'
        # Mark-as-read may clear the Jellyfin bookmark. It means the end of
        # this EPUB, not a request to send the reader back to the first page.
        if js=='finished' and not tick:ji=e.total
        if bs=='finished' and not point:bi=e.total
        fp=m['sha256']+':'+str(m['file_id'])+':'+m['jf_id']
        pair={'bo':dict(position=bi*10,status=bs,fingerprint=fp),'jf':dict(position=ji*10,status=js,fingerprint=fp)}
        return pair,raw

    def checkpoint(self,binding,raw):
        """Current API observation, deliberately separate from physical proof."""
        return dict(schema=2,binding=binding,raw_sha256=hashlib.sha256(encode(raw).encode()).hexdigest(),
                    observed_at=self.b.clock())

    def media_proof(self,stored,binding,m,now):
        proof=stored.get('media_proof')
        if 'media_proof' not in stored:
            # Beta11 checkpoints were written only after hashing the original.
            # Migration preserves that historical time; it never renews it.
            old=stored.get('checkpoint') or {}
            if isinstance(old,dict) and type(old.get('schema')) is int and old['schema']==1:
                proof=dict(schema=1,binding=old.get('binding'),sha256=m['sha256'],
                           size=m['size'],verified_at=old.get('verified_at'))
        if (not isinstance(proof,dict)
                or set(proof)!={'schema','binding','sha256','size','verified_at'}
                or type(proof.get('schema')) is not int or proof['schema']!=1
                or binding is None or proof.get('binding')!=binding
                or proof.get('sha256')!=m['sha256'] or type(proof.get('size')) is not int
                or proof['size']!=m['size']):return None
        when=proof.get('verified_at')
        if (type(now) not in (int,float) or not math.isfinite(now)
                or type(when) not in (int,float) or not math.isfinite(when) or not 0<=when<=now):return None
        return copy.deepcopy(proof)

    def logical_guard(self):
        """Require current service/account/deployment evidence without media I/O."""
        self.b.guard();self.jf.guard()
        guard=getattr(self.b,'media_observation_guard',None)
        if guard is None:guard=getattr(self.b,'media_guard',None)
        if guard is not None:guard('ebooks')

    def index_cache(self,config):
        directory=Path(self.b.root)/'ebook-index-cache' if getattr(self.b,'root',None) is not None else None
        policy=io_settings(config)
        maximum=policy['ebook_cache_max_bytes'];entries=policy['ebook_cache_max_entries']
        cache=getattr(self.b,'_ebook_index_cache',None)
        if cache is None or cache.directory!=directory or cache.max_bytes!=maximum or cache.max_entries!=entries:
            cache=EpubIndexCache(directory,max_bytes=maximum,max_entries=entries,owner=self.b)
            self.b._ebook_index_cache=cache
        return cache

    def handle(self,m,apply,settle,*,force_media=False,review=None):
        b=self.b;key='_jellyfin_ebook:'+str(m['file_id'])
        config = getattr(b, 'config', {})
        self.logical_guard()
        batch=getattr(b,'_book_observations',None)
        with batch.scope((b,'bo'),(self,'jf')) if batch is not None else nullcontext():
            raw,binding=self.read_raw(m)
        stored=b.load(key)
        checkpoint=stored.get('checkpoint') or {}
        if not isinstance(checkpoint,dict):checkpoint={}
        current_time=b.clock()
        proof=self.media_proof(stored,binding,m,current_time)
        reusable=(not force_media and proof is not None
                  and not integrity_due(config,current_time,proof['verified_at']))
        fingerprint=m['sha256']+':'+str(m['file_id'])+':'+m['jf_id']
        baseline=stored.get('baseline') or {}
        if (review is None and reusable and not stored.get('pending') and not baseline_needed(b,key) and set(baseline)=={'bo','jf'}
                and all(isinstance(row,dict) and row.get('fingerprint')==fingerprint for row in baseline.values())
                and checkpoint.get('schema') in (1,2) and checkpoint.get('binding')==binding
                and checkpoint.get('raw_sha256')==hashlib.sha256(encode(raw).encode()).hexdigest()):
            # A confirmed unchanged API state needs neither path lookup nor
            # media stat/open/hash. A changed progress state uses the separate
            # historical physical proof plus the validated NVMe index below.
            if apply and stored.get('candidate'):
                b.save(key,dict(baseline=baseline,checkpoint=checkpoint,media_proof=proof))
            increment(b,'ebook_idle_skips')
            return 'unchanged'
        cache=self.index_cache(config)
        if stored.get('pending') and not force_media and not reusable:
            raise RuntimeError('Interrupted EPUB transfer requires physical-proof review')
        e=cache.cached(m['sha256']) if reusable else None
        if stored.get('pending') and not force_media and e is None:
            raise RuntimeError('Interrupted EPUB transfer requires cached-index review')
        if e is None:
            if getattr(b,'media_guard',None):b.media_guard('ebooks')
            try:
                from media_activity import record
                record('ebook', m.get('title'), 'index')
                path=Path(m['local_path']).resolve()
                if 'folder_mappings' in config:
                    if path != Path(m['local_path']): raise ValueError('EPUB symlink or noncanonical path excluded')
                    if (translate(m['bo_path'], 'bo', 'worker', 'ebooks', config) != str(path)
                            or translate(m['bo_path'], 'bo', 'jf', 'ebooks', config) != m['jf_path']):
                        raise ValueError('EPUB folder aliases no longer match the verified mapping')
                elif not path.is_relative_to(Path('/ebooks')):raise ValueError('EPUB outside allowed root')
                e=cache.get(path,m['sha256'],m['size'])
            except (OSError,ValueError):
                cache.forget(m['sha256'])
                raise
            proof=dict(schema=1,binding=binding,sha256=m['sha256'],size=m['size'],verified_at=b.clock())
            # Bind the physical read only to the same live source version.
            self.logical_guard()
            raw,after_binding=self.read_raw(m)
            if after_binding!=binding:raise RuntimeError('EPUB source version changed during verification')
        else:increment(b,'ebook_media_proof_hits')
        if apply and stored.get('media_proof')!=proof:
            # A newly checked version is also reusable while playback/settling
            # defers its progress transfer. Preserve every existing journal key.
            stored['media_proof']=proof;b.save(key,stored)
        pair,raw=self.read(m,e,raw)
        def current():
            self.logical_guard()
            fresh,fresh_binding=self.read_raw(m)
            if fresh_binding!=binding:raise RuntimeError('EPUB source version changed during transfer')
            return self.read(m,e,fresh)
        def confirmed_state(values,observed):
            return dict(baseline=values,checkpoint=self.checkpoint(binding,observed),media_proof=proof)
        if stored.get('pending'):
            pair,raw=current()
            if all(same(x,stored['pending']['goal']) for x in pair.values()):
                if apply:b.save(key,confirmed_state(pair,raw))
                return 'unchanged'
            raise RuntimeError('Interrupted EPUB transfer requires journal review')
        def premature_finish(pct):
            threshold = b.bo.library(m['bo_library_id']).get('markAsFinishedPercentComplete')
            return pct >= (98 if threshold is None else threshold)
        def restrictions():
            if pair['jf']['status'] == 'in_progress' and premature_finish(e.index_to_bo(round(pair['jf']['position']/10))[1]):
                return {'jf':'BookOrbit würde diesen Lesestand automatisch als abgeschlossen markieren.'}
            if pair['jf']['status'] == 'finished' and pair['bo']['status'] != 'finished':
                try:
                    datetime.fromisoformat(raw['jf']['LastPlayedDate'].replace('Z','+00:00'))
                except (AttributeError,KeyError,ValueError):
                    return {'jf':'Jellyfin liefert kein gültiges Abschlussdatum.'}
            return {}
        source, first_agreement = bookstart_review.source(b,key,pair,stored.get('baseline'),same,
            lambda: choose(pair,stored.get('baseline')),review=review,evidence=[m,binding,raw],total=e.total,
            restrictions=restrictions)
        if source is None:
            if apply:
                b.save(key, confirmed_state(pair,raw))
                if first_agreement:
                    mark_agreement(b, key)
            return 'unchanged'
        if not apply:return 'proposed'
        signature=hashlib.sha256(encode(raw).encode()).hexdigest();candidate=stored.get('candidate',{})
        if candidate.get('signature')!=signature:
            candidate=dict(signature=signature,since=b.clock());stored['candidate']=candidate;b.save(key,stored)
        if b.clock()-candidate['since']<settle or m['jf_id'] in self.jf.active_ids():return 'waiting'
        batch=getattr(b,'_book_observations',None)
        if batch is not None:batch.invalidate()
        goal=pair[source];index=round(goal['position']/10);point,pct=e.index_to_bo(index)
        if goal['status']=='finished':pct=100
        if source=='jf' and goal['status']!='finished' and premature_finish(pct):
            raise ValueError('BookOrbit would prematurely mark EPUB finished')
        if source == 'jf' and goal['status'] == 'finished' and pair['bo']['status'] != 'finished':
            date = raw['jf'].get('LastPlayedDate')
            if not date:
                raise RuntimeError('Jellyfin EPUB completion date missing')
            datetime.fromisoformat(date.replace('Z','+00:00'))
        def unchanged():
            _,fresh=current()
            if encode(fresh)!=encode(raw):raise RuntimeError('Concurrent EPUB progress change')
        unchanged()
        record=dict(id=str(uuid.uuid4()),goal=goal,source=source,before=raw,stage='prepared')
        stored['pending']=record;b.save(key,stored)
        def stage(label):record['stage']=label;b.save(key,stored)
        if source=='bo':
            update=dict(PlaybackPositionTicks=e.index_to_ticks(index),Played=goal['status']=='finished',PlayCount=max(raw['jf'].get('PlayCount') or 0,1))
            date=raw['progress'].get('updatedAt')
            if date:update['LastPlayedDate']=date
            unchanged();stage('sending_jellyfin');self.jf.update(m['jf_id'],update)
            final,fr=current()
            if fr['progress']!=raw['progress'] or fr['status']!=raw['status']:raise RuntimeError('BookOrbit changed during EPUB transfer')
        else:
            unchanged();stage('sending_bookorbit_position')
            write_reading(b.bo,m['file_id'],raw['progress'],point,pct)
            after_position,fr=current()
            if fr['jf']!=raw['jf'] or not same(dict(after_position['bo'],status=goal['status']),goal):raise RuntimeError('BookOrbit EPUB position not confirmed')
            if fr['progress'].get('narration')!=raw['progress'].get('narration') or fr['progress'].get('kobo')!=raw['progress'].get('kobo') or fr['progress'].get('koreader')!=raw['progress'].get('koreader'):
                raise RuntimeError('Unrelated reading marker changed')
            raw=fr
            if after_position['bo']['status']!=goal['status']:
                unchanged();stage('sending_bookorbit_status')
                previous=raw['status'] or {};date=raw['jf'].get('LastPlayedDate')
                finished=None
                if goal['status']=='finished':
                    if not date:raise RuntimeError('Jellyfin EPUB completion date missing')
                    finished=datetime.fromisoformat(date.replace('Z','+00:00')).date().isoformat()
                b.bo.write_status(m['bo_id'],'read' if goal['status']=='finished' else 'reading',started_at=previous.get('startedAt'),finished_at=finished)
            final,fr=current()
            if fr['jf'] != raw['jf']:raise RuntimeError('Jellyfin changed during EPUB transfer')
        if not all(same(v,goal) for v in final.values()):raise RuntimeError('EPUB transfer not confirmed')
        # Progress-only transfers retain the original historical physical time.
        # Hidden external byte edits are detected on a source-version change,
        # an explicit physical check, or an opted-in integrity audit.
        record.update(stage='complete',after=fr);b.write_record(record['id'],key,record,'complete')
        b.save(key,confirmed_state(final,fr))
        if review and first_agreement:
            mark_agreement(b,key)
        b.event(key,'ebook_synced',dict(title=m['title'],source=source,location=index,status=goal['status']))
        return 'synced'

    def cycle(self,apply,settle,*,run=None):
        import sync70
        from ebook_discovery import refresh
        mappings, discovery = refresh(self.b, apply)
        r=dict(mapped=0,synced=0,unchanged=0,waiting=0,proposed=0,blocked=[])
        if discovery is not None:r['discovery']=discovery
        confirmed_media=[]
        for m in mappings:
            r['mapped']+=1
            action='waiting'
            try:
                action=self.handle(m,apply,settle)
                r[action]+=1
                if action in ('synced','unchanged'):confirmed_media.append((m,None))
                if apply:self.b.save('_jellyfin_ebook_error:'+str(m['file_id']),{})
            except Exception as exc:
                reason=str(exc) if isinstance(exc,(RuntimeError,ValueError)) or type(exc).__name__=='RequestError' else type(exc).__name__
                action='blocked'
                issue=dict(title=m['title'],reason=reason,file_id=m['file_id'])
                if isinstance(exc, bookstart_review.InitialConflict):
                    issue.update(initial_review=True, file_id=m['file_id'])
                r['blocked'].append(issue)
                error_key='_jellyfin_ebook_error:'+str(m['file_id'])
                if apply and self.b.load(error_key).get('reason')!=reason:
                    self.b.alert(error_key,'E-Book-Sync zurueckgestellt: '+m['title']+' — '+reason)
                    self.b.save(error_key,dict(reason=reason))
            finally:
                sync70.record(run, 'ebook', m, action)
        if apply and confirmed_media:
            try:
                from media48 import observe
            except ImportError:
                pass  # standalone worker
            else:
                observe('ebook',confirmed_media)
        return r
