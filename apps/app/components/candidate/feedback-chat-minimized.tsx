import type { Ref } from "react"
import { MessageCircleIcon } from "lucide-react"

import { Button } from "@/components/ui/button"

// The minimized chat: a pill at the open window's right and bottom edges (L787).
// Its name is the chat's title, plus "New reply" while a reply waits; the live
// region says it when the mark appears. 48 px tall on the pill inputs (DESIGN.md
// §4); the plain classes are the fallback.
export function MinimizedChat({
  label,
  newReply,
  onOpen,
  ref,
}: {
  label: string
  newReply: boolean
  onOpen: () => void
  ref: Ref<HTMLButtonElement>
}) {
  return (
    <div aria-live="polite" className="fixed right-5 bottom-5 z-40">
      <Button
        ref={ref}
        type="button"
        variant="primary"
        aria-expanded={false}
        onClick={onOpen}
        className="pill h-12 gap-2 rounded-full px-4 text-[15px] [--pill-h:23px] [--pill-out:0px] [--pill-px:18px] [--pill-py:13px]"
      >
        <span data-icon="inline-start" className="relative inline-flex shrink-0">
          <MessageCircleIcon className="size-5" aria-hidden="true" />
          {newReply ? (
            <span className="absolute -top-1 -right-1 size-2.5 rounded-full bg-[var(--color-ruby)] ring-2 ring-[var(--color-invert)]">
              <span className="sr-only">New reply</span>
            </span>
          ) : null}
        </span>
        {label}
      </Button>
    </div>
  )
}
