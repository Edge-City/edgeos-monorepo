"use client"

import { Eraser } from "lucide-react"
import { useCallback, useEffect, useRef, useState } from "react"
import { useTranslation } from "react-i18next"
import type { WaiverMark } from "@/client"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { cn } from "@/lib/utils"

const CANVAS_WIDTH = 600
const CANVAS_HEIGHT = 200

type Mode = "drawn" | "typed"

interface SignatureInputProps {
  id: string
  label: string
  value: WaiverMark | null
  onChange: (value: WaiverMark | null) => void
  invalid?: boolean
}

/** Drawn (pointer: touch, pen, mouse) or typed signature. Emits a PNG as raw base64. */
export function SignatureInput({
  id,
  label,
  value,
  onChange,
  invalid,
}: SignatureInputProps) {
  const { t } = useTranslation()
  const [mode, setMode] = useState<Mode>("drawn")
  const [typed, setTyped] = useState("")
  const canvasRef = useRef<HTMLCanvasElement>(null)
  const drawing = useRef(false)
  const last = useRef<{ x: number; y: number } | null>(null)
  const dirty = useRef(false)

  const context = useCallback(() => {
    const ctx = canvasRef.current?.getContext("2d")
    if (!ctx) return null
    ctx.lineWidth = 3
    ctx.lineCap = "round"
    ctx.lineJoin = "round"
    ctx.strokeStyle = "#111827"
    return ctx
  }, [])

  const point = (event: React.PointerEvent<HTMLCanvasElement>) => {
    const canvas = event.currentTarget
    const rect = canvas.getBoundingClientRect()
    return {
      x: ((event.clientX - rect.left) * CANVAS_WIDTH) / rect.width,
      y: ((event.clientY - rect.top) * CANVAS_HEIGHT) / rect.height,
    }
  }

  const start = (event: React.PointerEvent<HTMLCanvasElement>) => {
    event.currentTarget.setPointerCapture(event.pointerId)
    drawing.current = true
    last.current = point(event)
    const ctx = context()
    if (ctx) {
      // A tap leaves a dot.
      ctx.beginPath()
      ctx.moveTo(last.current.x, last.current.y)
      ctx.lineTo(last.current.x + 0.01, last.current.y)
      ctx.stroke()
      dirty.current = true
    }
  }

  const move = (event: React.PointerEvent<HTMLCanvasElement>) => {
    if (!drawing.current || !last.current) return
    const ctx = context()
    if (!ctx) return
    const next = point(event)
    ctx.beginPath()
    ctx.moveTo(last.current.x, last.current.y)
    ctx.lineTo(next.x, next.y)
    ctx.stroke()
    last.current = next
  }

  const end = () => {
    if (!drawing.current) return
    drawing.current = false
    last.current = null
    const canvas = canvasRef.current
    if (canvas && dirty.current) {
      onChange({
        kind: "drawn",
        data: canvas.toDataURL("image/png").split(",")[1] ?? "",
      })
    }
  }

  const clear = () => {
    const canvas = canvasRef.current
    canvas?.getContext("2d")?.clearRect(0, 0, CANVAS_WIDTH, CANVAS_HEIGHT)
    dirty.current = false
    onChange(null)
  }

  // Switching tabs unmounts the canvas; reset state so value always matches what is shown.
  // biome-ignore lint/correctness/useExhaustiveDependencies: only react to the tab switch
  useEffect(() => {
    dirty.current = false
    onChange(
      mode === "typed" && typed.trim()
        ? { kind: "typed", data: typed.trim() }
        : null,
    )
  }, [mode])

  return (
    <div className="space-y-2">
      <div className="flex items-center justify-between gap-2">
        <label htmlFor={id} className="text-sm font-medium">
          {label}
        </label>
        <div className="inline-flex rounded-md border p-0.5 text-sm">
          {(["drawn", "typed"] as const).map((option) => (
            <button
              key={option}
              type="button"
              onClick={() => setMode(option)}
              aria-pressed={mode === option}
              className={cn(
                "min-h-9 rounded px-3",
                mode === option
                  ? "bg-primary text-primary-foreground"
                  : "text-muted-foreground",
              )}
            >
              {t(`waivers.signature_${option === "drawn" ? "draw" : "type"}`)}
            </button>
          ))}
        </div>
      </div>
      {mode === "drawn" ? (
        <div>
          <canvas
            id={id}
            ref={canvasRef}
            width={CANVAS_WIDTH}
            height={CANVAS_HEIGHT}
            onPointerDown={start}
            onPointerMove={move}
            onPointerUp={end}
            onPointerCancel={end}
            aria-label={label}
            className={cn(
              "aspect-[3/1] w-full touch-none rounded-md border bg-white",
              invalid && "border-destructive",
            )}
          />
          <div className="mt-1 flex items-center justify-between text-xs text-muted-foreground">
            <span>{t("waivers.signature_hint")}</span>
            <Button
              type="button"
              variant="ghost"
              size="sm"
              onClick={clear}
              disabled={!value}
            >
              <Eraser className="mr-1 h-4 w-4" aria-hidden="true" />
              {t("waivers.signature_clear")}
            </Button>
          </div>
        </div>
      ) : (
        <Input
          id={id}
          value={typed}
          maxLength={255}
          autoComplete="off"
          placeholder={t("waivers.signature_typed_placeholder")}
          onChange={(event) => {
            setTyped(event.target.value)
            onChange(
              event.target.value.trim()
                ? { kind: "typed", data: event.target.value.trim() }
                : null,
            )
          }}
          className={cn("h-12 text-lg italic", invalid && "border-destructive")}
        />
      )}
    </div>
  )
}
