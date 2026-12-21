import {applyProfile} from './profile.mjs'
import {subscribe} from './stream.mjs'
import {voiceTurn} from './voice.mjs'
import net from 'node:net'
import fs from 'node:fs'
import { randomUUID } from 'node:crypto'

export const name = 'dsh-session-bridge'
export const inject = ['sessionController', 'agents', 'agentPresets', 'llm', 'sessions', 'workspaceRegistry']
const home = process.env.DSH_BRIDGE_HOME || process.env.HOME + '/.lx06-host'
const sock = home + '/voice.sock'
const binding = home + '/workspace-session.json'
const cwd = process.env.DSH_BRIDGE_WORKSPACE || process.env.HOME + '/xiaodou'
const title = process.env.DSH_BRIDGE_TITLE || '小豆'
const preset = 'standard'

function check(ok, code) {
  if (!ok) throw Object.assign(new Error(code), {safe: code})
}

async function open(ctx) {
  const api = ctx.sessionController
  const workspace = await ctx.workspaceRegistry.resolveByPath(cwd) ?? await ctx.workspaceRegistry.create(cwd, title)
  check(workspace, 'workspace')
  let id, settings
  if (fs.existsSync(binding)) {
    settings = JSON.parse(fs.readFileSync(binding, 'utf8'))
    id = settings.sessionId
    check(id && workspace.sessionIds.includes(id) && !ctx.workspaceRegistry.archivedSessionIds.includes(id), 'binding')
  } else {
    const created = await api.create({workspaceId: workspace.id, agentPreset: preset})
    id = created.sessionId
    check(id && created.agentPreset === preset, 'preset-create')
    await api.rename({sessionId:id, title})
    await ctx.sessions.flush(ctx.agents.get(id).session)
    fs.writeFileSync(binding+'.tmp', JSON.stringify({sessionId:id}), {mode:0o600})
    fs.renameSync(binding+'.tmp', binding)
  }
  if (!ctx.agents.get(id)) await api.rename({sessionId:id, title})
  const agent = ctx.agents.get(id)
  check(agent && ctx.agentPresets.presetForSession(agent.session) === preset, 'preset')
  check(agent.status === 'idle', 'busy')
  if (settings) await applyProfile(ctx, agent, settings)
  return agent
}

async function run(ctx, req, signal, io) {
  const agent = await open(ctx)
  signal.throwIfAborted()
  const sessionId = agent.id
  if (req.op === 'status') {
    const tools = agent.ctx.tools.getAll(agent).map(t=>t.name).sort()
    return {sessionId, pid:process.pid, preset, cwd:agent.session.header.cwd, tools,
      model:agent.model.current()?.model,provider:agent.model.current()?.provider,
      reasoningEffort:agent.model.current()?.reasoningEffort}
  }
  check(typeof req.question === 'string' && req.question.trim(), 'question')
  const requestId = randomUUID()
  let owned = false, finished = false, bad = false, text = ''
  const stream = req.stream === true ? subscribe(agent,
    ()=>owned && !bad && !finished && !signal.aborted,io.emit,req.voice===true) : null
  const off = agent.ctx.on('session/event', (session, ev) => {
    if (session !== agent.session || finished) return
    if (ev.type === 'user/message') {
      if (ev.data.source?.rpcId === requestId) owned = true
      else if (['user','retry'].includes(ev.data.source?.kind)) bad = true
    }
    if (owned && ev.type === 'tool/call') stream?.reset()
    if (owned && ev.type === 'assistant/message') {
      text = ev.data.message.content.filter(c => c.type === 'text').map(c => c.text).join('').trim()
    }
    if (owned && ev.type === 'turn/end') {
      finished = true
      if (ev.data.reason?.kind !== 'completed') bad = true
    }
  })
  const detach = req.voice === true ? voiceTurn(agent,requestId,io) : ()=>{}
  const cancel = () => {
    if (owned && !finished && !bad) Promise.resolve(ctx.sessionController.cancel({sessionId})).catch(()=>{})
  }
  try {
    await ctx.sessionController.prompt({sessionId,requestId,mode:'queue',clientTimeZone:'Asia/Shanghai',
      content:[{type:'text',text:req.question}]}, signal)
    signal.addEventListener('abort', cancel, {once:true})
    if (signal.aborted) cancel()
    // A slow tool or a pending approval can outlive the speaker connection.
    let notice
    const done = await Promise.race([
      agent.whenIdle().then(() => true),
      new Promise(resolve => { notice = setTimeout(() => resolve(false), req.voice ? 300000 : 38000) })
    ]).finally(() => clearTimeout(notice))
    if (!done) return {answer:'任务还在处理中，请在网页小豆会话里查看进度或确认操作。'}
    await ctx.sessions.flush(agent.session)
    check(owned, 'ownership')
    check(finished && !bad && text, 'response')
    return {answer:text,model:agent.model.current()?.model}
  } finally {
    signal.removeEventListener('abort',cancel)
    stream?.off()
    detach()
    off()
  }
}

