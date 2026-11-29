import type { Browser } from "@e2e-dev/web"

export const WAIT_HEADLINES = ["Preparing your feedback", "Your reviewers are reading your session", "Still writing your feedback"]

type WaitWatch = { renders: number; stepperFaults: string[]; scoreOnWaitCard: boolean; confidenceOnWaitCard: string | null; duplicateDurationOnWaitCard: boolean }

// Install before opening the candidate page. Once the document has finished
// loading, sample the wait card one animation frame after each DOM change.
export function watchWaitCard(browser: Browser) {
  return browser.addInitScript((headlines: string[]) => {
    const watch: WaitWatch = { renders: 0, stepperFaults: [], scoreOnWaitCard: false, confidenceOnWaitCard: null, duplicateDurationOnWaitCard: false }
    ;(window as unknown as { e2eWaitWatch: WaitWatch }).e2eWaitWatch = watch
    let scheduled = false
    const sample = () => {
      scheduled = false
      const status = Array.from(document.querySelectorAll('main [role="status"]'))
        .find((node) => headlines.includes(node.querySelector("h1")?.textContent ?? ""))
      if (!status) return
      watch.renders += 1
      const steps = status.querySelectorAll("ol > li").length
      const live = status.querySelectorAll('ol > li[aria-current="step"]').length
      const fault = `${steps} steps, ${live} live`
      if ((steps !== 3 || live !== 1) && !watch.stepperFaults.includes(fault)) watch.stepperFaults.push(fault)
      const text = status.textContent ?? ""
      if (/\d\s*\/\s*5\b/.test(text)) watch.scoreOnWaitCard = true
      if (/confiden/i.test(text)) watch.confidenceOnWaitCard = text
      const estimates = (status as HTMLElement).innerText.match(/\b(?:\d+\s*[–-]\s*\d+|two\s+to\s+three)\s+minutes\b/gi) ?? []
      if (estimates.length > 1) watch.duplicateDurationOnWaitCard = true
    }
    const schedule = () => {
      if (scheduled) return
      scheduled = true
      requestAnimationFrame(sample)
    }
    const arm = () => {
      new MutationObserver(schedule).observe(document, { subtree: true, childList: true, characterData: true, attributes: true })
      schedule()
    }
    if (document.readyState === "complete") arm()
    else document.addEventListener("readystatechange", () => {
      if (document.readyState === "complete") arm()
    })
  }, WAIT_HEADLINES)
}

export const readWaitWatch = (browser: Browser) => browser.evaluate(() => (window as unknown as { e2eWaitWatch: WaitWatch }).e2eWaitWatch)
