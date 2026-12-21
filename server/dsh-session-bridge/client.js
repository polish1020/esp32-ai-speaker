window.__ModuleLoader__.load({
  id: 'dsh-session-bridge',
  factory(require) {
    const h=require('react').createElement
    const title='会话桥接'
    function Panel() {
      const rows=[
        ['接入服务','小爱音箱 LX06、微雪 BOX V2'],
        ['会话模式','复用服务器绑定的工作区和 standard 会话'],
        ['传输方式','本机 Unix Socket，逐行 JSON'],
        ['文字接口','提问、可见文本增量、最终答案、取消'],
        ['语音扩展','工具进度、语音追问、选项回填'],
      ]
      return h('section',{style:{maxWidth:720,padding:'16px 20px',lineHeight:1.6}},
        h('small',{style:{opacity:.7}},'DSH Session Bridge　/　v1.0.0'),
        h('h2',{style:{marginTop:4}},title),
        h('p',null,'让本机服务通过同一个 DSH 进程发起对话。音箱网关负责语音识别与合成。'),
        h('dl',null,rows.map(([k,v])=>h('div',{key:k,style:{display:'flex',gap:14,borderTop:'1px solid #8884',padding:'12px 0'}},
          h('dt',{style:{opacity:.7,minWidth:'5em'}},k),h('dd',{style:{margin:0}},v)))),
        h('p',{style:{opacity:.75}},'本页展示插件信息。停用桥接会同时影响接入的设备。工作区绑定和调用权限由服务器管理。'))
    }
    return {name:'dsh-session-bridge-ui',inject:['slots'],apply(ctx){
      ctx.slots.inject('settings.section',()=>ctx.slots.register({
        name:'settings.section',id:'dsh-session-bridge',order:24,label:title
      },Panel))
    }}
  }
})
