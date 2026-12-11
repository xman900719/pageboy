import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiError, createClient, describeErrorDetail, SUBJECTS, SCHOOL_SUBJECTS } from './api'
import { createClient as directClient } from './api/client'
import { ApiError as DirectApiError, describeErrorDetail as directErrorDetail } from './api/errors'
import { SUBJECTS as directSubjects, SCHOOL_SUBJECTS as directSchoolSubjects } from './api/subjects'

afterEach(() => vi.unstubAllGlobals())

describe('API compatibility entry point', () => {
  it('preserves the existing runtime exports and their identity', () => {
    expect(createClient).toBe(directClient)
    expect(ApiError).toBe(DirectApiError)
    expect(describeErrorDetail).toBe(directErrorDetail)
    expect(SUBJECTS).toBe(directSubjects)
    expect(SCHOOL_SUBJECTS).toBe(directSchoolSubjects)
  })

  it('retains student and administrator verification routes and bearer headers', async () => {
    const fetchMock = vi.fn(async () => new Response('{}', { status: 200 }))
    vi.stubGlobal('fetch', fetchMock)
    await createClient('student-token').verify()
    await createClient('admin-token', 'admin').verify()
    expect(fetchMock).toHaveBeenNthCalledWith(1, '/api/student/verify', {
      method: 'GET', headers: { Authorization: 'Bearer student-token' },
    })
    expect(fetchMock).toHaveBeenNthCalledWith(2, '/api/admin/verify', {
      method: 'GET', headers: { Authorization: 'Bearer admin-token' },
    })
  })

  it('keeps the same error class and localized diagnostic behavior for failed requests', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response('{"detail":"UNKNOWN_ENUM_CODE"}', { status: 400 })))
    const error: unknown = await createClient('token').verify().catch((reason: unknown) => reason)
    expect(error).toBeInstanceOf(ApiError)
    expect(describeErrorDetail(error)).toEqual({
      message: '当前操作未能完成，请核对信息或稍后重试。',
      diagnostic: 'HTTP 400 · UNKNOWN_ENUM_CODE',
    })
  })
})
