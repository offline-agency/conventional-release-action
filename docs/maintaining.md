# Maintaining the action

## Releasing a new version

Releases of this action are cut by hand, so each one can be published to GitHub Marketplace. The action
does not release itself: its CI runs the public step only in dry-run mode or on events that skip publication.

1. Merge the changes to `main` and wait for the **CI** workflow to pass on that commit.
2. Move the `[Unreleased]` entries in `CHANGELOG.md` under the new version and merge that change too.
3. Open **Releases → Draft a new release**.
   - **Tag**: the new version, for example `v1.1.0`, created on the `main` commit whose CI passed.
   - Select **Publish this Action to the GitHub Marketplace** and keep the **Continuous integration** primary category.
   - Paste the changelog entry as the release notes.
4. Publish the release. Immutable releases are enabled for this repository, so the tag cannot move afterwards.
5. Check the Marketplace page: <https://github.com/marketplace/actions/offline-agency-conventional-release>.

## Updating the `v1` major tag

Consumers use `@v1`. After every compatible release (`v1.x.y`), point `v1` at the same commit:

```sh
git fetch --tags origin
git tag -f v1 "v1.1.0^{commit}"
git push -f origin refs/tags/v1
git rev-parse "v1^{commit}" "v1.1.0^{commit}"   # both lines must match
```

`v1` is a plain tag without a release, so it is not immutable and can be moved. Never move a `vX.Y.Z` tag.

For a breaking change, release `v2.0.0` and create a new `v2` tag. Leave `v1` on the last `v1.x.y` release.

## Third-party actions

`actions/checkout` is pinned to a full commit SHA in `action.yml`. Dependabot proposes updates. Before merging one,
check that the SHA matches the upstream release tag:

```sh
gh api repos/actions/checkout/git/ref/tags/v7.0.1 --jq .object.sha
```

## Tests

`python3 -m coverage run -m unittest discover -s tests -t . -v && python3 -m coverage report` must stay at 100%.
The end-to-end check against a real repository is described in [end-to-end.md](end-to-end.md).
