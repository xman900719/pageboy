// Explicit uncommitted source snapshots. Never copy ignored workspace data or Git metadata.
import { execFileSync } from 'node:child_process'
import { createHash } from 'node:crypto'
import fs from 'node:fs'
import path from 'node:path'

const digest = data => createHash('sha256').update(data).digest('hex')
const git = (repo, ...args) => execFileSync('git', ['-C', repo, ...args], { encoding: 'utf8' })
const paths = (repo, ...args) => git(repo, 'ls-files', '-z', ...args).split('\0').filter(Boolean)

function safeFile(root, name) {
  const parts = name.split('/')
  if (path.isAbsolute(name) || parts.some(p => !p || ['.', '..', '.git', 'node_modules', '.venv', '.cache', 'secrets', 'private-data', 'assets-private', 'real-exams', 'school-papers'].includes(p) ||
      (p.startsWith('.env') && p !== '.env.example')) || /[\x00-\x1f\\]/.test(name)) {
    throw new Error('候选快照拒绝非源码路径：' + name)
  }
  const file = path.join(root, name)
  const stat = fs.lstatSync(file)
  if (!stat.isFile() || fs.realpathSync(file) !== file) throw new Error('候选快照拒绝非普通文件：' + name)
  return { file, mode: stat.mode & 0o111 ? '100755' : '100644' }
}

function sourcePaths(repo, included) {
  const tracked = new Set(paths(repo, '--cached'))
  const untracked = new Set(paths(repo, '--others', '--exclude-standard'))
  const allowed = new Set(included)
  if (allowed.size !== included.length || [...allowed].some(p => !untracked.has(p)) ||
      [...untracked].some(p => !allowed.has(p))) {
    throw new Error('新增文件必须逐一通过 --include=仓库相对路径明确列出（且不得包含忽略文件）')
  }
  return [...tracked, ...allowed].sort()
}

function entries(root, names, destination) {
  return names.map(name => {
    const { file, mode } = safeFile(root, name)
    const data = fs.readFileSync(file)
    if (destination) {
      const target = path.join(destination, name)
      fs.mkdirSync(path.dirname(target), { recursive: true, mode: 0o700 })
      fs.writeFileSync(target, data, { flag: 'wx', mode: mode === '100755' ? 0o700 : 0o600 })
    }
    return { path: name, mode, sha256: digest(data) }
  })
}

export function createCandidateSnapshot(repo, root, included, base) {
  repo = fs.realpathSync(repo)
  const source = path.join(root, 'source')
  fs.mkdirSync(source, { mode: 0o700 })
  const names = sourcePaths(repo, included)
  const manifest = { source_git_sha: base, files: entries(repo, names, source) }
  const sha256 = digest(JSON.stringify(manifest))
  fs.writeFileSync(path.join(root, 'source-manifest.json'), JSON.stringify({ ...manifest, source_snapshot_sha256: sha256 }, null, 2) + '\n', { mode: 0o600 })
  const verify = () => {
    if (git(repo, 'rev-parse', 'HEAD').trim() !== base ||
        JSON.stringify(sourcePaths(repo, included)) !== JSON.stringify(names) ||
        digest(JSON.stringify({ source_git_sha: base, files: entries(repo, names) })) !== sha256 ||
        digest(JSON.stringify({ source_git_sha: base, files: entries(source, names) })) !== sha256) {
      throw new Error('候选源码或受测快照在验收期间发生变化')
    }
    // No active dotenv may appear in the executed frontend tree.
    for (const name of ['.env', '.env.local', '.env.development', '.env.development.local']) {
      if (fs.existsSync(path.join(source, 'apps/web', name))) throw new Error('候选快照出现 dotenv')
    }
  }
  verify()
  return { source, sha256, verify }
}
