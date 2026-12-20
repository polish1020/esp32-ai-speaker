import { request } from 'node:http'
import { McpServer } from '@modelcontextprotocol/sdk/server/mcp.js'
import { StdioServerTransport } from '@modelcontextprotocol/sdk/server/stdio.js'
import { tools, socketPath } from './protocol.mjs'

function invoke(name, args, signal) {
  const body = JSON.stringify({ name, arguments: args })
  return new Promise((resolve, reject) => {
    const req = request({ socketPath, path: '/', method: 'POST', signal, agent: false,
      headers: { 'Content-Length': Buffer.byteLength(body) } }, res => {
      let data = ''
      res.on('data', chunk => { data += chunk })
      res.on('error', reject)
      res.on('end', () => {
        try { resolve(JSON.parse(data)) } catch (e) { reject(e) }
      })
    })
    req.setTimeout(6500, () => req.destroy(Error('timeout')))
    req.on('error', reject)
    req.end(body)
  })
}

const server = new McpServer({ name: 'speaker', version: '1.0.0' })
for (const [name, tool] of Object.entries(tools)) {
  server.registerTool(name, {
    description: tool.description + ' 以回执为准。失败时请报告原因，不要猜测或重发。target=simulator 时明确标注模拟设备。',
    inputSchema: tool.args,
    annotations: { readOnlyHint: name === 'get_status', destructiveHint: false,
      idempotentHint: true, openWorldHint: false },
  }, async (args, ctx) => {
    const result = await invoke(name, args, ctx.signal)
      .catch(() => ({ ok: false, error: 'bridge_unavailable' }))
    return { content: [{ type: 'text', text: JSON.stringify(result) }], isError: !result.ok }
  })
}
await server.connect(new StdioServerTransport())
