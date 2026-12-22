// A live, procedural waveform. Radius follows mic or playback RMS.
export function animate(canvas, signal) {
  const c = canvas.getContext('2d')
  const tau = Math.PI * 2
  const reduced = matchMedia('(prefers-reduced-motion: reduce)').matches
  let last = -100, amp = 0
  function frame(now) {
    requestAnimationFrame(frame)
    if (document.hidden || now-last < (reduced ? 150 : 40)) return
    last=now
    const {level,active}=signal()
    amp += (level-amp)*.22
    const t=reduced ? 1 : now*.00055
    const size=Math.min(1000,Math.round(canvas.clientWidth*devicePixelRatio))
    if (canvas.width!==size) canvas.width=canvas.height=size
    c.setTransform(size/600,0,0,size/600,size/2,size/2)
    c.globalCompositeOperation='source-over'
    c.clearRect(-300,-300,600,600)
    function disc(x,y,r,colors){
      const g=c.createRadialGradient(x,y,0,x,y,r)
      for(const [position,color] of colors) g.addColorStop(position,color)
      c.fillStyle=g
      c.beginPath(); c.arc(x,y,r,0,tau); c.fill()
    }
    disc(0,0,297,[[0,'#0cb99b35'],[.57,'#0dcdb125'],[1,'#006b8900']])
    for (const r of [207,246]) {
      c.beginPath(); c.arc(0,0,r,0,tau);c.strokeStyle='#75e9ed17';c.lineWidth=1;c.stroke()
    }
    for(let i=0;i<120;i++){
      const a=i/120*tau, major=i%30===0
      const x=Math.cos(a), y=Math.sin(a)
      c.beginPath();c.moveTo(x*233,y*233)
      c.lineTo(x*(major?251:237),y*(major?251:237))
      c.strokeStyle=major?'#70c6d69c':'#8adce03b';c.stroke()
    }
    for(let i=0;i<70;i++){
      const a=i*3.773+t*.05, r=189+39*Math.sin(i*7.1+t*.1)
      c.fillStyle=i%11?'#5bf0d684':'#91ffeb'
      c.beginPath();c.arc(Math.cos(a)*r,Math.sin(a)*r,i%11?.65:1.8,0,tau);c.fill()
    }
    c.scale(1+amp*.06,1+amp*.06)
    disc(0,0,168,[[0,'#063b4e'],[.58,'#09283c'],[.84,'#0b4756'],[.97,'#166365'],[1,'#16afa562']])
    c.save()
    c.beginPath();c.arc(0,0,167,0,tau);c.clip()
    c.globalCompositeOperation='lighter'
    disc(-65,85,178,[[0,'#0058de9a'],[1,'#0033a700']])
    disc(52,-60,163,[[0,'#00e99e88'],[1,'#00355400']])
    // Each ribbon converges on the silhouette and folds along a different curve.
    for(let j=0;j<3;j++){
      c.save()
      c.rotate([-.26,.45,-.7][j]+.17*Math.cos(t+j))
      const g=c.createLinearGradient(-150,0,150,0)
      g.addColorStop(0,'#59e9ff');g.addColorStop(.46,j===1?'#3382ff':'#68ffe1')
      g.addColorStop(1,j===1?'#7effeb':'#29ffd2')
      c.strokeStyle=g
      const phase=t*.8+j*2.6, spread= .42+amp*.32
      for(let k=0;k<50;k++){
        const v=k/49
        c.lineWidth=k%12===0?1.45:.85
        c.globalAlpha=(.12+.32*(1-v)**5)*(active?1:.86)
        c.beginPath()
        for(let n=0;n<=110;n++){
          const u=n/55-1
          const envelope=Math.sqrt(Math.max(0,1-u*u))
          const y=envelope*(.52*Math.sin(3.55*u+phase+v*1.9)+spread*Math.cos(u*2.6+v*3+j+1)-.1)
          c.lineTo(167*u,y*163)
        }
        c.stroke()
      }
      c.restore()
    }
    c.restore()
    c.globalAlpha=1
    disc(0,0,168,[[0,'#02233808'],[.88,'#06213300'],[.985,'#30efdd4a'],[1,'#adfff8cc']])
    c.globalCompositeOperation='lighter'
    for(let k=0;k<25;k++){
      c.beginPath()
      for(let n=0;n<=160;n++){
        const a=n*tau/160
        const r=169+(6+amp*10)*Math.sin(3*a+t+k*.08)+4*Math.cos(a*5-t)+Math.sin(k*.14+a*2)*7
        c.lineTo(Math.cos(a)*r,Math.sin(a)*r)
      }
      c.lineWidth=1.2;c.strokeStyle=k%5?'#17eab214':'#6fe7ff55';c.stroke()
    }
  }
  requestAnimationFrame(frame)
}
