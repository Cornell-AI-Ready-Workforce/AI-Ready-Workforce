/** Stable DOM id so progress steps can scroll their originating message into view. */
export function messageDomId(id: string) {
  return `cowork-msg-${id}`
}

export function changeSetDomId(id: string) {
  return `cowork-changeset-${id}`
}