export function apply(ctx) {
  fs.mkdirSync(home,{mode:0o700,recursive:true})
  if (fs.existsSync(sock) && fs.lstatSync(sock).isSocket()) fs.unlinkSync(sock)
  let busy = false
  const clients = new Set()
  const server = net.createServer(client => {
    const ctrl = new AbortController()
    clients.add(client)

    const timer=setTimeout(()=>client.destroy(),310000)
    let waiter, buffer='', started=false, notice
    const close=()=>{
      clearTimeout(timer)
      clients.delete(client)
      ctrl.abort()
    }
    client.once('close',close)
    client.on('error',()=>client.destroy())
    const send=value=>{
      if (!client.destroyed && !client.writableEnded) client.write(JSON.stringify(value)+'\n')
    }
    function ask(prompt,signal){
      return new Promise((resolve,reject)=>{
        const id=randomUUID()
        const done=(fn,value)=>{
          ctrl.signal.removeEventListener('abort',abort)
          signal?.removeEventListener('abort',abort)
          waiter=undefined
          fn(value)
        }
        const abort=()=>done(reject,new Error('interrupted'))
        if(ctrl.signal.aborted||signal?.aborted)return abort()
        waiter={id, receive:phrase=>done(resolve,phrase)}
        ctrl.signal.addEventListener('abort',abort,{once:true})
        signal?.addEventListener('abort',abort,{once:true})
        send({ask:prompt,id})
      })
    }
    async function handle(req){
      if(started){
        if(waiter && req.id===waiter.id && typeof req.speech==='string')waiter.receive(req.speech)
        else client.destroy()
        return
      }
      started=true
      if(busy){send({answer:'上一个任务还在处理。'});client.end();return}
      busy=true
      try{
        const result=await run(ctx,req,ctrl.signal,{
          signal:ctrl.signal, question:req.question, ask, emit:send,
          progress:progress=>send({progress}),
          cancel:line=>{notice=line;ctrl.abort()}
        })
        send(notice?{answer:notice}:result)
      }catch(e){
        if(notice)send({answer:notice})
        else if(e.safe==='busy')send({answer:'会话正在处理任务，请稍后再试。'})
        else{
          const code=e.safe||String(e.code||e.name).replace(/[^a-zA-Z0-9_/-]/g,'').slice(0,48)
          console.warn('[dsh-session-bridge]',code)
          send({error:code})
        }
      }finally{busy=false;client.end()}
    }
    client.setEncoding('utf8')
    client.on('data',chunk=>{
      buffer+=chunk
      if(buffer.length>65536)return client.destroy()
      let idx
      while((idx=buffer.indexOf('\n'))>=0){
        const line=buffer.slice(0,idx)
        buffer=buffer.slice(idx+1)
        try{const r=JSON.parse(line); if(!r||typeof r!=='object')return client.destroy();void handle(r)}
        catch{client.destroy();return}
      }
    })
  })
  server.on('error',e=>console.warn('[dsh-session-bridge] socket',e.code))
  server.listen(sock,()=>fs.chmodSync(sock,0o600))
  ctx.on('dispose',()=>{server.close(); for (const client of clients) client.destroy()})
}
