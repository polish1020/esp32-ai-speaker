import test from 'node:test'
import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { randomBytes } from 'node:crypto'
import { mkdtempSync, writeFileSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { createServer } from 'node:net'
import { once } from 'node:events'
import { setTimeout as wait } from 'node:timers/promises'
import { Client } from '@modelcontextprotocol/sdk/client/index.js'
import { StdioClientTransport } from '@modelcontextprotocol/sdk/client/stdio.js'

test('official SDK → stdio → private socket → device simulator', {timeout:16000},async t=>{
  const dir=mkdtempSync(join(tmpdir(),'speaker-'))
  const portServer = createServer().listen(0,'127.0.0.1')
  await once(portServer,'listening')
  const port=portServer.address().port
  portServer.close()
  const env={SPEAKER_PORT:String(port),SPEAKER_SOCKET:join(dir,'tools.sock'),
    SPEAKER_TARGET:'simulator',SPEAKER_KEY_FILE:join(dir,'key'),
    SPEAKER_URL:'ws://127.0.0.1:'+port+'/speaker/v1'}
  writeFileSync(env.SPEAKER_KEY_FILE,randomBytes(32).toString('hex'))
  const service = spawn(process.execPath,['server.mjs'],{env,stdio:'inherit'})
  const client = new Client({name:'integration-test',version:'1'})
  let sim
  t.after(async()=>{
    sim?.kill()
    await client.close()
    service.kill()
    rmSync(dir,{recursive:true,force:true})
  })
  await client.connect(new StdioClientTransport({command:process.execPath,args:['mcp.mjs'],env}))
  assert.deepEqual((await client.listTools()).tools.map(x=>x.name).sort(),
    ['get_status','set_brightness','set_volume','stop'])
  const call=async(name,args={})=>{
    const x=await client.callTool({name,arguments:args})
    const result=JSON.parse(x.content[0].text)
    assert.equal(x.isError,!result.ok)
    return result
  }
  assert.equal((await call('get_status')).error,'offline')
  sim=spawn(process.execPath,['simulator.mjs'],{env,stdio:'inherit'})
  for(let i=0;i<60;i++) {
    if((await call('get_status')).ok) break
    await wait(80)
  }
  assert.equal((await call('set_volume',{value:0})).volume,0)
  assert.equal((await call('set_brightness',{value:5})).brightness,5)
  assert.equal((await call('stop')).state,'Idle')
  assert.deepEqual(await call('get_status'),{target:'simulator',ok:true,volume:0,
    brightness:5,state:'Idle',provider:'doubao'})
})
