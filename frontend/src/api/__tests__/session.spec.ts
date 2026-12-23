import { afterEach, describe, expect, it, vi } from 'vitest'

const { logoutMock, sessionMock } = vi.hoisted(() => ({ logoutMock: vi.fn(), sessionMock: vi.fn() }))

vi.mock('../client', () => ({
  logout: logoutMock,
  session: sessionMock,
  toProblem: (error: { status: number }) => error,
}))

import { loadSession, readonlyAccess, sessionInfo, signOut } from '../session'

afterEach(() => {
  readonlyAccess.value = undefined
  sessionInfo.value = undefined
  vi.clearAllMocks()
})

describe('session access state', () => {
  it('keeps writes hidden until an operator session is confirmed', async () => {
    expect(readonlyAccess.value).toBeUndefined()
    sessionMock.mockResolvedValueOnce({ via: 'cookie', readonly: false })

    await loadSession()

    expect(readonlyAccess.value).toBe(false)
    expect(sessionInfo.value).toEqual({ via: 'cookie', readonly: false })
  })

  it('leaves access unknown when the session probe fails', async () => {
    readonlyAccess.value = false
    sessionInfo.value = { via: 'cookie', readonly: false }
    sessionMock.mockRejectedValueOnce(new Error('probe failed'))

    await loadSession()

    expect(readonlyAccess.value).toBeUndefined()
    expect(sessionInfo.value).toBeUndefined()
  })
  it('forgets the operator session on sign-out, keeping only public access', async () => {
    readonlyAccess.value = false
    sessionInfo.value = { via: 'cookie', readonly: false }
    logoutMock.mockResolvedValueOnce(undefined)
    sessionMock.mockResolvedValueOnce({ via: 'public', readonly: true })

    await signOut()

    expect(sessionInfo.value).toEqual({ via: 'public', readonly: true })
    expect(readonlyAccess.value).toBe(true)
  })

  it('treats a session that already ended as signed out', async () => {
    logoutMock.mockRejectedValueOnce({ status: 401 })
    sessionMock.mockRejectedValueOnce(new Error('401'))

    await signOut()

    expect(sessionInfo.value).toBeUndefined()
  })

  it('does not claim to have signed out while the session still works', async () => {
    sessionInfo.value = { via: 'cookie', readonly: false }
    logoutMock.mockRejectedValueOnce({ status: 0 })

    await expect(signOut()).rejects.toEqual({ status: 0 })
    expect(sessionInfo.value).toEqual({ via: 'cookie', readonly: false })
  })
})
