import { createRequire } from 'node:module'
import { createHash } from 'node:crypto'
import { readFileSync } from 'node:fs'
import path from 'node:path'

const require = createRequire(new URL('./tools/lint/package.json', import.meta.url))
const js = require('@eslint/js')
const ts = require('typescript-eslint')
const vue = require('eslint-plugin-vue')
const vueParser = require('vue-eslint-parser')
const globals = require('globals')
const undef = require('eslint/use-at-your-own-risk').builtinRules.get('no-undef')
const basePath = process.cwd()
const emptyCatches = JSON.parse(readFileSync(new URL('./tools/lint/empty-catches.json', import.meta.url), 'utf8'))

function browserCallback(node) {
  for (let parent = node.parent; parent; parent = parent.parent) {
    if (!['ArrowFunctionExpression', 'FunctionExpression'].includes(parent.type)) continue
    const call = parent.parent
    if (call?.type === 'CallExpression' && call.arguments.includes(parent) &&
        call.callee.type === 'MemberExpression' && !call.callee.computed &&
        ['evaluate', '$eval', '$$eval'].includes(call.callee.property.name)) return true
  }
  return false
}

const evaluatedUndef = {
  meta: undef.meta,
  create(context) {
    const scoped = Object.create(context)
    Object.defineProperty(scoped, 'report', { value(descriptor) {
      if ((Object.hasOwn(globals.browser, descriptor.node.name) || descriptor.node.name === 'mermaid') &&
          browserCallback(descriptor.node)) return
      context.report(descriptor)
    } })
    return undef.create(scoped)
  },
}

const ordinaryComments = {
  meta: { type: 'problem', schema: [], messages: { forbidden: '普通代码注释禁止新增；长期说明应写入权威工程文档。' } },
  create(context) {
    return { Program() {
      const source = context.sourceCode
      for (const comment of source.getAllComments()) {
        if (comment.type === 'Shebang') continue
        if (context.filename.endsWith('/apps/web/src/vite-env.d.ts') && comment.value.trim() === '/ <reference types="vite/client" />') continue
        if (validSignatureDoc(comment, source)) continue
        context.report({ loc: comment.loc, messageId: 'forbidden' })
      }
    } }
  },
}

function validSignatureDoc(comment, source) {
  if (comment.type !== 'Block' || !comment.value.startsWith('*')) return false
  const statement = source.ast.body.find(node => node.range[0] >= comment.range[1])
  if (!statement || source.text.slice(comment.range[1], statement.range[0]).trim()) return false
  const declaration = statement.type === 'ExportNamedDeclaration' ? statement.declaration : statement
  if (declaration?.type !== 'FunctionDeclaration') return false
  const parameters = declaration.params.map(node => node.type === 'AssignmentPattern' ? node.left.name : node.name)
  const tags = [...comment.value.matchAll(/@([A-Za-z]+)\b([^\n]*)/g)]
  if (!tags.length || tags.some(tag => !['param', 'returns', 'return'].includes(tag[1]))) return false
  return tags.every(tag => tag[1] !== 'param' || parameters.includes(tag[2].trim().split(/\s+/)[0]))
}

function preciseException(ruleName, permitted) {
  const rule = require('eslint/use-at-your-own-risk').builtinRules.get(ruleName)
  return {
    meta: rule.meta,
    create(context) {
      const scoped = Object.create(context)
      Object.defineProperty(scoped, 'report', { value(descriptor) {
        if (!permitted(descriptor.node, context.sourceCode)) context.report(descriptor)
      } })
      return rule.create(scoped)
    },
  }
}

const safePathRegex = preciseException('no-control-regex', node =>
  node.regex?.pattern === '[\\x00-\\x1f\\\\]')
const optionalCatch = {
  meta: require('eslint/use-at-your-own-risk').builtinRules.get('no-empty').meta,
  create(context) {
    return preciseException('no-empty', (node, source) => {
      if (node.parent?.type !== 'CatchClause' || node.parent.parent?.type !== 'TryStatement') return false
      const tokens = source.getTokens(node.parent.parent.block).map(token => [token.type, token.value])
      const sha256 = createHash('sha256').update(JSON.stringify(tokens)).digest('hex')
      const file = path.relative(basePath, context.filename).split(path.sep).join('/')
      return emptyCatches.some(entry => entry.file === file && entry.try_tokens_sha256 === sha256)
    }).create(context)
  },
}

export default [
  { basePath, files: ['**/*.{js,mjs,cjs,ts,vue}'], plugins: { comments: { rules: { ordinary: ordinaryComments } }, optional: { rules: { catch: optionalCatch } } }, rules: { 'comments/ordinary': 'error', 'optional/catch': 'error' } },
  { basePath, files: ['**/*.{js,mjs,cjs,ts,vue}'], languageOptions: { ecmaVersion: 'latest', sourceType: 'module' }, rules: { ...js.configs.recommended.rules, 'no-unused-vars': ['error', { args: 'none', caughtErrors: 'none' }] } },
  { basePath, files: ['scripts/**/*.{js,mjs,cjs}', 'tools/**/*.mjs', 'eslint.config.mjs', 'apps/web/*.{ts,mjs}', 'apps/web/acceptance/**/*.{ts,mjs}', 'apps/web/e2e/**/*.ts'], languageOptions: { globals: globals.node } },
  { basePath, files: ['apps/web/src/**/*.{ts,vue}'], languageOptions: { globals: globals.browser } },
  { basePath, files: ['apps/web/public/sw.js'], languageOptions: { globals: globals.serviceworker } },
  ...vue.configs['flat/essential'].map(config => ({ ...config, basePath, files: ['**/*.vue'] })),
  { basePath, files: ['**/*.{ts,vue}'], plugins: { '@typescript-eslint': ts.plugin }, languageOptions: { parser: ts.parser }, rules: { 'no-undef': 'off', 'no-unused-vars': 'off', 'no-redeclare': 'off', '@typescript-eslint/no-unused-vars': ['error', { args: 'none', caughtErrors: 'none' }], '@typescript-eslint/no-redeclare': 'error' } },
  { basePath, files: ['**/*.vue'], languageOptions: { parser: vueParser, parserOptions: { parser: ts.parser, extraFileExtensions: ['.vue'] } }, rules: { 'vue/multi-word-component-names': 'off' } },
  { basePath, files: ['scripts/render_diagrams.mjs', 'scripts/k12100_browser.mjs', 'apps/web/acceptance/owner-checklist.mjs', 'apps/web/acceptance/run.mjs'], plugins: { pageboy: { rules: { 'evaluated-no-undef': evaluatedUndef } } }, rules: { 'no-undef': 'off', 'pageboy/evaluated-no-undef': 'error' } },
  { basePath, files: ['apps/web/acceptance/candidate-snapshot.mjs'], plugins: { safePath: { rules: { regex: safePathRegex } } }, rules: { 'no-control-regex': 'off', 'safePath/regex': 'error' } },
  { basePath, files: ['**/*.{js,mjs,cjs,ts,vue}'], rules: { 'no-empty': 'off' } },
]
