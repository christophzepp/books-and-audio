// Books & Audio in-process tool registration adapted from bardesss/arr-mcp 2.11.0 app.ts.
import { randomBytes } from 'node:crypto';
import { stores, storageAction } from './booksStorage.mjs';
import { attach } from './booksQueue.ts';
import { isDeepStrictEqual } from 'node:util';
import { McpServer, InMemoryTransport } from '@modelcontextprotocol/server';
import { buildAdapters } from './src/services/registry.ts';
import { buildToolContext, registerAllTools } from './src/tools/register.ts';
import { WriteAudit } from './src/core/audit.ts';
import { ConfirmTokens } from './src/core/confirm.ts';
import { shapeToolSurface } from './src/mcp/toolSurface.ts';
import { registerAppResources } from './src/mcp/apps.ts';
import { registerAllPrompts } from './src/mcp/prompts.ts';
import { registerAllResources } from './src/mcp/resources.ts';
import { cappedTo, tokenRefusal } from './src/mcp/scopes.ts';
import { ConfigSchema, ServiceIdSchema, serviceTraits } from './src/config/schema.ts';
import { TOOL_NAMES, WRITE_TOOLS } from './src/tools/register.ts';

const info = () => ({
    services: Object.fromEntries(ServiceIdSchema.options.map(id=>{
        const t=serviceTraits(id);
        return [id,{multi:t.multiInstance,readOnly:t.readOnly,fields:[...t.fields],required:[...t.required]}];
    })),
    tools:[...TOOL_NAMES], writes:[...WRITE_TOOLS]
});

async function execute(input) {
    if(input.action==='info')return info();
    if(input.services?.cleanuparr!==undefined)return {error:'config'};
    const token=randomBytes(32).toString('hex');
    const config=ConfigSchema.safeParse({
        auth:{tokens:[{name:'books',tier:input.action==='apply'?'destructive':'read',token}]},
        services:input.services, primary_media_server:input.primary || undefined, tools:{media_cards:input.cards===true,hide_unusable:input.show_all!==true}
    });
    if(!config.success)return {error:'config',fields:config.error.issues.map(i=>i.path.join('.'))};
    if(input.action==='validate')return {ok:true};
    const audit=WriteAudit.ephemeral();
    const adapters=buildAdapters(config.data);
    attach(adapters,input.care25,input.localDisk);
    const db=stores(input);
    const tools=buildToolContext(adapters,config.data,audit,new ConfirmTokens(),db.dataset);
    if(db.events)tools.eventLog={store:db.events,enabled:true};
    if(db.plays)tools.plays=db.plays;
    if(['dashboard','archive','hook','syncPlays','refreshRatings'].includes(input.action))
        return await storageAction(input,db,tools,adapters);
    const apply=input.action==='apply';
    const tiers=new Set(apply?['safe','destructive']:[]);
    tools.instances=tools.instances.map(i=>({...i,config:{...i.config,permissions:{
        safe_write:apply&&i.config.permissions.safe_write,destructive:apply&&i.config.permissions.destructive
    }}}));
    tools.write={...tools.write,permissions:cappedTo(tools.write.permissions,tiers,
        tokenRefusal('books',apply?'destructive':'read')),caller:'books'};
    const surface={configured:new Set(tools.instances.map(i=>i.type)),hideUnusable:input.show_all!==true};
    if(input.care25?.length||input.localCleanup)surface.configured.add('cleanuparr');
    const server=new McpServer({name:'books-and-audio',version:'1.0'});
    shapeToolSurface(server,surface);
    registerAllTools(server,tools);
    registerAllPrompts(server,surface);
    registerAllResources(server,tools,surface);
    if(input.cards)registerAppResources(server);
    const [client,local]=InMemoryTransport.createLinkedPair();
    await server.connect(local);
    await client.start();
    let seq=0;
    const rpc=async(method,params={})=>{
        const id=++seq;
        const reply=new Promise((resolve,reject)=>{
            client.onmessage=message=>{
                if(message.id!==id)return;
                if(message.error||!message.result)reject(Error('rpc'));
                else resolve(message.result);
            };
        });
        await client.send({jsonrpc:'2.0',id,method,params});
        return reply;
    };
    try{
        await rpc('initialize',{protocolVersion:'2025-11-25',capabilities:input.cards?{extensions:{'io.modelcontextprotocol/ui':{}}}:{},clientInfo:{name:'books',version:'1'}});
        await client.send({jsonrpc:'2.0',method:'notifications/initialized'});
        const catalog=(await rpc('tools/list')).tools;
        if(input.action==='catalog'){
            const prompts=await rpc('prompts/list'),resources=await rpc('resources/list');
            return {tools:catalog.map(t=>({name:t.name,title:t.title,description:t.description,
                inputSchema:t.inputSchema,write:WRITE_TOOLS.has(t.name),destructive:!!t.annotations?.destructiveHint,
                ...(input.cards&&t._meta?.ui?{view:t._meta}:{})})),
                prompts:prompts.prompts,resources:resources.resources};
        }
        if(input.action==='prompt')return {value:await rpc('prompts/get',{name:input.name,arguments:input.args})};
        if(input.action==='resource'){
            if(!(await rpc('resources/list')).resources.some(r=>r.uri===input.name))throw Error('resource');
            return {value:await rpc('resources/read',{uri:input.name})};
        }
        const {name,args}=input;
        if(!TOOL_NAMES.includes(name)||!catalog.some(t=>t.name===name)||'confirm' in args||'dry_run' in args)
            return {error:'tool'};
        const tool=async(extra={})=>{
            const result=await rpc('tools/call',{name,arguments:{...args,...extra}});
            if(result.isError)return {error:'rejected',hint:result.content?.[0]?.text?.slice(0,800)};
            const cards=input.cards && result._meta?.['arr-mcp/cards'];
            return {value:result.structuredContent??result.content,...(cards?{cards}:{})};
        };
        if(!WRITE_TOOLS.has(name))return input.action==='read'?await tool():{error:'tool'};
        if(!['preview','apply'].includes(input.action))return {error:'tool'};
        // Always call the original planning code. An earlier preview can never supply an MCP token.
        const first=await tool({dry_run:input.action==='preview'});
        if(first.error)return first;
        const {confirm_token:confirm,audit_id,permission,dry_run,...plan}=first.value;
        if(plan.applied!==false||plan.tool!==name||!plan.target||!plan.service)return {error:'tool'};
        if(input.action==='preview')return {value:plan};
        if(!isDeepStrictEqual(plan,input.expected)||!permission?.allowed||plan.noop||!confirm)return {error:'changed'};
        const final=await tool({confirm});
        if(final.value?.applied!==true)return {error:'uncertain'};
        const {confirm:unused,...applied}=final.value;
        return {value:applied};
    }finally{
        await server.close();audit.close();
    }
}

try{
    let raw='';
    process.stdin.setEncoding('utf8');
    for await(const part of process.stdin){raw+=part;if(raw.length>1024*1024)throw Error('size');}
    const result=JSON.stringify(await execute(JSON.parse(raw)));
    process.stdout.write(result.length>1000000?'{"error":"size"}':result);
}catch{
    process.stdout.write('{"error":"engine"}');
}
