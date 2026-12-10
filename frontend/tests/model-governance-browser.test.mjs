import test from "node:test";
import assert from "node:assert/strict";
import { existsSync, readdirSync, mkdtempSync, rmSync } from "node:fs";
import { homedir, tmpdir } from "node:os";
import { join } from "node:path";
import { spawn } from "node:child_process";
import { setTimeout as delay } from "node:timers/promises";
import { createServer } from "vite";
let browser;
try { const cache = join(homedir(), ".cache/ms-playwright"); browser = readdirSync(cache).filter(name => name.startsWith("chromium_headless_shell-")).map(name => join(cache, name, "chrome-headless-shell-linux64/chrome-headless-shell")).find(existsSync); } catch {}
async function until(predicate) { for (let n = 0; n < 200; n++) { if (await predicate()) return; await delay(25); } throw new Error("Browser condition timed out"); }
const fixture = `

import React from 'react';
import {createRoot} from 'react-dom/client';
import App from '/src/App.tsx';
const params=new URL(location.href).searchParams;
const member=params.has('member');const missing=params.has('missing');const textLab=params.has('text');
window.textCalls=[];window.textFailure=false;
const textModels=[
 {id:'writer-one',display_name:'Writer One',min_output_tokens:16,max_output_tokens:128},
 {id:'writer-two',display_name:'Writer Two',min_output_tokens:20,max_output_tokens:64},
];
const textPolicy={media_type:'text',restricted:true,default_model:'writer-one',default_override:null,configuration_error:null,
 models:textModels.map((model,index)=>({...model,known:true,supported:true,enabled:false,available:true,usable:false,
 recommended:index===0,lifecycle:{deprecated:false,sunset_at:null,replacement_model:null}}))};
window.policy={restricted:true,default_model:'canvas-b',default_override:'canvas-b',configuration_error:null,media_type:'image',models:[
{id:'canvas-a',display_name:'Canvas A',known:true,supported:true,enabled:true,available:true,usable:true,lifecycle:{deprecated:false,sunset_at:null,replacement_model:null}},
{id:'canvas-b',display_name:'Canvas B',known:true,supported:true,enabled:true,available:true,usable:true,lifecycle:{deprecated:true,sunset_at:null,replacement_model:'canvas-a'}},
{id:'canvas-c',display_name:'Canvas C',known:true,supported:true,enabled:false,available:false,usable:false,lifecycle:{deprecated:false,sunset_at:null,replacement_model:null}}]};
window.modelWrites=[];window.configured=!missing;window.enabled=!missing;
window.fetch=async(url,options={})=>{
 const reply=(body,status=200)=>new Response(JSON.stringify(body),{status,headers:{'Content-Type':'application/json'}});
 const document=()=>({providers:[{id:'studio-graphics',display_name:'Studio Graphics',enabled:window.enabled,
    configured:window.configured,has_credentials:window.configured,credentials_supplied:window.configured,
    locally_validated:window.configured,credential_fields:[{name:'api_key',label:'Studio API key',required:true,choices:[]}],
    setting_fields:[],settings:{},media:textLab?[window.policy,textPolicy]:[window.policy]}]});
 if(url==='/v2/auth/me')return reply({user_id:'user',email:'user@example.test'});
 if(url==='/v2/tenant')return reply({tenant_id:'tenant',name:'Studio',slug:'studio',membership:{role:member?'member':'admin'}});
 if(url.startsWith('/v2/tenant/')&&member)return reply({detail:'Tenant admin access required'},403);
 if(url==='/v2/tenant/providers/catalog')return reply(document());
 if(url==='/v2/tenant/providers/studio-graphics'&&options.method==='PUT'){
  const payload=JSON.parse(options.body);const body=payload.model_policies.image;
  window.modelWrites.push({policy:body,enabled:payload.enabled,supplied:!!payload.credentials.api_key,text:payload.model_policies.text});
  window.configured=window.configured||!!payload.credentials.api_key;window.enabled=payload.enabled??window.enabled;
  if(payload.model_policies.text){
    const policy=payload.model_policies.text;
    textPolicy.default_override=policy.default_model;
    textPolicy.default_model=policy.default_model||textModels[0].id;
    for(const model of textPolicy.models){model.enabled=policy.enabled_models.includes(model.id);model.usable=model.enabled;}
  }
  if(body){
    window.policy.restricted=body.enabled_models!==null;window.policy.default_override=body.default_model;
    for(const model of window.policy.models){model.enabled=body.enabled_models===null||body.enabled_models.includes(model.id);model.available=model.usable=model.enabled;}
    window.policy.default_model=body.default_model||window.policy.models.find(model=>model.enabled)?.id||null;
  }
  return reply({provider:'studio-graphics',enabled:window.enabled,has_credentials:window.configured});
 }
 if(url==='/v2/tenant/settings/storage')return reply({google_drive_enabled:false});
 if(url==='/v2/tenant/providers')return reply([]);
 if(url==='/v2/tenant/settings/retention'||url==='/v2/tenant/settings/external-retention')return reply({generated_artifact_retention_enabled:false,generated_artifact_retention_days:30,retention_policy_source:'storage_default'});
 if(url==='/v2/text/capabilities'&&textLab)return reply({
  default_model:'writer-one',default_source:'recommended',default_reasons:[],models:textModels,
  limits:{max_task_bytes:4096,max_context_bytes:30000,default_output_tokens:96,default_timeout_seconds:10,min_timeout_seconds:1,max_timeout_seconds:12},
  output_modes:[{id:'text',label:'Plain text'},{id:'json',label:'Structured JSON'}],
  schemas:[{id:'list',label:'Fixture list',schema:{type:'object',properties:{points:{type:'array'}}}}],
 });
 if(url==='/v2/text/generations'&&textLab){
  const body=JSON.parse(options.body);
  window.textCalls.push({body,key:options.headers['Idempotency-Key']});
  await new Promise(resolve=>window.finishText=resolve);
  if(window.textFailure)return reply({detail:{code:'incomplete_output',message:'Generation ended before the output was complete.'}},422);
  return reply({status:'completed',mode:body.mode,schema_id:body.schema_id,output:body.mode==='json'?{points:['<img src=x onerror=alert(1)>']}:'Plain result',
    provider:'fictional',requested_model:body.model||'writer-one',actual_model:null,response_id:'resp_fixture',elapsed_ms:1500,
    usage:{input_tokens:null,output_tokens:0,total_tokens:null,cached_input_tokens:0,reasoning_tokens:null}});
 }
 if(url==='/v2/media/capabilities'){
  const rules={explicit_provider_selection:false,explicit_model_selection:false};
  return reply({schema_version:1,media_types:[],interface_levels:textLab?{easy:rules,medium:rules,hard:rules}:{}});
 }
 return reply([]);
};
createRoot(document.getElementById('root')).render(<App/>);
`;
async function withLab(t, run) {
    const mediaRequests=[];
    const pixel=Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9Y9ZlS8AAAAASUVORK5CYII=', 'base64');
    const server=await createServer({root:new URL('..',import.meta.url).pathname,configFile:false,server:{host:'127.0.0.1',port:0},plugins:[{name:'reference-fixture',resolveId(id){if(id==='/reference-test.tsx')return id;},load(id){if(id==='/reference-test.tsx')return fixture;},configureServer(server){server.middlewares.use((req,res,next)=>{if(['/fixture','/settings/tenant','/settings/me'].includes(req.url.split('?')[0])){res.setHeader('Content-Type','text/html');res.end('<html><head><meta name="viewport" content="width=device-width, initial-scale=1"></head><body><div id="root"></div><script type="module" src="/reference-test.tsx"></script></body></html>');}else if(req.url.startsWith('/v2/artifacts/')){mediaRequests.push(req.url);res.setHeader('Content-Type','image/png');res.end(pixel);}else next();});}}]});
    await server.listen();t.after(()=>server.close());
    const profile = mkdtempSync(join(tmpdir(), "ig-preview-browser-"));
    const child = spawn(browser, ["--no-sandbox", "--disable-gpu", "--disable-dev-shm-usage",
        "--remote-debugging-port=0", `--user-data-dir=${profile}`, "about:blank"], { stdio: ["ignore", "ignore", "pipe"] });
    const exited = new Promise(resolve => child.once("exit", resolve));
    t.after(async () => { child.kill(); await exited; rmSync(profile, { recursive: true, force: true }); });
    let diagnostics = "";
    child.stderr.on("data", chunk => { diagnostics = (diagnostics + chunk).slice(-16000); });
    await until(() => diagnostics.includes("DevTools listening on") || child.exitCode !== null);
    assert.equal(child.exitCode, null, diagnostics);
    const port = new URL(diagnostics.match(/ws:\/\/[^\s]+/)[0]).port;
    const target = await fetch(`http://127.0.0.1:${port}/json/new?about:blank`, { method: "PUT" }).then(response => response.json());
    const socket = new WebSocket(target.webSocketDebuggerUrl);
    t.after(() => socket.close());
    await new Promise((resolve, reject) => { socket.addEventListener("open", resolve, { once: true }); socket.addEventListener("error", reject, { once: true }); });
    let next = 0;
    const pending = new Map();
    socket.addEventListener("message", event => {
        const message = JSON.parse(event.data);
        if (pending.has(message.id)) { pending.get(message.id)(message); pending.delete(message.id); }
    });
    const call = (method, params = {}) => new Promise((resolve, reject) => {
        const id = ++next;
        pending.set(id, message => message.error ? reject(new Error(JSON.stringify(message.error))) : resolve(message.result));
        socket.send(JSON.stringify({ id, method, params }));
    });
    await call("Page.enable");

    const evaluate=async expression=>{const value=await call('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true,userGesture:true});if(value.exceptionDetails)throw new Error(JSON.stringify(value.exceptionDetails));return value.result?.value;};
    const wait=expression=>until(()=>evaluate(`Boolean(${expression})`));
    const click=text=>evaluate(`Array.from(document.querySelectorAll('button')).find(b=>b.textContent.trim()===${JSON.stringify(text)}).click()`);
    const change=(selector,value)=>evaluate(`(()=>{const e=document.querySelector(${JSON.stringify(selector)});Object.getOwnPropertyDescriptor(e instanceof HTMLTextAreaElement?HTMLTextAreaElement.prototype:e instanceof HTMLSelectElement?HTMLSelectElement.prototype:HTMLInputElement.prototype,'value').set.call(e,${JSON.stringify(value)});e.dispatchEvent(new Event(e instanceof HTMLSelectElement?'change':'input',{bubbles:true}));})()`);
    await call('Page.navigate',{url:`http://127.0.0.1:${server.httpServer.address().port}/fixture`});
    await wait(`!!Array.from(document.querySelectorAll('button')).find(b=>b.textContent==='Tenant Settings') || document.querySelector('.brand-name')`);
    await run({ evaluate, wait, click, change, call, mediaRequests });
}



const options={skip:!browser||typeof WebSocket!=="function",timeout:45000};
const form=`form[aria-label="Studio Graphics settings"]`;
const models=`${form} fieldset fieldset`;

test('dynamic catalog edits models and defaults with one provider save',options,async t=>withLab(t,async({evaluate,wait,click,change})=>{
 await wait(`Array.from(document.querySelectorAll('button')).some(b=>b.textContent==='Tenant Settings')`);await click('Tenant Settings');
 await wait(`document.querySelector('${models} select')`);
 assert.match(await evaluate(`document.querySelector('${models}').textContent`),/Canvas A.*Canvas B.*Canvas C/s);
 assert.match(await evaluate(`document.querySelector('${models}').textContent`),/Deprecated/);
 await evaluate(`document.querySelectorAll('${models} input[type=checkbox]')[2].click()`);
 assert.equal(await evaluate(`document.querySelector('${models} select').value`),'');
 await change(`${models} select`,'canvas-a');await click('Save provider settings');
 await wait(`document.querySelector('${form} [role=status]')?.textContent==='Provider settings saved.'`);
 assert.equal(await evaluate('window.policy.default_model'),'canvas-a');
 assert.deepEqual(await evaluate('window.modelWrites[0].policy.enabled_models'),['canvas-a']);
 assert.equal(await evaluate('window.modelWrites[0].supplied'),false);
 await evaluate(`document.querySelector('${models} input[type=checkbox]').click()`);await click('Save provider settings');
 await wait('window.modelWrites.length===2');assert.equal(await evaluate('window.modelWrites[1].policy.enabled_models'),null);
}));

test('unconfigured provider accepts credentials and clears them after save',options,async t=>withLab(t,async({evaluate,wait,click,change,call})=>{
 const origin=await evaluate('location.origin');await call('Page.navigate',{url:origin+'/settings/tenant?missing=1'});
 const credential=`${form} input[type=password]`;
 await wait(`document.querySelector('${credential}')`);
 assert.match(await evaluate(`document.querySelector('${form}').textContent`),/Unconfigured.*Required credentials missing/s);
 await evaluate(`document.querySelector('${form} input[type=checkbox]').click()`);
 await change(credential,'local-browser-fixture-key');
 await click('Save provider settings');
 await wait(`document.querySelector('${form}').textContent.includes('Required credentials supplied')`);
 assert.equal(await evaluate(`document.querySelector('${credential}').value`),'');
 assert.equal(await evaluate('window.modelWrites[0].supplied'),true);
 await evaluate(`document.querySelector('${form} input[type=checkbox]').click()`);
 await click('Save provider settings');
 await wait(`document.querySelector('${form}').textContent.includes('Disabled')`);
 assert.equal(await evaluate('window.modelWrites[1].supplied'),false);
}));

test('member direct route never renders model governance controls',options,async t=>withLab(t,async({evaluate,wait,call})=>{
 const origin=await evaluate('location.origin');await call('Page.navigate',{url:origin+'/settings/tenant?member=1'});
 await wait(`document.querySelector('[role=alert]')?.textContent.includes('Tenant admin access required')`);
 assert.equal(await evaluate(`document.querySelector('${form}')`),null);
}));

test("Text Lab uses the tenant catalog, preserves drafts and safely copies and downloads results", options, async t =>
    withLab(t, async ({ evaluate, wait, click, change, call }) => {
        const origin = await evaluate("location.origin");
        await call("Page.navigate", { url: origin + "/fixture?text=1" });
        await wait("Array.from(document.querySelectorAll('button')).some(button => button.textContent === 'Text')");
        await click("Text");
        const form = ".text-generation-form";
        const select = `${form} select`;
        await wait(`document.querySelector('${form}')?.checkVisibility()`);
        assert.match(await evaluate(`document.querySelector('${select} option').textContent`), /Recommended default.*writer-one/);
        assert.match(await evaluate(`document.querySelector('${select}').textContent`), /Writer One.*Writer Two/);
        await change(`${form} textarea`, "Write a list");
        await change(`${form} label:nth-of-type(3) textarea`, "Preserved input");
        await change(select, "writer-two");
        const submit = `document.querySelector('${form} button')`;
        assert.equal(await evaluate(`${submit}.disabled`), true);
        assert.match(await evaluate(`document.querySelector('${form} [role=status]').textContent`), /between 20 and 64/);
        assert.deepEqual(await evaluate(`[...document.querySelectorAll('${form} textarea')].map(field => field.value)`),
            ["Write a list", "Preserved input"]);
        assert.equal(await evaluate(`document.querySelectorAll('${form} input[type=number]')[1].max`), "12");
        await evaluate(`[...document.querySelectorAll('${form} details')].at(-1).open = true`);
        await change(`${form} input[type=number]`, "32");
        await change(`${form} label:nth-of-type(4) select`, "json");
        await wait(`document.querySelector('${form} pre')?.textContent.includes('points')`);
        await evaluate(`${submit}.click(); ${submit}.click()`);
        await wait("window.textCalls.length === 1");
        assert.equal(await evaluate(`${submit}.disabled`), true);
        assert.match(await evaluate("window.textCalls[0].key"), /^[a-f0-9-]{36}$/);
        assert.deepEqual(await evaluate("window.textCalls[0].body"), { task_instructions: "Write a list",
            user_input: "Preserved input", model: "writer-two", mode: "json", schema_id: "list", max_output_tokens: 32, timeout_seconds: 10 });
        await evaluate("window.finishText()");
        const output = "[aria-label='Generated text'] pre";
        await wait(`document.querySelector(${JSON.stringify(output)})`);
        assert.match(await evaluate(`document.querySelector(${JSON.stringify(output)}).textContent`), /<img src=x/);
        assert.equal(await evaluate(`document.querySelector(${JSON.stringify(output + " img")})`), null);
        assert.match(await evaluate("document.querySelector('.text-generation-metadata').textContent"), /Input tokensUnknownOutput tokens0/);
        await evaluate(`
            Object.defineProperty(navigator, 'clipboard', {value:{writeText: async value => { window.copied = value; }}});
            URL.createObjectURL = blob => { window.downloaded = blob; return 'blob:fixture'; };
            HTMLAnchorElement.prototype.click = function () {window.downloadName = this.download;};
        `);
        await click("Copy result");
        await wait("window.copied");
        assert.deepEqual(await evaluate("JSON.parse(window.copied)"), { points: ["<img src=x onerror=alert(1)>"] });
        await click("Download JSON");
        assert.equal(await evaluate("window.downloadName"), "generation.json");
        assert.equal(await evaluate("window.downloaded.text()"), await evaluate("window.copied"));
        await change(`${form} label:nth-of-type(4) select`, "text");
        await change(select, "");
        await click("Generate text");
        await wait("window.textCalls.length === 2");
        assert.equal(await evaluate("window.textCalls[1].body.model"), undefined);
        assert.equal(await evaluate("window.textCalls[1].body.schema_id"), undefined);
        await evaluate("window.finishText()");
        await wait(`document.querySelector(${JSON.stringify(output)})?.textContent === 'Plain result'`);
        await click("Download TXT");
        assert.equal(await evaluate("window.downloadName"), "generation.txt");
        await evaluate("window.textFailure = true");
        await click("Generate text");
        await wait("window.textCalls.length === 3");
        await evaluate("window.finishText()");
        await wait("Array.from(document.querySelectorAll('[role=alert]')).some(item => item.textContent.includes('before the output was complete'))");
        assert.equal(await evaluate("window.textCalls.length"), 3);
    }));

test("Tenant Settings saves text enablement and default together", options, async t =>
    withLab(t, async ({ evaluate, wait, click, change, call }) => {
        const origin = await evaluate("location.origin");
        await call("Page.navigate", { url: origin + "/settings/tenant?text=1" });
        const textModels = `${models}:has(select option[value=writer-two])`;
        await wait(`document.querySelector('${textModels}')`);
        assert.match(await evaluate(`document.querySelector('${textModels}').textContent`), /Text models.*Writer One.*Recommended.*Writer Two/s);
        await evaluate(`document.querySelectorAll('${textModels} input')[1].click()`);
        await change(`${textModels} select`, "writer-two");
        await click("Save provider settings");
        await wait("window.modelWrites.length === 1");
        assert.deepEqual(await evaluate("window.modelWrites[0].text"), {
            enabled_models: ["writer-two"], default_model: "writer-two",
        });
        assert.equal(await evaluate("window.modelWrites[0].policy"), undefined);
        await wait(`document.querySelector('${textModels} select')?.value === 'writer-two'`);
        await evaluate(`document.querySelectorAll('${textModels} input')[1].click()`);
        assert.match(await evaluate(`document.querySelector('${textModels} [role=status]').textContent`), /configured default is disabled/);
        await click("Save provider settings");
        await wait("window.modelWrites.length === 2");
        assert.deepEqual(await evaluate("window.modelWrites[1].text"), {
            enabled_models: [], default_model: "writer-two",
        });
    }));
