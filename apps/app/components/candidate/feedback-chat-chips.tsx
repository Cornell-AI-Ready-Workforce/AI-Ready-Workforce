import { Button } from "@/components/ui/button"

// The feedback chat's suggestion chips: pills on the default inputs (DESIGN.md
// §4). rounded-full and py-1, with the Button's px-3, are the fallback where
// the browser has no lh, cap or :has().
export function FeedbackChatChipRow({
  chips,
  disabled,
  onSend,
}: {
  chips: string[]
  disabled: boolean
  onSend: (text: string) => void
}) {
  return (
    <div className="flex flex-wrap gap-1.5 border-t border-border-default px-4 py-2.5">
      {chips.map((chip) => (
        <Button
          key={chip}
          type="button"
          variant="ghost"
          size="sm"
          disabled={disabled}
          onClick={() => onSend(chip)}
          className="pill h-auto whitespace-normal rounded-full border-[var(--color-accent)] bg-[var(--color-surface-card)] py-1 text-left text-[13px]"
        >
          {chip}
        </Button>
      ))}
    </div>
  )
}
