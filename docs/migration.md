# Migrating from the reusable workflow

Earlier Offline Agency packages called a reusable workflow:

```yaml
  release:
    needs: test
    if: github.event_name == 'push' && github.ref == 'refs/heads/main'
    permissions:
      contents: write
    uses: offline-agency/package-skeleton-laravel/.github/workflows/release.yml@release-workflow-v1
```

Replace it with a regular job that calls the action:

```yaml
  release:
    needs: test
    if: github.event_name == 'push' && github.ref == 'refs/heads/main'
    runs-on: ubuntu-latest
    timeout-minutes: 10
    permissions:
      contents: write
    concurrency:
      group: conventional-release-${{ github.repository }}
      cancel-in-progress: false
    steps:
      - uses: offline-agency/conventional-release-action@v1
```

The differences are as follows:

- `runs-on` and `steps` replace `uses` at job level.
- The reusable workflow set `concurrency` internally. With the action, the caller sets it on the job.
- `needs`, the `if` condition and `contents: write` stay the same.

Version rules, tag annotations and retry behaviour are unchanged. A release that the reusable workflow
started and could not finish is completed by the action on the next run for that commit, and the other way round.

The `release-workflow-v1` branch stays available during the transition, so projects that have not migrated
keep working.
