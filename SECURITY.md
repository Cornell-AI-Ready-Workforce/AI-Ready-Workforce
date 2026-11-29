# Security policy

## Report a vulnerability

Report a vulnerability through GitHub private vulnerability reporting:

1. Open the **Security** tab of this repository.
2. Select **Report a vulnerability**.
3. Describe the problem, the affected files or endpoints, and the steps to reproduce it.

Do not report a vulnerability in a public issue, pull request, or discussion. Do not put real candidate data in a report. Use synthetic data.

## Scope

In scope: the code in this repository. These areas matter most:

- Tenant isolation: one organization reads or changes the data of another organization. Tenant-owned tables use forced row-level security, and the tenant comes from the signed-in principal.
- Authentication: sign-in, tokens, and launch links for operators, organization staff, and candidates.
- Candidate data: submitted work, recorded conversations, scores, and exports reach a person who must not see them, or personal data appears in logs.

Out of scope:

- Findings that need a compromised operator account.
- Denial of service by request volume.
- Reports from automated scanners with no working reproduction.

Do not test or scan any hosted deployment of this software. Test on your own local stack, set up as the [Quick start](README.md#quick-start) describes.

There is no paid bug bounty.

## Supported versions

The project is pre-release. Security fixes go to the `main` branch only.
