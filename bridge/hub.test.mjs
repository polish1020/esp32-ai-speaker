import test from 'node:test'
import assert from 'node:assert/strict'
import { randomBytes } from 'node:crypto'
import { once } from 'node:events'
import { WebSocket } from 'ws'
import { createHub } from './hub.mjs'
import { tools, route, status as statusSchema } from './protocol.mjs'

const status = { name: 'get_status', arguments: {} }
const snapshot = { volume: 30, brightness: 55, state: 'Idle', provider: 'doubao' }

async function fixture(t, timeout = 500) {
  const token = randomBytes(32).toString('hex')
  const hub = createHub({ target: 'simulator', token, timeout, log() {} })
  hub.http.listen(0,'127.0.0.1')
  await once(hub.http,'listening')
  t.after(() => hub.close())
  function open(key = token) {
    return new WebSocket('ws://127.0.0.1:' + hub.http.address().port + route,
      { headers: { Authorization:'Bearer ' + key } })
  }
  async function connect(capabilities = Object.keys(tools)) {
    const ws = open()
    await once(ws, 'open')
    ws.send(JSON.stringify({ type:'hello', version:1, tools:capabilities,
      session:randomBytes(16).toString('hex') }))
    ws.ping()
    await once(ws, 'pong')
    return ws
  }
  return { ...hub, open, connect }
}

async function next(ws) {
  return JSON.parse((await once(ws,'message'))[0])
}
function reply(ws, {id, session}, result=snapshot) {
  ws.send(JSON.stringify({session,id,ok:true,result}))
}

test('auth, duplicate connection, offline, unsupported and malformed calls', async t => {
  const h = await fixture(t)
  assert.equal((await h.call(status)).error,'offline')
  assert.match((await once(h.open('bad'),'error'))[0].message,/401/)
  await h.connect(['get_status'])
  assert.match((await once(h.open(),'error'))[0].message,/409/)
  assert.equal((await h.call({name:'stop',arguments:{}})).error,'unsupported')
  for (const [name,args] of [['set_volume',{value:-1}],['set_volume',{value:101}],
    ['set_brightness',{value:4}],['set_brightness',{value:42.1}],['set_volume',{value:'7'}],
    ['get_status',{url:'ignored'}],['ota',{}],['eval',{}],['__proto__',{}]]) {
    assert.equal((await h.call({name,arguments:args})).error,'invalid')
  }
})

test('serialize, ignore previous ids and check applied values',async t => {
  const h=await fixture(t)
  const ws=await h.connect()
  const a=h.call(status)
  const b=h.call({name:'set_volume',arguments:{value:99}})
  const first=await next(ws)
  reply(ws,first)
  assert.deepEqual(await a,{target:'simulator',ok:true,...snapshot})
  const second=await next(ws)
  reply(ws,first)
  reply(ws,second)
  assert.equal((await b).error,'not_applied')
})

test('wrong session and untrusted reply fields are never forwarded',async t => {
  const h=await fixture(t)
  let ws=await h.connect()
  const a=h.call(status)
  reply(ws,{...await next(ws), session:'0'.repeat(32)})
  assert.equal((await a).error,'disconnected')
  ws=await h.connect()
  const b=h.call(status)
  reply(ws,await next(ws),{...snapshot, secret:'do not pass arbitrary data'})
  assert.equal((await b).error,'disconnected')
})

test('disconnect cancels queued controls; clean reconnect',async t=>{
  const h=await fixture(t)
  const ws=await h.connect()
  const a=h.call(status), b=h.call({name:'stop',arguments:{}})
  await next(ws)
  ws.terminate()
  assert.equal((await a).error,'disconnected')
  assert.equal((await b).error,'disconnected')
  const ws2=await h.connect()
  const check=h.call(status)
  const fresh=await next(ws2)
  assert.equal(fresh.id,1)
  assert.equal(fresh.name,'get_status')
  reply(ws2,fresh)
  assert.equal((await check).ok,true)
})

test('timeout and cancellation never report success',async t=>{
  for (const abort of [true,false]) {
    const h=await fixture(t,120)
    const ws=await h.connect()
    const controller=new AbortController()
    const request=h.call(status,controller.signal)
    await next(ws)
    if(abort) controller.abort()
    assert.equal((await request).error,abort?'cancelled':'timeout')
  }
})

test('local provider shares the device status contract', () => {
  assert.ok(statusSchema.safeParse({...snapshot, provider: 'local'}).success)
  assert.ok(!statusSchema.safeParse({...snapshot, provider: 'untrusted'}).success)
})
