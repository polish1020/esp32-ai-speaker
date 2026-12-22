import { selectedVoice } from './choice.js'
import { animate } from './orb.js'
import { Player } from './playback.js'

const $ = id=>document.getElementById(id)
const icon = (button,id)=>$(button).querySelector('use').setAttribute('href','#'+id)
const clock = ()=>new Date().toTimeString().slice(0,8)
const captions='conversation.item.input_audio_transcription.'
const idleMs=45000
const locked=()=>!!live && !$('chatView').hidden && !['listening','armed'].includes(stage)
const messages={
  PLAN_DISABLED:'请检查火山语音套餐权限', HARNESS:'小豆会话暂时不可用', SPEECH_DENIED:'语音服务拒绝了请求',
  LIMIT:'已到 30 分钟连接上限，请重新开启', ASR_CLOSED:'语音识别已断开，请重新开启',
  VOICE_ERROR:'语音处理失败，请重新开启', NotAllowedError:'请在浏览器中允许本站使用麦克风',
  NotFoundError:'没有找到麦克风', NotReadableError:'麦克风不可用，请检查系统权限或其他应用',
  NetworkError:'无法连接语音服务，请检查网络和 DSH 登录状态'
}
let live=null, stage='idle', turns=0, cuts=0
function log(text) {
  const row=document.createElement('p')
  const time=document.createElement('time')
  time.textContent=clock()
  row.append(time,document.createTextNode(text))
  $('logs').append(row)
  if($('logs').childElementCount>160) $('logs').firstChild.remove()
  $('logs').scrollTop=$('logs').scrollHeight
}
function tab(showChat) {
  $('chatTab').setAttribute('aria-pressed',showChat)
  $('logTab').setAttribute('aria-pressed',!showChat)
  $('chatView').hidden=!showChat
  $('logs').hidden=showChat
  $('clear').disabled=locked()
  const view=showChat?$('chatView'):$('logs')
  view.scrollTop=view.scrollHeight
}
function line(me) {
  const el=document.createElement('article')
  if(me) el.className='me partial'
  const head=document.createElement('div')
  const time=document.createElement('time')
  time.textContent=clock()
  head.append(me?'我':'小豆',time)
  const p=document.createElement('p')
  el.append(head,p)
  $('empty').hidden=true
  $('chatList').append(el)
  if($('chatList').childElementCount>100) $('chatList').firstChild.remove()
  return {
    write(text,append=false) {
      p.textContent=(append?p.textContent:'')+text
      $('chatView').scrollTop=$('chatView').scrollHeight
    },
    finish(){el.classList.remove('partial')},
    mark(){
      const badge=document.createElement('em')
      badge.textContent='已打断'
      head.append(badge)
    }
  }
}
function state(next,title,hint,label) {
  stage=next
  $('title').textContent=title
  $('hint').textContent=hint
  $('state').textContent=label
  document.body.classList.toggle('live',!!live)
  $('start').querySelector('span').textContent=live?'结束对话':'开启麦克风'
  icon('start',live?'square':'mic')
  $('clear').disabled=locked()
  $('cut').disabled=!['working','speaking'].includes(next)
  $('touch').disabled=next!=='armed'
  $('mode').disabled=!!live
  for (const id of ['voice','library']) {
    if (live) $(id).removeAttribute('href')
    else $(id).href='voices.html'
    $(id).title=live?'请先结束对话再切换音色':'试听并切换音色'
  }
  if (!live) showVoice()
}
function tick() {
  if(!live) return
  const sec=Math.floor((performance.now()-live.start)/1000)
  $('timer').textContent=[Math.floor(sec/60),sec%60].map(n=>String(n).padStart(2,'0')).join(':')
  if(live.until) {
    const left=Math.ceil((live.until-performance.now())/1000)
    if(left<=0) return end('已自动结束','45 秒内没有新的对话，麦克风已关闭')
    if(left<=10) $('hint').textContent='继续说话，或等 '+left+' 秒自动结束'
  }
}
setInterval(tick,250)
function listening(s) {
  s.until=performance.now()+idleMs
  state('listening','我在听','直接说话，随时可以打断我','聆听中')
}
function end(title='对话已结束',hint='麦克风已关闭，可以再次开启') {
  const s=live
  if(!s) return
  live=null
  clearTimeout(s.timeout)
  s.player?.clear()
  s.stream?.getTracks().forEach(t=>t.stop())
  s.mic?.disconnect()
  s.ctx?.close().catch(()=>{})
  if(s.ws?.readyState===WebSocket.OPEN) s.send({type:'session.close'})
  s.ws?.close()
  log(title+' · '+hint)
  state('idle',title,hint,'待机')
}
function interrupt(s,reason) {
  if(!['speaking','working'].includes(stage)) return
  s.player.clear()
  s.answer?.mark()
  s.answer=null
  s.response=null
  s.first=false
  $('cuts').textContent=++cuts
  log(reason+' · 已清空播放队列')
  listening(s)
}
function receive(s,m) {
  const now=performance.now()
  const since=()=>Math.round(now-s.final)+' ms'
  if(m.type==='error') return end('连接已结束',messages[m.code]||'语音服务暂时不可用')
  if(m.type==='session.created') {
    clearTimeout(s.timeout)
    s.ready=true
    s.until=now+idleMs
    log('识别就绪 · '+Math.round(now-s.begin)+' ms')
    state('armed','说「小豆」唤醒我','也可以轻触光球，直接开始对话','等待唤醒')
    if($('mode').value==='direct') s.send({type:'lab.wake'})
  } else if(m.type==='lab.awake') {
    log('已唤醒 · 连续对话开启')
    listening(s)
  } else if(m.type==='lab.stopped') {
    interrupt(s,'语音暂停')
    s.skip=false
    s.question?.write('暂停')
    s.question?.finish()
    s.question=null
    listening(s)
  } else if(s.skip) return
  else if(m.type===captions+'started') {
    interrupt(s,'语音打断')
    s.response=null
    s.answer=null
    s.until=now+330000
    log('检测到讲话')
    state('recognizing','我在听','正在识别你的声音…','识别中')
  } else if(m.type===captions+'delta') {
    s.question??=line(true)
    s.question.write(m.delta)
  } else if(m.type===captions+'completed') {
    s.question??=line(true)
    s.question.write(m.transcript)
    s.question.finish()
    s.question=null
    s.final=now
    $('latency').textContent='—'
    log('识别定稿')
    const cmd=m.transcript.replace(/[。！？?!]$/,'')
    if(['音量调高','音量调低'].includes(cmd)) {
      $('volume').value=Number($('volume').value)+(cmd==='音量调高'?10:-10)
      volume()
      log('音量 '+$('volume').value+'%')
    } else if(/^(切换到(豆包|我的助手|小豆)|屏幕调亮|屏幕调暗)$/.test(cmd)) {
      log('模拟页仅连接小豆，不切换服务或调节屏幕')
    }
    listening(s)
  } else if(m.type==='agent.working') {
    $('turns').textContent=++turns
    s.until=now+330000
    s.first=true
    state('working','让我想想','正在等小豆回复，可以直接插话','思考中')
    log('已提交给 DSH')
  } else if(m.type==='response.output_text.delta') {
    if(s.response!==m.response_id || !s.answer) {
      s.player.clear()
      s.response=m.response_id
      s.answer=line(false)
      log('收到回复文本 · 定稿后 '+since())
    }
    s.answer.write(m.delta,true)
  } else if(m.type==='response.output_audio.delta' && m.response_id===s.response) {
    const delay=s.player.append(m.delta)
    s.until=now+330000
    if(s.first) {
      s.first=false
      $('latency').textContent=((now-s.final+delay)/1000).toFixed(2)
      log('首包音频 · 定稿后 '+since())
    }
    if(stage!=='speaking') state('speaking','小豆正在说话','直接开口打断，或按「打断」','播报中')
  } else if(m.type==='response.output_audio.done' && m.response_id===s.response) {
    s.player.finish(()=>{
      if(live!==s || s.response!==m.response_id) return
      if(m.end_session && !m.progress) {
        // An interruption near the last syllable may still be in ASR transit.
        setTimeout(()=>{
          if(live===s && s.response===m.response_id) end()
        },350)
        return
      }
      s.response=null
      s.answer=null
      if(m.progress) {
        log('进度播报结束 · 任务仍在执行')
        state('working','还在处理中','可以直接插话','思考中')
      } else {
        log('播放结束 · 开始 45 秒等待')
        listening(s)
      }
    })
  }
}
function volume() {
  if(live?.gain) live.gain.gain.value=Number($('volume').value)/100
}
async function start() {
  if(live) return end()
  $('login').hidden=true
  const s=live={start:performance.now(),level:0,voice:showVoice()}
  state('connecting','正在准备','请允许浏览器使用麦克风','连接中')
  try {
    if(!isSecureContext || !navigator.mediaDevices?.getUserMedia || !window.AudioWorkletNode)
      return end('浏览器不支持','请用最新版 Chrome 或 Safari 打开 HTTPS 页面')
    const ctx=s.ctx=new AudioContext({latencyHint:'interactive'})
    await ctx.resume()
    if(live!==s) return
    const login=await fetch('/',{cache:'no-store',signal:AbortSignal.timeout(7000)})
    login.body?.cancel()
    if(live!==s) return
    if([401,403].includes(login.status)) {
      $('login').hidden=false
      return end('请先登录 DSH','请在这个浏览器里登录你的 DSH 管理账号')
    }
    if(!login.ok) return end('DSH 暂时不可用','请稍后重新连接')
    const stream=await navigator.mediaDevices.getUserMedia({audio:{
      channelCount:1,echoCancellation:true,noiseSuppression:true,autoGainControl:true
    }})
    if(live!==s) return stream.getTracks().forEach(t=>t.stop())
    s.stream=stream
    const track=stream.getAudioTracks()[0]
    track.onended=()=>{if(live===s) end('麦克风已断开','请检查设备后重新开启')}
    log('麦克风就绪 · '+ctx.sampleRate+' Hz · 回声消除'+(track.getSettings().echoCancellation?'已开启':'未确认'))
    await ctx.audioWorklet.addModule('./mic.js')
    if(live!==s) return
    s.gain=ctx.createGain()
    volume()
    s.meter=ctx.createAnalyser()
    s.meter.fftSize=256
    s.samples=new Float32Array(256)
    s.gain.connect(s.meter).connect(ctx.destination)
    s.player=new Player(ctx,s.gain)
    const mic=s.mic=new AudioWorkletNode(ctx,'box-mic')
    ctx.createMediaStreamSource(stream).connect(mic)
    mic.connect(ctx.destination) // processor outputs silence
    if(document.hidden) return end()
    s.begin=performance.now()
    const ws=s.ws=new WebSocket(new URL('live',location.href).href.replace(/^http/,'ws'))
    s.send=m=>ws.send(JSON.stringify(m))
    s.timeout=setTimeout(()=>{if(live===s) end('连接超时','请检查网络后重试')},15000)
    $('hint').textContent='正在连接豆包语音和小豆会话…'
    ws.onopen=()=>{
      if(live!==s) return
      log('语音连接已建立 · '+$('voiceName').textContent)
      s.send({type:'session.create',voice:s.voice.index})
    }
    ws.onmessage=e=>{if(live===s) receive(s,JSON.parse(e.data))}
    ws.onclose=()=>{if(live===s) end('连接已断开','请检查网络、DSH 登录或其他设备是否正在使用语音')}
    mic.port.onmessage=({data})=>{
      if(live!==s || !s.ready || ws.readyState!==WebSocket.OPEN) return
      if(ws.bufferedAmount>64000) return end('网络拥堵','已停止发送音频，请重新连接')
      let power=0
      for(const x of data) power+=x*x
      s.level=Math.min(1,Math.sqrt(power/data.length)/2600)
      s.send({type:'input_audio_buffer.append',audio:btoa(String.fromCharCode(...new Uint8Array(data.buffer)))})
    }
  } catch(e) {
    if(live===s) end('暂时无法开启',messages[e.name]||'请检查浏览器、麦克风权限和网络后重试')
  }
}
$('start').onclick=start
$('touch').onclick=()=>live?.send({type:'lab.wake'})
$('cut').onclick=()=>{
  if(!live || $('cut').disabled) return
  live.skip=true
  interrupt(live,'手动打断')
  live.send({type:'lab.stop'})
}
$('settings').onclick=()=>$('options').showModal()
$('dismiss').onclick=()=>$('options').close()
$('volume').oninput=volume
function showVoice() {
  const v=selectedVoice()
  $('voiceName').textContent=v.name
  $('voice').textContent=v.name+'  ·  试听与选择 →'
  return v
}
showVoice()
for (const evt of ['pageshow','storage']) window.addEventListener(evt,()=>{ if(!live) showVoice() })
$('mode').onchange=()=>{$('hint').textContent=$('mode').value==='word'?'开启麦克风后，说「小豆」唤醒我':'开启麦克风后直接说话'}
$('chatTab').onclick=()=>tab(true)
$('logTab').onclick=()=>tab(false)
$('clear').onclick=()=>{
  if(!$('logs').hidden) { $('logs').replaceChildren(); log('本页日志已清空'); return }
  $('chatList').replaceChildren()
  $('empty').hidden=false
  if(live) {live.answer=null; live.question=null}
  turns=cuts=0
  $('turns').textContent=$('cuts').textContent='0'
  $('latency').textContent='—'
}
window.addEventListener('pagehide',()=>end())
document.addEventListener('visibilitychange',()=>{if(document.hidden && live?.stream) end('页面已切到后台','麦克风已关闭，点击重新开启')})
log('页面就绪 · 麦克风未开启')
animate($('orb'),()=>{
  let level=live?.level||0
  if(live?.meter && stage==='speaking') {
    live.meter.getFloatTimeDomainData(live.samples)
    level=Math.max(level,...live.samples.map(Math.abs))
  }
  return {level,active:!!live}
})
