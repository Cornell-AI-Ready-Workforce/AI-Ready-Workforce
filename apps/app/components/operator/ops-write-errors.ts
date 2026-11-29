import { OperatorApiError, operatorErrorMessage } from "@/lib/aiw/operator-client"

// The ops scenario screens' error copy, apart from ops-scenarios.tsx, which may not grow
// (file_size_baseline.json).

// Copy for the assign, remove and upload error codes (owner picks,
// 2026-09-30); other failures show the BFF detail.
const WRITE_ERRORS: Record<string, string> = {
  scenario_draft: "Publish this scenario before adding it.",
  scenario_already_assigned: "This scenario is already assigned.",
  scenario_unavailable: "This scenario isn't available to this organization.",
  scenario_publication_invalid: "This scenario failed its publish checks.",
  scenario_library_unconfigured: "Scenario library not set up. Run make create-scenario-library.",
  scenario_not_assigned: "Add this scenario to the organization first.",
  assessment_run_closed: "This scenario's assessment run is closed.",
  employee_csv_too_large: "The file is over 1 MB. Remove extra columns or split it.",
  employee_csv_too_many_rows: "The file has more than 10,000 rows. Split it and upload each part.",
  employee_csv_invalid_header: 'The file needs one column named "email".',
  employee_csv_no_rows: "The file has no email rows.",
  employee_csv_invalid: "Save the file as UTF-8 CSV and try again.",
  employee_csv_invalid_file_name: "Rename the file. Use 255 characters or fewer.",
  employee_domain_unconfigured: "This organization has no email domain.",
  scenario_assignment_not_found: "This scenario was already removed.",
  scenario_slug_taken: "Another scenario uses this Scenario ID.",
  scenario_arm_changed: "This scenario had another arm before removal. Add it with that arm.",
  feedback_arm_requires_two_tasks: "Needs a two-task scenario",
  scenario_retired: "This scenario is retired.",
  scenario_not_published: "Only a published scenario can be retired.",
  scoring_protocol_retired: "This scenario uses a retired scorer.",
  scoring_unit_required: "This scenario has no scoring unit. Push its bundle with a scoring/ folder.",
}

export function writeErrorMessage(error: unknown): string {
  if (!(error instanceof OperatorApiError)) return operatorErrorMessage(error)
  if (error.errorCode === "employee_csv_invalid" && error.row !== null) return `Row ${error.row} isn't valid (header not counted).`
  return WRITE_ERRORS[error.errorCode] ?? operatorErrorMessage(error)
}
