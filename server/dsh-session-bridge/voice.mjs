// Only handle the question events of one voice-originated DSH turn.
export function parseAnswer(q, speech) {
  const value = speech.trim().replace(/[。！？?!]+$/u,'')
  const norm = s => s.replace(/^小爱同学[，, ]*/u,'').replace(/\s+/gu,'').replace(/[（(](?:推荐|Recommended)[)）]$/iu,'')
  const raw = norm(value)
  if (!raw) return null
  if (/^(取消|小豆再见|算了|不用了)$/u.test(raw)) throw Error('cancelled')
  if (/^(跳过|跳过这题)$/u.test(raw)) return {id:q.id, selected:[]}
  if (!q.options?.length) return {id:q.id,selected:[],custom:value}
  if (raw.startsWith('其他答案') && raw.length>4) return {id:q.id,selected:[],custom:raw.slice(4)}
  const parts = q.multiSelect ? raw.split(/和|与|、|，|,|还有/u) : [raw]
  const labels = q.options.map(o=>o.label)
  const selected = []
  for (const part of parts) {
    const choice = part.replace(/^(?:我想选|我选|我要|选择|选)/,'')
    const m = choice.match(/^第?([1-9一二两三四五六七八九])(?:个|项|种)?$/)
    const numbers = '〇一二三四五六七八九'
    const i = m ? (Number(m[1])||numbers.indexOf(m[1].replace('两','二')))-1 : -1
    const matches = labels.filter(l=>norm(l)===choice)
    const label = m ? labels[i] : matches.length===1 ? matches[0] : undefined
    if (!label) return null
    if (!selected.includes(label)) selected.push(label)
  }
  return selected.length ? {id:q.id,selected} : null
}

// Speak only curated tool descriptions. Never read raw arguments, reasoning or tool results.
const labels = {
  web_fetch:'正在查阅网页。', web_search:'正在搜索。', bash:'正在处理命令。',
  read:'正在查看文件。', read_image:'正在查看图片。', write:'正在保存文件。',
  edit:'正在编辑文件。', apply_patch:'正在修改文件。', glob:'正在找文件。',
  grep:'正在检索内容。', subagent:'正在分配任务。', subagent_fork:'正在分配任务。',
  schedule_list:'正在查看定时任务。',schedule_create:'正在安排定时任务。',
  schedule_edit:'正在修改定时任务。',schedule_view:'正在查看定时任务。',
  mcp__speaker__get_status:'正在检查音箱状态。',skill:'正在查阅技能说明。',
  job_output:'正在检查任务结果。',dsh_im_group_history:'正在查阅消息。'
}
export function voiceTurn(agent,requestId,io) {
  let owned=false, ended=false, asking=false, pending, last='', lastAt=0, nextLine=''
  const start=performance.now()
  const eligible=()=>owned && !ended && !io.signal.aborted
  function clear(){clearTimeout(pending);pending=null;nextLine=''}
  function progress(line) {
    if (!eligible() || asking || last===line) return
    nextLine=line
    if (pending) return
    pending=setTimeout(()=>{
      const msg=nextLine
      clear()
      if (!eligible() || asking || !msg || msg===last) return
      io.progress(msg)
      last=msg
      lastAt=performance.now()
    },Math.max(0,(lastAt ? lastAt+7500 : start+2200)-performance.now()))
  }
  const slow=setInterval(()=>{
    if(!eligible() || asking || pending) return
    const now=performance.now()
    if(!lastAt && now-start>=5500) progress('我在想，稍等一下。')
    else if(lastAt && now-lastAt>=18000 && last!=='还在处理中。') progress('还在处理中。')
  },1000)
  const offEvents=agent.ctx.on('session/event',(session,e)=>{
    if(session!==agent.session || ended)return
    if(e.type==='user/message' && ['user','retry'].includes(e.data.source?.kind)){
      if (e.data.source.rpcId===requestId) owned=true
      else {ended=true;clear()}
    }
    if(!eligible())return
    if(e.type==='turn/end'){ended=true;clear()}
    if(e.type==='approval/asked'){clear();io.progress('这个操作需要授权，请到网页确认。');lastAt=performance.now()}
    if(e.type==='tool/call' && e.data.name!=='ask_user_question') {
      const name=e.data.name
      const weather=/天气|气温|下雨|气象|下雪/u.test(io.question)
      progress(weather && (name==='web_fetch'||name==='web_search')?'正在查天气。':labels[name]||'正在调用工具。')
    }
  })
  const offAsk=agent.ctx.on('user-questions/request',async (req,next)=>{
    if(req.agent!==agent || !eligible()) return next()
    if(asking || !req.questions.length || req.questions.some(q=>q.intent||q.detail||q.options?.length>9)){
      clear()
      io.progress('这一步需要在网页里确认。')
      return next()
    }
    asking=true
    clear()
    try {
      const answers=[]
      for (const q of req.questions) {
        const opts=(q.options||[]).map((op,i)=>(i+1)+'，'+op.label).join('。')
        let a
        for(let attempt=0;attempt<2 && !a;attempt++){
          req.signal?.throwIfAborted()
          if (!eligible()) throw Error('turn ended')
          const line=(attempt?'没听清，请再说一次。':'')+q.question+(q.multiSelect?'可以多选。':'')+opts
          const phrase=await io.ask(line,req.signal)
          req.signal?.throwIfAborted()
          if(!eligible())throw Error('turn ended')
          a=parseAnswer(q,phrase)
        }
        if(!a){io.cancel('没听清你的选择，这次先取消了。');throw Error('unrecognized')}
        answers.push(a)
      }
      return {answers}
    } catch(e) {
      if (e.message==='cancelled') io.cancel('好的，已取消。')
      throw e
    } finally {asking=false;lastAt=performance.now()}
  },{prepend:true})
  return ()=>{ended=true;clear();clearInterval(slow);offAsk();offEvents()}
}
