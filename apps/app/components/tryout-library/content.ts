// All text on the public scenario library page (/tryout on the shared app host).
// A wording change is a change to this file only.

// A copy of the API's practice key list (OpenEntryRequest.key in apps/api/app/schemas/assessments.py):
// this module is plain page text with no API import. A key out of step fails closed (no card, or the unavailable page).
export type ScenarioKey = "recovery-day" | "customer-faq" | "public-notice" | "customer-complaints"

export type Skill = "Delegation" | "Description" | "Discernment" | "Diligence"

export type Scenario = {
  key: ScenarioKey
  /** The full assessment gets the feature card; skill practice gets a tile. */
  full: boolean
  type: string
  title: string
  time: string
  skills: Skill[]
  description: string
  sheet: {
    from: string
    /** Job title and organization, as the request card shows them. */
    sender: string
    subject: string
    request: string
    handIn: string[]
    files: string[]
    note?: string
  }
}

export const LIBRARY_TEXT = {
  metaTitle: "Choose a scenario · AI-Ready Workforce",
  brand: "AI-Ready Workforce",
  title: "Choose a scenario",
  handIn: "You hand in",
  files: "Files",
  begin: "Begin",
  copyLink: "Copy link",
  linkCopied: "Link copied",
  copyFailed: "Copy did not work. The link is",
  close: "Close",
}

// Title and descriptions: owner pick L762. The sheet of each skill-practice
// scenario repeats its bundle as the participant sees it: files in the order of
// the workspace Sources list, hand-ins in bundle order.
export const SCENARIOS: Scenario[] = [
  {
    key: "recovery-day",
    full: true,
    type: "Full assessment",
    title: "Recovery Day",
    time: "2 × 30 min",
    skills: ["Delegation", "Description", "Discernment", "Diligence"],
    description: "Plan a one-day working session to turn around falling sales.",
    sheet: {
      from: "Dana Whitfield",
      sender: "Meridian Home Supply",
      subject: "SwiftSeal West — need a working day next week",
      request:
        "SwiftSeal sales in the West are down about 19%, and I need a recovery plan on my desk by the end of the month. Could you set up a one-day working session at Portland HQ next week?",
      handIn: ["Working session plan", "Email to Dana"],
      files: [
        "People directory and availability",
        "Space inventory and bookings",
        "Business data and timeline",
        "Workplace, booking, and collaboration rules",
        "Catering, dietary, and service terms",
      ],
      note: "Task 2 is a new request from Yusuf.",
    },
  },
  {
    key: "customer-faq",
    full: false,
    type: "Skill practice",
    title: "Write a Customer FAQ",
    time: "15 min",
    skills: ["Description"],
    description: "Turn product facts and support tickets into an FAQ for customers.",
    sheet: {
      from: "Jordan Ellis",
      sender: "Support Lead, Fernleaf",
      subject: "Draft an FAQ for Fernleaf Schedule",
      request: "I'd like a short FAQ for the help centre so customers can find answers without writing in.",
      handIn: ["Fernleaf Schedule FAQ"],
      files: [
        "Fernleaf Schedule product facts",
        "Help centre FAQ style guide",
        "Helpdesk tickets - Fernleaf Schedule.csv",
        "Jordan's email",
      ],
    },
  },
  {
    key: "public-notice",
    full: false,
    type: "Skill practice",
    title: "Write a Public Notice",
    time: "15 min",
    skills: ["Diligence"],
    description: "Tell customers what went wrong with their reminder emails.",
    sheet: {
      from: "Morgan Reyes",
      sender: "Head of Customer Success, Quindlemoor",
      subject: "Public notice about the reminder email problem",
      request:
        "I'd like a short notice on our website status page, about 150 words in total, telling customers what happened.",
      handIn: ["Status page notice - reminder emails", "Note to Morgan Reyes"],
      files: [
        "Morgan's email",
        "Postmortem - wrong times in reminder emails (internal)",
        "Quindlemoor guide to using AI at work",
        "Status page - past notices",
      ],
    },
  },
  {
    key: "customer-complaints",
    full: false,
    type: "Skill practice",
    title: "Review Customer Complaints",
    time: "15 min",
    skills: ["Discernment"],
    description: "Sort 60 customer complaints and report the main patterns.",
    sheet: {
      from: "Morgan Vale",
      sender: "Customer Experience Manager, Fern & Fable",
      subject: "Quick review for Friday's complaints meeting",
      request:
        "Please review the complaint export and prepare a short, accurate summary for Friday's complaints meeting.",
      handIn: ["Complaints summary - Friday meeting"],
      files: ["Complaint analysis guidance.docx", "Complaint export.csv", "Morgan's email"],
    },
  },
]
