import {catalog} from './catalog.js'
import {selectedVoice,selectVoice} from './choice.js'

const $=id=>document.getElementById(id)
const example={
  中文:'你好呀，我是小豆。今天过得怎么样？要不要听我讲一个星星的故事？',
  日语:'こんにちは。今日はどんな一日でしたか？ 星のお話をしましょうか。',
  韩语:'안녕하세요. 오늘 하루는 어땠어요? 별 이야기를 들려드릴까요?',
  西班牙语:'Hola, ¿qué tal tu día? ¿Quieres escuchar un cuento sobre las estrellas?',
  印尼语:'Halo, bagaimana harimu? Mau mendengar cerita tentang bintang?',
  巴西葡萄牙语:'Olá, como foi o seu dia? Quer ouvir uma história sobre as estrelas?',
  泰语:'สวัสดี วันนี้เป็นอย่างไรบ้าง อยากฟังเรื่องราวของดวงดาวไหม',
  越南语:'Xin chào, hôm nay bạn thế nào? Bạn muốn nghe chuyện về các vì sao không?',
  俄语:'Привет! Как прошёл твой день? Хочешь послушать историю о звёздах?',
  马来语:'Hai, apa khabar hari ini? Mahu dengar cerita tentang bintang?',
  菲律宾语:'Kumusta ang araw mo? Gusto mo bang makinig sa kuwento tungkol sa mga bituin?',
  法语:'Bonjour, comment s’est passée ta journée ? Tu veux écouter une histoire sur les étoiles ?',
  意大利语:'Ciao, com’è andata la giornata? Vuoi ascoltare una storia sulle stelle?',
  阿拉伯语:'مرحبًا، كيف كان يومك؟ هل تريد سماع قصة عن النجوم؟',
  德语:'Hallo, wie war dein Tag? Möchtest du eine Geschichte über die Sterne hören?'
}
function promptFor(v){
  const lang=v.language.split('（')[0]
  return example[lang==='墨西哥西语'?'西班牙语':lang] || 'Hi there! How was your day? Would you like to hear a story about the stars?'
}
const current=selectedVoice(), cache=new Map(), tested=new Set(), failed=new Set()
let voice=current, filter='all', page=0, ctx, source, pending, custom=false, generation=0
const favorites=new Set()
try {
  for(const id of JSON.parse(localStorage.getItem('xiaodou.lab.favorites')||'[]')) favorites.add(id)
} catch {}
const ordered=[...catalog].sort((a,b)=>rank(a)-rank(b))
function rank(v){
  if(v===current)return -1
  const i=[8,1,7,0,9,10,2,3,4,5,6].indexOf(v.index)
  return i<0?v.index+20:i
}
for(const lang of new Set(catalog.map(v=>v.language))) $('language').add(new Option(lang))
for(const tag of new Set(catalog.flatMap(v=>v.tags))) $('scene').add(new Option(tag))
$('current').textContent=current.name
$('total').textContent=catalog.length+' 款'
$('phrase').value=promptFor(voice)
function detail(v){return v.gender+' · '+v.language}
function symbol(v){return v===voice && pending?'…':v===voice && source?'Ⅱ':'▶'}
function favorite(v,btn){
  if(favorites.has(v.id)) favorites.delete(v.id)
  else favorites.add(v.id)
  try {localStorage.setItem('xiaodou.lab.favorites',JSON.stringify([...favorites]))} catch {}
  if(filter==='fav') render()
  else paintHeart(btn,v)
}
function paintHeart(btn,v){
  const fav=favorites.has(v.id)
  btn.textContent=fav?'♥':'♡'
  btn.setAttribute('aria-pressed',fav)
  btn.setAttribute('aria-label',(fav?'取消收藏':'收藏')+v.name)
}
function card(v){
  const el=document.createElement('div')
  el.className='card'+(voice===v?' selected':'')
  const button=document.createElement('button')
  button.className='play'
  button.title=v.name+' · '+v.id
  button.setAttribute('aria-label',(symbol(v)==='▶'?'试听':'停止')+v.name)
  button.innerHTML='<span class="disc"></span><strong></strong><span class="meta"></span><span class="tags"></span>'
  button.children[0].textContent=symbol(v)
  button.children[1].textContent=v.name
  button.children[2].textContent=detail(v)
  const flag=failed.has(v)?'试听失败':tested.has(v)?'试听通过':v===current?'使用中':''
  button.children[3].textContent=[flag,v.oneWay?'仅单向流':'',...v.tags].filter(Boolean).join(' · ')||'豆包 2.0'
  button.onclick=()=>listen(v)
  const heart=document.createElement('button')
  heart.className='fav'
  paintHeart(heart,v)
  heart.onclick=()=>favorite(v,heart)
  el.append(button,heart)
  return el
}
function render(){
  const q=$('search').value.toLowerCase().trim()
  const list=ordered.filter(v=>{
    if(filter==='zh' && v.language!=='中文' || filter==='fav' && !favorites.has(v.id) ||
       filter==='tested' && !tested.has(v) || filter==='one' && !v.oneWay) return false
    if($('language').value && $('language').value!==v.language) return false
    if($('gender').value && $('gender').value!==v.gender) return false
    if($('scene').value && !v.tags.includes($('scene').value)) return false
    return [v.name,v.id,v.language,...v.tags].join(' ').toLowerCase().includes(q)
  })
  const pages=Math.max(1,Math.ceil(list.length/24))
  page=Math.min(page,pages-1)
  $('count').textContent='共 '+list.length+' 款 · 点击音色试听'
  $('grid').replaceChildren(...list.slice(page*24,page*24+24).map(card))
  if(!list.length){
    const p=document.createElement('p')
    p.textContent=filter==='fav'?'点击音色右上角的爱心即可收藏。':filter==='tested'?'本次打开后试听成功的音色会出现在这里。':'没有匹配的音色，试试重置筛选。'
    $('grid').append(p)
  }
  $('previous').disabled=page===0
  $('next').disabled=page===pages-1
  $('page').textContent=(page+1)+' / '+pages
  $('name').textContent=voice.name
  $('info').textContent=detail(voice)+(voice.oneWay?' · 仅单向流':'')
  $('listen').textContent=symbol(voice)
  $('listen').setAttribute('aria-label',source||pending?'停止试听':'试听'+voice.name)
  $('apply').disabled=!tested.has(voice) || !!pending
  $('apply').textContent='使用「'+voice.name+'」并返回'
}
function status(msg,error=false){
  $('result').textContent=msg
  $('result').classList.toggle('bad',error)
}
function stop(){
  generation++
  pending?.abort()
  pending=null
  if(source){source.onended=null;source.stop();source.disconnect();source=null}
}
const errors={
  401:'请先登录本机浏览器的 DSH 账号',429:'请求较快，请稍等再试',504:'合成超时，请重试',
  502:'合成失败，请检查语种、套餐权限或稍后重试',413:'文案过长，请缩短后再试'
}
async function listen(v){
  const toggle=v===voice && (pending||source)
  stop()
  $('login').hidden=true
  if(toggle){status('已停止试听');render();return}
  voice=v
  if(!custom) $('phrase').value=promptFor(v)
  const text=$('phrase').value.trim()
  if(!text){status('请输入试听文案',true);render();return}
  const tag=generation, key=v.id+'\n'+text
  const ctrl=pending=new AbortController()
  const timer=setTimeout(()=>ctrl.abort(),27000)
  status('正在合成「'+v.name+'」…')
  render()
  try {
    ctx??=new AudioContext()
    await ctx.resume()
    if(tag!==generation)return
    let buffer=cache.get(key)
    const cached=!!buffer
    if(!buffer){
      const r=await fetch('preview',{method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({voice:v.index,text}),signal:ctrl.signal})
      if(tag!==generation)return
      if(r.status===401) $('login').hidden=false
      if(!r.ok)throw Error(errors[r.status]||'暂时无法试听，请稍后重试')
      if(r.headers.get('X-Sample-Rate')!=='24000')throw Error('没有收到音频，请刷新后重试')
      const pcm=new Int16Array(await r.arrayBuffer())
      if(tag!==generation)return
      buffer=ctx.createBuffer(1,pcm.length,24000)
      const data=buffer.getChannelData(0)
      let peak=0
      for(let i=0;i<pcm.length;i++){data[i]=pcm[i]/32768;peak=Math.max(peak,Math.abs(pcm[i]))}
      if(peak<16)throw Error('音频为空，请更换文案或音色')
      if(cache.size>=8)cache.delete(cache.keys().next().value)
      cache.set(key,buffer)
    }
    pending=null
    const node=ctx.createBufferSource()
    node.buffer=buffer
    node.connect(ctx.destination)
    node.onended=()=>{
      node.disconnect()
      if(tag!==generation)return
      source=null
      status('「'+v.name+'」已试听，可用于实验室对话')
      render()
    }
    node.start()
    source=node
    tested.add(v)
    failed.delete(v)
    status('正在播放「'+v.name+'」 · '+buffer.duration.toFixed(1)+' 秒'+(cached?' · 缓存':''))
    render()
  } catch(e) {
    if(tag!==generation)return
    pending=null
    if(!tested.has(v))failed.add(v)
    status(e.name==='AbortError'?'试听超时，请重试':e.message,true)
    render()
  } finally {clearTimeout(timer)}
}
$('listen').onclick=()=>listen(voice)
$('phrase').oninput=()=>{custom=true}
$('reset').onclick=()=>{custom=false;$('phrase').value=promptFor(voice)}
$('apply').onclick=()=>{
  if(!tested.has(voice))return
  try {selectVoice(voice)} catch {status('浏览器禁止保存设置，请开启网站存储',true);return}
  stop()
  location.assign('./')
}
function update(){page=0;render()}
function chooseFilter(value){
  filter=value
  for(const b of $('chips').children)b.setAttribute('aria-pressed',b.dataset.filter===value)
  update()
}
for(const b of $('chips').children)b.onclick=()=>chooseFilter(b.dataset.filter)
const fields=['search','language','scene','gender']
for(const id of fields)$(id).oninput=update
$('clearFilters').onclick=()=>{for(const id of fields)$(id).value='';chooseFilter('all')}
function turn(delta){page+=delta;render();$('search').scrollIntoView({block:'start'})}
$('previous').onclick=()=>turn(-1)
$('next').onclick=()=>turn(1)
window.addEventListener('pagehide',stop)
window.addEventListener('pageshow',()=>{if(selectedVoice()!==current) location.reload();else render()})
status('点击播放按钮，试听当前音色')
render()
