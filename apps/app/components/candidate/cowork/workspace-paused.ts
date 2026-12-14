import { createContext } from "react"

// True while the timer is paused (L743). The workspace's dialogs render in a
// portal outside the inert workspace, so each one reads this and stays off
// screen under the paused page. Its own open state is kept for after Resume.
export const WorkspacePausedContext = createContext(false)
