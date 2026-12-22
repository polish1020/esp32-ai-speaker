import { readFileSync } from 'node:fs'
import { gateway } from './voice.mjs'

import { ownerLogin } from './voice-lab.mjs'

const origin = process.env.SPEAKER_LAB_ORIGIN
const authorizeLab = origin ? ownerLogin(origin) : undefined
const secret = name => readFileSync(process.env.CREDENTIALS_DIRECTORY + '/' + name, 'utf8').trim()
gateway({ authorizeLab, token: secret('box'), key: secret('speech') }).listen(3083, '127.0.0.1')
