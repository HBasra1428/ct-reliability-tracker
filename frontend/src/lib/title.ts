import { useEffect } from 'react'

const HOME = document.title // the one in index.html

/** Names the tab while a page is open; leaving the page puts the site's own title back. */
export function useTitle(title: string | undefined) {
  useEffect(() => {
    if (!title) return
    document.title = `${title} | ETS Reliability Tracker`
    return () => { document.title = HOME }
  }, [title])
}
