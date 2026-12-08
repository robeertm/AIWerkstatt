# Releasing (for maintainers)

The release contract is small and deterministic. Follow it and a tag ships a
release; skip a step and CI stops you.

## The version is the single source of truth

The version lives in **one place**: `pyproject.toml`.

```toml
[project]
version = "X.Y.Z"
```

Nothing else defines the version. Everything downstream reads it from here.

## Steps to cut a release

1. **Bump `version`** in `pyproject.toml` to `X.Y.Z`.
2. **Add a matching changelog section.** `CHANGELOG.md` must contain a
   `## X.Y.Z` heading for that exact version. The release pipeline requires it —
   there is no release without a changelog entry.
3. **Re-render the README pictures.** All of them come from one script and one demo world:
   `cd frontend && npm run build`, then `python3 scripts/readme_images.py` (writes `docs/screenshots/01`–`25`, phone
   variants included, and stamps every PNG with the version of `pyproject.toml`). Nothing in a picture is typed in by hand
   (`scripts/demo_world.py` holds the version source, slots, tasks and questions). `python3 scripts/readme_images.py --check`
   fails while any picture shows another version than `pyproject.toml`; run it right after the render and before tagging.
   The unit test `backend/tests/test_readme_images.py` runs in every CI pass and guards the rest: all pictures exist, come
   from one render pass, are never newer than the project version, and no scene script types a released version in.
4. **Merge to the default branch** with CI green (see below).
5. **Tag `vX.Y.Z`** and push the tag.

Tagging `vX.Y.Z` triggers **`.github/workflows/release.yml`**, which builds a
**source archive** `aiwerkstatt-X.Y.Z.tar.gz` plus its checksum file
`aiwerkstatt-X.Y.Z.tar.gz.sha256` and publishes them as a **GitHub pre-release** for the
tag. `promote.yml` checks the published archive (checksum, version inside, compile,
leak scan) and only then makes it "latest". The in-app updater installs exactly that
"latest" release; installs without git refuse to update when the checksum file is
missing or does not match (see [updater.md](updater.md)).

## CI gates every PR

**`.github/workflows/ci.yml`** runs on pull requests and must pass to merge:

- **Leak scan** — `python backend/scrub/scan.py .`. Any **blocking** finding fails
  the job. Run it locally before pushing; it has no third-party dependencies.
- **Tests** — the test suite must pass.

Keep the tag, the `pyproject.toml` version, and the `CHANGELOG.md` heading in lock
step. If they disagree, fix the source before tagging rather than re-tagging.
