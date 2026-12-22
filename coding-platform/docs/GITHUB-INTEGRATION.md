# GitHub integration

Status (2026-12-22): **implemented, partly tested on the real repository.** `status` and the protected-branch refusal were run against `kaustubhdua/adapt-ai`. Pull requests, checks and issues are tested against a fake GitHub API only, because they need your token and none is set here.

`tools/github_int.py`:

| Command | Uses | Notes |
|---|---|---|
| `status <repo>` | git | remote `owner/name`, branch, ahead/behind, whether a token is set |
| `push <repo> <branch>` | git (your normal credentials) | never `--force`; refuses `main`, `master`, the remote's default branch and anything in `KD_PROTECTED_BRANCHES` unless you pass `--allow-protected` |
| `pr <repo> <branch> --title T [--draft]` | GitHub REST API | base defaults to the repository's default branch; refuses head == base |
| `checks <repo> <sha-or-branch>` | GitHub REST API | Actions runs with status and conclusion |
| `issues <repo>` | GitHub REST API | issues only (pull requests filtered out) |

Nothing here merges a pull request.

**In the UI:** a completed task shows **Open pull request**. After you confirm, the engine pushes the task's branch (the same protected-branch rule applies) and opens a **draft** pull request with the task and its test result in the description, then records the link on the task. It needs `GITHUB_TOKEN` in the engine's environment; without it the button shows the error.

**CI status:** once a task has a pull request, the task shows the latest GitHub Actions run on its branch (passed, failed, running or none) with a link, and a *check again* button; it is not polled. Reads work without a token on public repositories (GitHub allows 60 unauthenticated requests an hour); private repositories need `GITHUB_TOKEN` with Actions: read. Writes (push, pull requests) always need the token.

## Token

Create a fine-grained personal access token for the repository with **Pull requests: read and write**, **Issues: read**, **Actions: read**, then store it for your Windows user only:

```powershell
[Environment]::SetEnvironmentVariable('GITHUB_TOKEN', '<paste>', 'User')
```

The platform reads it from the environment at call time and never writes it to a file or log.

## Planned

- Showing CI status for a task's branch in the Tasks view.
- Cloning a repository by name into a workspace.
