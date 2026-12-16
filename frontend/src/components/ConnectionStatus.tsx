import { useEffect, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { fetchHealth, isHealthyResponse } from '../api/health'
import { useToast } from './ui/useToast'
import styles from './ConnectionStatus.module.css'

export function ConnectionStatus() {
  const toast = useToast()
  const wasUnhealthy = useRef(false)
  const [online, setOnline] = useState(
    typeof navigator === 'undefined' ? true : navigator.onLine,
  )
  const healthQuery = useQuery({
    queryKey: ['health'],
    queryFn: ({ signal }) => fetchHealth(signal),
    refetchInterval: 60_000,
  })

  useEffect(() => {
    function onOnline() {
      setOnline(true)
      void healthQuery.refetch()
    }
    function onOffline() {
      setOnline(false)
    }
    window.addEventListener('online', onOnline)
    window.addEventListener('offline', onOffline)
    return () => {
      window.removeEventListener('online', onOnline)
      window.removeEventListener('offline', onOffline)
    }
  }, [healthQuery])

  const healthy =
    online && healthQuery.isSuccess && isHealthyResponse(healthQuery.data)
  const reconnecting = online && healthQuery.isFetching && healthQuery.isError
  const unavailable =
    online &&
    (healthQuery.isError ||
      (healthQuery.isSuccess && !isHealthyResponse(healthQuery.data)))

  useEffect(() => {
    if (!healthy && (unavailable || !online)) {
      wasUnhealthy.current = true
      return
    }
    if (healthy && wasUnhealthy.current) {
      wasUnhealthy.current = false
      toast.notify('Connection restored', { tone: 'success', durationMs: 2400 })
    }
  }, [healthy, unavailable, online, toast])

  if (healthy || (healthQuery.isFetching && !healthQuery.isError && online)) {
    return null
  }

  let stateLabel = 'Unable to connect'
  if (!online) {
    stateLabel = 'Offline'
  } else if (reconnecting) {
    stateLabel = 'Reconnecting…'
  }

  return (
    <div
      className={styles.root}
      role="status"
      aria-live="polite"
      aria-atomic="true"
    >
      <span className={`${styles.dot} ${styles.unavailable}`} aria-hidden="true" />
      <span className={styles.label}>{stateLabel}</span>
      {stateLabel === 'Unable to connect' || stateLabel === 'Offline' ? (
        <button
          type="button"
          className={styles.retry}
          onClick={() => {
            void healthQuery.refetch()
          }}
        >
          Retry
        </button>
      ) : null}
    </div>
  )
}
