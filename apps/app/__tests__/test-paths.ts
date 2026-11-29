import { resolve } from "node:path"

export function appPath(relativePath: string): string {
  return resolve(process.cwd(), relativePath)
}
