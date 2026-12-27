import { useCallback, useEffect, useRef, useState } from "react"

import { Button } from "@/components/ui/button"
import { cn } from "@/lib/utils"

const WIDTH = 800
const HEIGHT = 240

type Props = {
  /** Called with raw base64 PNG (no data: prefix), or null when cleared. */
  onChange: (png: string | null) => void
  label: string
  className?: string
}

/** Finger/pen drawing surface; touch-action is disabled so iPad strokes don't scroll. */
export function SignaturePad({ onChange, label, className }: Props) {
  const canvasRef = useRef<HTMLCanvasElement>(null)
  const drawing = useRef(false)
  const [hasInk, setHasInk] = useState(false)

  const point = useCallback((event: React.PointerEvent<HTMLCanvasElement>) => {
    const canvas = event.currentTarget
    const rect = canvas.getBoundingClientRect()
    return {
      x: ((event.clientX - rect.left) / rect.width) * WIDTH,
      y: ((event.clientY - rect.top) / rect.height) * HEIGHT,
    }
  }, [])

  useEffect(() => {
    const ctx = canvasRef.current?.getContext("2d")
    if (!ctx) return
    ctx.lineWidth = 4
    ctx.lineCap = "round"
    ctx.lineJoin = "round"
    ctx.strokeStyle = "#111111"
  }, [])

  const clear = () => {
    const canvas = canvasRef.current
    canvas?.getContext("2d")?.clearRect(0, 0, WIDTH, HEIGHT)
    setHasInk(false)
    onChange(null)
  }

  return (
    <div className={cn("space-y-2", className)}>
      <div className="flex items-center justify-between">
        <span className="text-sm font-medium">{label}</span>
        <Button
          type="button"
          variant="outline"
          className="h-11 px-5"
          disabled={!hasInk}
          onClick={clear}
        >
          Clear
        </Button>
      </div>
      <canvas
        ref={canvasRef}
        width={WIDTH}
        height={HEIGHT}
        aria-label={label}
        className="w-full touch-none rounded-lg border-2 border-dashed bg-white"
        style={{ aspectRatio: `${WIDTH} / ${HEIGHT}` }}
        onPointerDown={(event) => {
          event.currentTarget.setPointerCapture(event.pointerId)
          drawing.current = true
          const ctx = event.currentTarget.getContext("2d")
          const { x, y } = point(event)
          ctx?.beginPath()
          ctx?.moveTo(x, y)
          ctx?.lineTo(x + 0.01, y)
          ctx?.stroke()
        }}
        onPointerMove={(event) => {
          if (!drawing.current) return
          const ctx = event.currentTarget.getContext("2d")
          const { x, y } = point(event)
          ctx?.lineTo(x, y)
          ctx?.stroke()
        }}
        onPointerUp={(event) => {
          if (!drawing.current) return
          drawing.current = false
          setHasInk(true)
          onChange(event.currentTarget.toDataURL("image/png").split(",")[1])
        }}
        onPointerCancel={() => {
          drawing.current = false
        }}
      />
    </div>
  )
}
