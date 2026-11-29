export function formatCandidateTaskPrompt(prompt: string): string {
  return prompt
    .trim()
    .replace(/^(?:Core-task evidence task|Work simulation task)\s+\d+:\s*/i, "")
    .replace(/\s*Difficulty\s*=\s*[\w-]+\.\s*/gi, " ")
    .replace(/\bsurvey_qa\b/gi, "survey QA")
    .replace(/\s+/g, " ")
    .trim()
}
