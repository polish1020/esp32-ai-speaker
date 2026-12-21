import { readFileSync } from 'node:fs'
import { gateway } from './voice.mjs'

const secret = name => readFileSync(process.env.CREDENTIALS_DIRECTORY + '/' + name, 'utf8').trim()
gateway({ token: secret('box'), key: secret('speech') }).listen(3083, '127.0.0.1')
