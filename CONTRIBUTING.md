# Contributing

Use Python 3.12+, uv and Node.js 24. Follow the README quick start and run its verification commands before submitting changes.

- Keep commerce validation in the shared backend services so REST and MCP enforce the same rules.
- Keep guest capabilities separate from host credentials and checkout permissions.
- Validate provider-selected tool arguments and preserve explicit approval.
- Reuse frontend hooks, menu rows and order components.
- Format Python with Ruff and frontend code with Prettier. Commit lockfiles.
- Test meaningful behavior, including authorization, retries, failed calls and transactions.

Automated tests simulate provider responses. CI must not use real model keys. Intentional live tests consume quota and should use isolated demo accounts.

Describe the problem, resulting behavior and validation in pull requests. Exclude tokens, private database exports and environment files. See SECURITY.md for private reporting.
