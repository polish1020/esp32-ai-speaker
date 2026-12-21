import {test} from 'node:test'
import assert from 'node:assert/strict'
import {applyProfile} from './profile.mjs'

function fixture() {
  let selected = {provider:'ark-plan', model:'deepseek-v4.1-flash'}
  const writes = []
  const agent = {id:'a', status:'idle', session:{}, model:{
    current:()=>selected, select:s=>{writes.push(s); selected=s}
  }}
  const ctx = {llm:{resolveCallConfig:async()=>{}},sessions:{flush:async s=>assert.equal(s,agent.session)}}
  return {ctx, agent, writes, binding:{sessionId:'a',xiaodouThinking:'off'}}
}

test('opt in only the bound idle session, persist once and restore original route', async()=>{
  const {ctx,agent,binding,writes}=fixture()
  await applyProfile(ctx,agent,{sessionId:'a'})
  await assert.rejects(applyProfile(ctx,agent,{...binding,sessionId:'b'}))
  agent.status='running'
  await assert.rejects(applyProfile(ctx,agent,binding))
  assert.equal(writes.length,0)
  agent.status='idle'
  await applyProfile(ctx,agent,binding)
  await applyProfile(ctx,agent,binding)
  assert.deepEqual(writes,[{provider:'ark-xiaodou',model:'deepseek-v4.1-flash',reasoningEffort:'off'}])
  await applyProfile(ctx,agent,{...binding,xiaodouThinking:'default'})
  assert.deepEqual(writes[1],{provider:'ark-plan',model:'deepseek-v4.1-flash'})
})
test('invalid route or unrelated model does not alter the selection', async()=>{
  const {ctx,agent,binding,writes}=fixture()
  ctx.llm.resolveCallConfig=async()=>{throw Error('unavailable')}
  await assert.rejects(applyProfile(ctx,agent,binding))
  agent.model.current=()=>({provider:'ark-plan',model:'another-model'})
  await applyProfile(ctx,agent,binding)
  assert.equal(writes.length,0)
})
