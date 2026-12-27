// Adapted from bardesss/arr-mcp app.ts, web/webhooks.ts and core/playSync.ts (MIT).
import { WebhookEvents } from './src/core/webhookEvents.ts';
import { PlayHistory } from './src/core/playHistory.ts';
import { syncPlays } from './src/core/playSync.ts';
import { parseArrWebhook } from './src/services/arrWebhook.ts';
import { parseJellyfinPlay } from './src/services/jellyfinWebhook.ts';
import { parsePlexPlay } from './src/services/plexWebhook.ts';
import { ImdbDataset } from './src/metadata/imdbDataset.ts';
import { ingestOnce } from './src/metadata/refresh.ts';
import { mkdirSync } from 'node:fs';
import { join } from 'node:path';

export function stores(input) {
    const {dir,history,ratings}=input.local || {};
    const db={};
    if (!dir) return db;
    process.umask(0o077);
    if(history) {
        const scope=join(dir,input.local.scope);
        mkdirSync(scope,{recursive:true,mode:0o700});
        db.events=WebhookEvents.open(scope);
        db.plays=PlayHistory.open(scope);
    }
    if(ratings)db.dataset=ImdbDataset.open(dir);
    return db;
}

export async function storageAction(input,db,tools,adapters) {
    if(input.action==='dashboard'){
        const results=await Promise.all(adapters.map(async a=>{
            try{return await a.testConnection();}
            catch{return {ok:false,service:a.id,error:{kind:'unreachable'}};}
        }));
        return {value:results};
    }
    if(input.action==='archive'){
        return {value:{ratings:db.dataset?.status(),services:db.events?.counts({}),
                       recent:db.events?.read({want:30}),plays:db.plays?.syncs()}};
    }
    if(input.action==='refreshRatings'&&db.dataset){
        await ingestOnce(db.dataset,{signal:AbortSignal.timeout(3600000)});
        return {value:db.dataset.status()};
    }
    if(input.action==='syncPlays'&&db.plays){
        const before=db.plays.syncs();
        await syncPlays(tools.mediaServers,db.plays);
        const after=db.plays.syncs();
        return {value:{syncs:after,updated:Object.keys(after).filter(k=>before[k]!==after[k])}};
    }
    if(input.action!=='hook'||!db.events)return {error:'tool'};
    const id=input.service;
    const adapter=adapters.find(a=>a.id===id);
    if(!adapter)return {error:'tool'};
    let play;
    if(adapter.type==='plex'){
        const found=parsePlexPlay(id,input.event,{music:input.local.music});
        if(found && found.server===await adapter.machineIdentifier())play=found.play;
    }else if(adapter.type==='jellyfin'){
        play=parseJellyfinPlay(id,input.event);
    }else{
        const type={lidarr:'artist',sonarr:'series',radarr:'movie'}[adapter.type];
        if(!type)return {error:'tool'};
        const entry=parseArrWebhook(id,type,input.event,new Date().toISOString());
        if(entry)db.events.record(entry,input.local.days);
        return {value:{stored:!!entry}};
    }
    if(play)db.plays.record(id,{id:play.userId},[play.record]);
    return {value:{stored:!!play}};
}
