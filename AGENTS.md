# Conventional Commits Guidelines

This repository uses `git-cliff` to generate `CHANGELOG.md` and bump Semantic Versioning tags upon Pull Request merge into `main`.

- **Pull Request Titles:** Every Pull Request title **MUST** follow the Conventional Commits format:
  `<type>(<optional-scope>): <description>`
  - Allowed types: `feat`, `fix`, `ci`, `docs`, `refactor`, `test`, `chore`, `perf`, `build`.
  - Use lowercase for `<type>` and imperative, concise English for `<description>` (e.g., `feat: add release tracking`).
  - Use `!` before `:` (e.g., `feat!: ...`) only for breaking changes.
- **Commit Messages:** All commit messages must follow the same Conventional Commits format.
