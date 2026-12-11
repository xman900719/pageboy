import { createRequire } from 'node:module'
import assert from 'node:assert/strict'
import test from 'node:test'
import path from 'node:path'

const require = createRequire(import.meta.url)
const { ESLint } = require('eslint')
const eslint = new ESLint({ overrideConfigFile: path.resolve('eslint.config.mjs'), allowInlineConfig: false })

async function rules(code, filePath = 'scripts/render_diagrams.mjs') {
  const [result] = await eslint.lintText(code, { filePath })
  return result.messages.map(message => message.ruleId)
}

test('ordinary comments fail while URL and marker strings remain valid', async () => {
  assert.deepEqual(await rules("export const url = 'https://example.invalid/#fragment'\n"), [])
  assert.ok((await rules('export const value = 1\n// ordinary explanation\n')).includes('comments/ordinary'))
  assert.ok((await rules('/** ordinary explanation */\nexport const value = 1\n')).includes('comments/ordinary'))
})

test('only documentation of a real function signature is retained', async () => {
  assert.deepEqual(await rules('/** @param value supplied value\n * @returns supplied value\n */\nexport function identity(value) { return value }\n'), [])
  for (const code of [
    '/** @param absent ordinary explanation */\nexport function value() { return 1 }\n',
    '/** @param value ordinary explanation */\nexport const value = 1\n',
    '/* @__PURE__ */\nexport const value = 1\n',
  ]) assert.ok((await rules(code)).includes('comments/ordinary'))
})

test('browser names are accepted only inside evaluated callbacks', async () => {
  assert.deepEqual(await rules('export function title(page) { return page.evaluate(() => document.title) }\n'), [])
  assert.ok((await rules('export const title = document.title\n')).includes('pageboy/evaluated-no-undef'))
  assert.ok((await rules('export function title(page) { return page.evaluate(() => missingBrowserSymbol) }\n')).includes('pageboy/evaluated-no-undef'))
})

test('the security regex exception does not permit other control patterns', async () => {
  const file = 'apps/web/acceptance/candidate-snapshot.mjs'
  assert.deepEqual(await rules('export const pattern = /[\\x00-\\x1f\\\\]/\n', file), [])
  assert.ok((await rules('export const pattern = /\\x00/\n', file)).includes('safePath/regex'))
})

test('unreviewed empty blocks remain errors', async () => {
  assert.ok((await rules("try { JSON.parse('') } catch {}\n", 'apps/web/acceptance/owner-checklist.mjs')).includes('optional/catch'))
  assert.ok((await rules('export function run(value) { if (value) {} }\n')).includes('optional/catch'))
})

test('the exact Vite compiler reference remains valid', async () => {
  assert.deepEqual(await rules('/// <reference types="vite/client" />\n', 'apps/web/src/vite-env.d.ts'), [])
  assert.ok((await rules('/// <reference types="arbitrary" />\n', 'apps/web/src/vite-env.d.ts')).includes('comments/ordinary'))
})
