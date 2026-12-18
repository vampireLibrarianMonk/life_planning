import { useEffect, useState } from 'react'
import { isReadonly } from '../services/auth'

/**
 * Listens for the global `api-forbidden` event (dispatched by the api.js 403
 * interceptor) and shows a brief, friendly toast. The wording depends on the
 * actual role: a real readonly user is told it's read-only; any other 403
 * (e.g. an expired session) gets an accurate "sign in again" message instead
 * of a misleading "read-only" claim.
 *
 * Also listens for `api-unavailable` (a write answered 503: the site is
 * switching regions or is the read-only standby). That message stays up longer
 * and says the change was NOT saved, so the user knows to try again.
 */
export default function ForbiddenToast() {
  const [visible, setVisible] = useState(false)
  const [readonly, setReadonly] = useState(false)
  const [expired, setExpired] = useState(false)
  const [unavailable, setUnavailable] = useState(false)

  useEffect(() => {
    let timer
    const show = (isExpired, isUnavailable = false) => {
      setExpired(isExpired)
      setUnavailable(isUnavailable)
      setReadonly(isReadonly())
      setVisible(true)
      clearTimeout(timer)
      timer = setTimeout(() => setVisible(false), isUnavailable ? 9000 : 4000)
    }
    const onForbidden = () => show(false)
    const onUnauthorized = () => show(true)
    const onUnavailable = () => show(false, true)
    window.addEventListener('api-forbidden', onForbidden)
    window.addEventListener('api-unauthorized', onUnauthorized)
    window.addEventListener('api-unavailable', onUnavailable)
    return () => {
      window.removeEventListener('api-forbidden', onForbidden)
      window.removeEventListener('api-unauthorized', onUnauthorized)
      window.removeEventListener('api-unavailable', onUnavailable)
      clearTimeout(timer)
    }
  }, [])

  if (!visible) return null

  const message = unavailable
    ? '🔄 The site is switching servers and is read-only for a few minutes. Your change was NOT saved; please try again shortly.'
    : expired
    ? '⏳ Your session has expired — please sign in again.'
    : readonly
      ? '👁️ Read-only mode — that change wasn’t saved.'
      : '⚠️ That action was blocked. Your session may have expired — try signing in again.'

  return (
    <div
      role="status"
      style={{
        position: 'fixed',
        bottom: 20,
        left: '50%',
        transform: 'translateX(-50%)',
        zIndex: 1000,
        background: '#5c4a00',
        color: '#fff',
        padding: '10px 18px',
        borderRadius: 8,
        fontSize: 14,
        boxShadow: '0 2px 10px rgba(0,0,0,0.2)',
        maxWidth: '90vw',
        textAlign: 'center',
      }}
    >
      {message}
    </div>
  )
}
