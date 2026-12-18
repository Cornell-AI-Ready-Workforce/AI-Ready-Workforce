import { launchTryout } from "../entry"

export async function GET(request: Request, { params }: { params: Promise<{ key: string }> }) {
  const { key } = await params
  return launchTryout(request, key)
}
