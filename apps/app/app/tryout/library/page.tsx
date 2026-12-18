import type { Metadata } from "next"

import { sceneArt } from "@/components/tryout-library/art/scenes"
import { LIBRARY_TEXT } from "@/components/tryout-library/content"
import { TryoutLibrary } from "@/components/tryout-library/tryout-library"

export const metadata: Metadata = {
  title: LIBRARY_TEXT.metaTitle,
}

export default function TryoutLibraryPage() {
  return <TryoutLibrary art={sceneArt()} />
}
