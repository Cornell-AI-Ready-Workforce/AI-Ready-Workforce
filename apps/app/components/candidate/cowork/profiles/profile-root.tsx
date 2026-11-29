import { type CSSProperties, use } from "react"

import { useTheme } from "@/components/theme-control"
import type { WorkspaceProfile } from "@/lib/aiw/workspace-artifact-types"

import { DocLookContext, docTokenValues } from "@/components/candidate/cowork/doc-theme-tokens"
import { profileStylesheet } from "@/components/candidate/cowork/profiles/index"

/**
 * The attributes of a profile root in the app's DOM: the profile, and the
 * theme's document tokens with the session's look, as a source frame's :root
 * and an output's shadow host carry them. The profile stylesheet reads these
 * tokens, never the app's.
 */
export function useProfileRoot(profile: NonNullable<WorkspaceProfile>): { "data-aiw-profile": string; style: CSSProperties } {
  const { resolved } = useTheme()
  const look = use(DocLookContext)
  return { "data-aiw-profile": profile, style: { colorScheme: resolved, ...docTokenValues(resolved, look) } }
}

/**
 * The profile's stylesheet in the app's DOM, hoisted into the document head
 * once for every root of that profile.
 */
export function ProfileStyle({ profile }: { profile: NonNullable<WorkspaceProfile> }) {
  return <style href={`aiw-profile-${profile}`} precedence="default">{profileStylesheet(profile)}</style>
}
