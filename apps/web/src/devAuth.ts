








export type DevAuthRole = 'student' | 'admin'

export interface StorageLike {
  getItem(key: string): string | null
  setItem(key: string, value: string): void
  removeItem(key: string): void
}

export interface DevAuthOptions {
  isDev?: boolean
  disabled?: boolean
  storage?: StorageLike | null
}

function getKeys(role: DevAuthRole) {
  return {
    tokenKey: `shutong.dev_token_${role}`,
    logoutKey: `shutong.dev_logout_${role}`,
  }
}

function resolveStorage(storage?: StorageLike | null): StorageLike | null {
  if (storage !== undefined) return storage
  try {
    return typeof sessionStorage !== 'undefined' ? sessionStorage : null
  } catch {
    return null
  }
}

function safeGet(storage: StorageLike | null, key: string): string | null {
  if (!storage) return null
  try {
    return storage.getItem(key)
  } catch {
    return null
  }
}

function safeSet(storage: StorageLike | null, key: string, value: string): void {
  if (!storage) return
  try {
    storage.setItem(key, value)
  } catch {

  }
}

function safeRemove(storage: StorageLike | null, key: string): void {
  if (!storage) return
  try {
    storage.removeItem(key)
  } catch {

  }
}


export function resolveDevAutoToken(
  role: DevAuthRole,
  envToken: string | undefined,
  options: DevAuthOptions = {}
): string | null {
  const isDev = options.isDev ?? import.meta.env.DEV
  const disabled = options.disabled ?? import.meta.env.VITE_DISABLE_DEV_AUTH === '1'
  if (!isDev || disabled) return null

  const storage = resolveStorage(options.storage)
  const { tokenKey, logoutKey } = getKeys(role)
  if (safeGet(storage, logoutKey) === 'true') return null

  const configured = envToken?.trim()
  if (configured) return configured

  const sessionToken = safeGet(storage, tokenKey)?.trim()
  return sessionToken ? sessionToken : null
}


export function markDevLoggedIn(
  role: DevAuthRole,
  token: string,
  options: DevAuthOptions = {}
): void {
  const isDev = options.isDev ?? import.meta.env.DEV
  if (!isDev) return
  const trimmed = token.trim()
  if (!trimmed) return

  const storage = resolveStorage(options.storage)
  const { tokenKey, logoutKey } = getKeys(role)
  safeSet(storage, tokenKey, trimmed)
  safeRemove(storage, logoutKey)
}


export function markDevLoggedOut(role: DevAuthRole, options: DevAuthOptions = {}): void {
  const isDev = options.isDev ?? import.meta.env.DEV
  if (!isDev) return

  const storage = resolveStorage(options.storage)
  const { tokenKey, logoutKey } = getKeys(role)
  safeRemove(storage, tokenKey)
  safeSet(storage, logoutKey, 'true')
}


export function clearDevAuthArtifacts(role: DevAuthRole, storage?: StorageLike | null): void {
  const target = resolveStorage(storage)
  const { tokenKey, logoutKey } = getKeys(role)
  safeRemove(target, tokenKey)
  safeRemove(target, logoutKey)
}
