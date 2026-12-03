import { lazy, useState, type ComponentType } from "react"

export type KeptModule<M> = { load: () => Promise<M>; loaded: () => M | null }

/** A dynamic import whose module stays at hand once it has loaded. */
export function keepLoaded<M>(importModule: () => Promise<M>): KeptModule<M> {
  let loaded: M | null = null
  return {
    load: async () => (loaded = await importModule()),
    loaded: () => loaded,
  }
}

/**
 * A component from a kept module. Loaded code renders directly: React.lazy
 * suspends on its first render even when the module has loaded, and a sync
 * update then holds the Suspense fallback for React's 300 ms reveal throttle.
 * The lazy component covers code that has not loaded; the caller holds the
 * Suspense boundary. Each mount keeps the component it started with, so a
 * download that ends mid-mount does not remount it.
 */
export function loadedOrLazy<M, P extends object>(module: KeptModule<M>, pick: (loaded: M) => ComponentType<P>) {
  // React.lazy, not next/dynamic: it passes `ref` through in every build.
  const Lazy = lazy(async () => ({ default: pick(await module.load()) }))
  return function LoadedOrLazy(props: P) {
    const [Component] = useState<ComponentType<P>>(() => {
      const loaded = module.loaded()
      return loaded ? pick(loaded) : Lazy
    })
    return <Component {...props} />
  }
}
