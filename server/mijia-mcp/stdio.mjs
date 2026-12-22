import net from 'node:net'
const s=net.createConnection({path:'/run/mijia-mcp.sock'})
const stop=()=>{s.destroy();process.stdin.destroy()}
s.on('connect',()=>{process.stdin.pipe(s);s.pipe(process.stdout)})
s.on('error',e=>{console.error('mijia stdio:',e.code);process.exitCode=1;stop()})
s.on('close',stop)
process.stdout.on('error',stop)
process.stdin.on('error',stop)
process.stdin.on('end',()=>s.end())
