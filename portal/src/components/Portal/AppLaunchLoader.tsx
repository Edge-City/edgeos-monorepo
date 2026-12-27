/**
 * Waiting screen while an app opens: wave lines drift behind the message
 * (static under prefers-reduced-motion, see `.app-launch-waves`).
 */
export function AppLaunchLoader({ children }: { children: React.ReactNode }) {
  return (
    <div
      data-edgeos-part="app-launch-loader"
      className="relative isolate flex min-h-40 w-full max-w-sm items-center justify-center overflow-hidden rounded-[calc(var(--radius)+0.5rem)] border bg-card px-8 py-10"
    >
      <div
        aria-hidden="true"
        className="app-launch-waves absolute inset-0 -z-10"
      />
      {children}
    </div>
  )
}
