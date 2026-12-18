import { launchTryout } from "./entry"

export async function GET(request: Request) {
  return launchTryout(request)
}
