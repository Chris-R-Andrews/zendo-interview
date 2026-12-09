import { useEffect, useRef, useState } from 'react'

export type FetchState<T> =
  | { status: 'loading' }
  | { status: 'error'; error: Error }
  | { status: 'ok'; data: T }

const LOADING = { status: 'loading' } as const

/**
 * Run `load` whenever `key` changes, discarding responses that arrive stale.
 * With `refreshMs`, reload on that interval while the page is visible, keeping
 * the last result on screen until the new one lands. A failed reload keeps the
 * last good result rather than replacing it with the error.
 */
export function useFetch<T>(
  key: string,
  load: () => Promise<T>,
  { refreshMs }: { refreshMs?: number } = {},
): FetchState<T> {
  const [settled, setSettled] = useState<{ key: string; state: FetchState<T> } | null>(null)
  // `load` is a fresh closure each render; `key` is what identifies the request.
  const loadRef = useRef(load)
  useEffect(() => {
    loadRef.current = load
  })

  useEffect(() => {
    let current = true
    const run = () =>
      loadRef.current().then(
        (data) => current && setSettled({ key, state: { status: 'ok', data } }),
        (error: Error) =>
          current &&
          setSettled((prev) =>
            prev?.key === key && prev.state.status === 'ok'
              ? prev
              : { key, state: { status: 'error', error } },
          ),
      )
    run()
    const timer = refreshMs
      ? window.setInterval(() => document.visibilityState === 'visible' && run(), refreshMs)
      : undefined
    return () => {
      current = false
      window.clearInterval(timer)
    }
  }, [key, refreshMs])

  return settled?.key === key ? settled.state : LOADING
}
