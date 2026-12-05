# End-to-end verification

Unit tests cover the release logic with real Git repositories and a simulated Releases API. CI also runs the
public step (`uses: ./`):

| CI job | Event | What it proves |
| --- | --- | --- |
| `action-skips` | pull request, tag push | The guard reports `skipped` and checks nothing out. |
| `action-dry-run` | push to `main` (Linux and macOS) | `GITHUB_ACTION_PATH` resolves, the guard passes, the reserved full checkout is at `GITHUB_SHA`, and the script computes a result without writing. |
| `distribution` | push, same-repository pull request | The tarball GitHub serves for the commit contains every file that `action.yml` loads. |

Real publication is verified in a separate demo repository, never in a customer project. Use a private
repository so the private-consumer path is covered too:

1. Create a private repository with the workflow from [`examples/release.yml`](../examples/release.yml). To test a
   candidate commit before it is released, use `@<full SHA>` instead of `@v1`.
2. Push `fix: ...` to `main` → expect `v0.0.1`. Then push `feat: ...` → expect `v0.1.0`. Then push `docs: ...` →
   expect `no-release`.
3. Open a pull request → the `release` job is skipped.
4. Push a tag → the workflow does not run, because it only listens to branch pushes.
5. Re-run the latest release job → `already-released`.
6. Re-run an older job after a newer release exists → `superseded`.
