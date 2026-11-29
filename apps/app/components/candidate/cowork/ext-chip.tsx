import { FileIcon, FileTextIcon, MailIcon, PresentationIcon, TableIcon } from "lucide-react"

import { fileTypeLabel } from "@/lib/aiw/cowork-workspace"
import { cn } from "@/lib/utils"

export function FileTypeIcon({ ext, deck = false, className }: { ext: string; deck?: boolean; className?: string }) {
  const label = fileTypeLabel(ext, deck)
  const Icon = label === "Deck" ? PresentationIcon
    : label === "Spreadsheet" ? TableIcon
      : label === "Email" ? MailIcon
        : /^(document|docu|docx?|md|markdown|text|txt)$/i.test(ext) ? FileTextIcon : FileIcon
  return <Icon className={cn("mt-0.5 size-4 shrink-0 text-[var(--color-body)]", className)} aria-label={label} />
}
