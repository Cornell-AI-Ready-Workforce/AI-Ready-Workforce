// Client-side preview of an employee CSV for the Upload CSV dialog. The
// backend parses the file again and decides the real link and skip counts;
// duplicates of links already issued show only there.

const EMAIL = /[^\s,;"'<>]+@[^\s,;"'<>]+\.[a-z]{2,}/gi

export type EmployeeCsvPreview = { rows: number; skipped: number } | { error: string }

/** Rows = unique emails in the allowed domain; skipped = every other email found. */
export function previewEmployeeCsv(text: string, emailDomain: string | null): EmployeeCsvPreview {
  const found = (text.match(EMAIL) ?? []).map((email) => email.toLowerCase())
  if (found.length === 0) return { error: "No email addresses found in the file." }
  const unique = [...new Set(found)]
  const valid = emailDomain ? unique.filter((email) => email.endsWith(`@${emailDomain}`)) : unique
  return { rows: valid.length, skipped: found.length - valid.length }
}
