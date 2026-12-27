// Books & Audio local cleanup capability. strikesOf and type mapping from
// bardesss/arr-mcp src/services/cleanuparr.ts (MIT, bundled revision).
import { createHash } from 'node:crypto';
import { fencer } from './src/core/fence.ts';
import { hostPort } from './src/core/hostPort.ts';
import type { Strike } from './src/services/types.ts';
type RawStrike = { type?: string; createdAt?: string; isDryRun?: boolean };
/** Cleanuparr's strike kinds, as a person says them. */
const STRIKE_REASON: Record<string, string> = {
    Stalled: 'stalled',
    FailedImport: 'failed import',
    SlowSpeed: 'slow speed',
    SlowTime: 'slow time',
    DownloadingMetadata: 'stuck metadata',
    DeadTorrent: 'dead torrent',
    Errored: 'errored'
};

/** Cleanuparr counts each kind apart, and dry-run strikes apart from real ones. Real ones first, then the highest count. */
function strikesOf(raw: readonly RawStrike[]): Strike[] {
    const byKind = new Map<string, Strike>();
    for (const r of raw) {
        if (r.type === undefined) continue;
        const key = `${r.type}|${r.isDryRun === true ? 'dry' : 'real'}`;
        const at = r.createdAt ?? '';
        const known = byKind.get(key);
        if (known === undefined) {
            byKind.set(key, { count: 1, reason: STRIKE_REASON[r.type] ?? r.type, kind: r.type, lastAt: at, ...(r.isDryRun === true ? { dryRun: true as const } : {}) });
        } else {
            known.count += 1;
            if (at > known.lastAt) known.lastAt = at;
        }
    }
    return [...byKind.values()].sort((a, b) => Number(a.dryRun === true) - Number(b.dryRun === true) || b.count - a.count);
}


const when = t=>new Date(t*1000).toISOString();
const service='cleanuparr';
const hash = id=>createHash('sha256').update(JSON.stringify(id.toLowerCase())).digest('hex');
const label=fencer(service);
const events={error:'failed',removed:'deleted',remove:'deleted',force:'scheduled',search:'scheduled',confirmed:'recovered',pause:'stopped',strike:'strike',dry:'protected'};

export function attach(adapters,profiles,disk){
    if(!profiles?.length)return;
    const ids=new Map();
    for(const a of adapters){
        for(const name of ['getQueue','readHistory']){
            if(typeof a[name]!=='function')continue;
            const read=a[name].bind(a);
            a[name]=async(...params)=>{
                const data=await read(...params);
                for(const r of Array.isArray(data)?data:(data?.items??[])){
                    const id=r.torrent?.hash??r.downloadId;
                    if(id)ids.set(hash(id),id.toLowerCase());
                }
                return data;
            };
        }
    }
    const last=Math.max(...profiles.map(p=>p.confirmed||0));
    const sets=new Map();
    for(const p of profiles)if(p.seeding){
        const {kind,url,client,rules}=p.seeding;
        const endpoint=hostPort(url);
        if(!adapters.some(a=>a.type===kind&&a.endpoint===endpoint))continue;
        sets.set(client,{client,clientType:kind,endpoint,rules:rules.map(r=>{
            const rule={id:String(r.priority),name:r.name,priority:r.priority,categories:r.categories,trackerPatterns:r.trackerPatterns,
                tagsAny:r.tagsAny,tagsAll:r.tagsAll,privacy:r.privacyType.toLowerCase(),unsupported:[],deleteSourceFiles:false,action:'stop'};
            for(const [k,v] of Object.entries({maxRatio:'maxRatio',minSeedTime:'minSeedHours',maxSeedTime:'maxSeedHours',minSeeders:'minSeeders',maxInactiveDays:'maxInactiveDays'}))
                if(r[k]>=0)rule[v]=r[k];
            return rule;
        })});
    }
    adapters.push({
        id:service,type:service,
        async getVersion(){return 'Books & Audio';},
        async testConnection(){return {ok:true,service,latency_ms:0,version:'Books & Audio'};},
        async getDiskSpace(){return disk?[{service,...disk}]:[];},
        async getScanState(){return {service,...(last?{lastCompleted:when(last)}:{})};},
        async getFailedHealthChecks(){return profiles.filter(p=>p.pending||p.error).map(p=>({service,source:p.service,type:p.error?'error':'warning',message:p.error?'Warteschlangenprüfung fehlgeschlagen':'Unbestätigte Änderung prüfen'}));},
        async getRemovalRules(){return {notes:profiles.map(p=>p.service+' · '+(p.dry?'Testlauf':'aktiv')+' · '+(p.automatic?'Automatik':'manuell')+' · '+JSON.stringify(p.thresholds))};},
        async getSeedingRules(){return {sets:[...sets.values()],dryRun:profiles.every(p=>p.dry),enforced:false,ignored:[]};},
        async readStrikes(){
            const byId=new Map();
            for(const p of profiles)for(const item of p.issues){
                const id=ids.get(item.claim);
                if(!id)continue;
                const raw=byId.get(id)??[];
                for(const [kind,count] of Object.entries(item.votes??{})){
                    if(!Number.isInteger(count))continue;
                    const type=({import:'FailedImport',download:'Errored',metadata:'DownloadingMetadata',stalled:'Stalled'})[kind]??kind;
                    for(let n=0;n<Math.min(100,count);n++)raw.push({type,createdAt:when(p.confirmed),isDryRun:p.dry});
                }
                byId.set(id,raw);
            }
            return [...byId].map(([downloadId,raw])=>({downloadId,strikes:strikesOf(raw),markedForRemoval:false}));
        },
        async readHistory(opts={}){
            if(opts.id)return [];
            return profiles.flatMap(p=>p.events.map((e,i)=>({
                service,id:p.service+'-'+e.at+'-'+i,at:when(e.at),event:e.dry?'protected':events[e.event]??'unknown',
                rawEvent:e.event,title:label(e.title||p.service,'title'),reason:label(e.reason||e.event||'','reason')
            }))).filter(e=>(!opts.since||Date.parse(e.at)>=Date.parse(opts.since))&&(!opts.eventType||e.event===opts.eventType))
                .sort((a,b)=>b.at.localeCompare(a.at)).slice(0,opts.want??Infinity);
        }
    });
}
