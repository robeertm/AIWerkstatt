"""Updater failure cases: table "case x behaviour" for both install kinds (git checkout, release archive).

Every case ends the same way: the running version stays, user data / .env / override stay, no container is
changed, and the reason is named in plain words (exit code + last-result). Same harness as
tests.test_self_update_script (throw-away origin, releases folder, fake docker).

  case                                      git install        archive install
  no network (remote / release info)        exit 3, unchanged  exit 3, unchanged
  release names a tag that does not exist   exit 3, unchanged  exit 6, unchanged (no checksum file)
  release without archive or checksum       (n/a: git tag)     exit 6 / 3, unchanged
  half-loaded archive (cut off)             (n/a)              exit 6, unchanged, stage removed
  archive that is not an archive            (n/a)              exit 6, unchanged
  older version offered                     exit 5, unchanged  exit 5, unchanged
  same version offered                      exit 0, unchanged  exit 0, unchanged

Run: cd backend && python3 -m pytest -q -n 2 tests/test_updater_fehler.py
"""
import os
import shutil

from tests import test_self_update_script as base

git, snapshot = base.git, base.snapshot


class Cases:
    """Mixed into the two install kinds. Needs self.proj, self.upd() and self.before()/self.unchanged()."""

    def run_update(self, proj, **extra):
        # The script runs `git config --global --add safe.directory`. With the harness default (/dev/null) a root
        # user (container test runs) would replace /dev/null by a plain file; own throw-away config file instead.
        extra.setdefault("GIT_CONFIG_GLOBAL", os.path.join(self.t, "gitconfig-global"))
        return super().run_update(proj, **extra)

    def named(self, r, text):
        self.assertIn(text, r.stderr, r.stdout + r.stderr)
        self.assertTrue(self.last_result(self.proj).startswith("%d " % r.returncode))

    def test_no_network_for_the_release_info(self):
        self.publish("1.1.0")
        os.remove(self.latest)
        before = self.before()
        r = self.upd()
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.unchanged(before, r)

    def test_older_version_offered_is_refused(self):
        self.publish("0.9.0")
        before = self.before()
        r = self.upd()
        self.assertEqual(r.returncode, 5, r.stdout + r.stderr)
        self.unchanged(before, r)

    def test_release_names_a_tag_that_does_not_exist(self):
        self.publish("1.1.0", promote=False)
        self.set_latest("v1.2.0")        # announced, never pushed
        before = self.before()
        r = self.upd()
        self.assertEqual(r.returncode, self.NO_TAG_RC, r.stdout + r.stderr)
        self.unchanged(before, r)


class GitFehler(Cases, base.GitInstall):
    NO_TAG_RC = 3     # the tag cannot be fetched

    def before(self):
        return self.head()

    def unchanged(self, before, r):
        self.assertEqual(self.head(), before, r.stdout + r.stderr)
        self.assertEqual(self.changing_calls(), [])
        self.assertEqual(self.containers(), self.initial)
        self.assert_data_kept(self.proj)

    def test_no_network_for_the_remote(self):
        self.publish("1.1.0")
        git(self.proj, "remote", "set-url", "origin", os.path.join(self.t, "missing.git"))
        before = self.before()
        r = self.upd()
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.unchanged(before, r)

    def test_same_version_offered_changes_nothing(self):
        before = self.before()
        r = self.upd()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.unchanged(before, r)


class ArchiveFehler(Cases, base.ArchiveInstall):
    NO_TAG_RC = 6     # no checksum file under that tag

    def before(self):
        return snapshot(self.proj)

    def unchanged(self, before, r):
        self.assert_unchanged(before, r)
        self.assert_data_kept(self.proj)

    def arc(self, v="1.1.0"):
        return os.path.join(self.releases, "v" + v, "aiwerkstatt-%s.tar.gz" % v)

    def test_no_network_for_the_download(self):
        self.publish("1.1.0")
        before = self.before()
        r = self.upd(UPDATE_DOWNLOAD_BASE="file://" + os.path.join(self.t, "gone"))
        self.assertEqual(r.returncode, 6, r.stdout + r.stderr)    # the first file asked for is the checksum
        self.named(r, "pre-check failed")
        self.unchanged(before, r)

    def test_release_without_the_archive(self):
        self.publish("1.1.0")
        os.remove(self.arc())
        before = self.before()
        r = self.upd()
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.named(r, "download of aiwerkstatt-1.1.0.tar.gz failed")
        self.unchanged(before, r)

    def test_release_without_any_asset(self):
        self.publish("1.1.0")
        shutil.rmtree(os.path.join(self.releases, "v1.1.0"))
        before = self.before()
        r = self.upd()
        self.assertEqual(r.returncode, 6, r.stdout + r.stderr)
        self.named(r, "no checksum file")
        self.unchanged(before, r)

    def test_half_loaded_archive_fails_the_checksum(self):
        self.publish("1.1.0")
        data = open(self.arc(), "rb").read()
        open(self.arc(), "wb").write(data[: len(data) // 2])      # checksum file names the full file
        before = self.before()
        r = self.upd()
        self.assertEqual(r.returncode, 6, r.stdout + r.stderr)
        self.named(r, "checksum mismatch")
        self.unchanged(before, r)

    def test_cut_off_archive_with_a_matching_checksum_is_not_unpacked(self):
        self.publish("1.1.0")
        data = open(self.arc(), "rb").read()
        open(self.arc(), "wb").write(data[: len(data) // 2])
        self.write_sha("1.1.0")                                    # checksum of the cut file: still unreadable
        before = self.before()
        r = self.upd()
        self.assertEqual(r.returncode, 6, r.stdout + r.stderr)
        self.named(r, "archive cannot be")
        self.unchanged(before, r)

    def test_a_file_that_is_no_archive_is_refused(self):
        self.publish("1.1.0")
        open(self.arc(), "w").write("<html>502 Bad Gateway</html>")
        self.write_sha("1.1.0")
        before = self.before()
        r = self.upd()
        self.assertEqual(r.returncode, 6, r.stdout + r.stderr)
        self.unchanged(before, r)

    def test_unreadable_checksum_file_is_refused(self):
        self.publish("1.1.0")
        open(self.arc() + ".sha256", "w").write("not a checksum\n")
        before = self.before()
        r = self.upd()
        self.assertEqual(r.returncode, 6, r.stdout + r.stderr)
        self.named(r, "checksum file is not readable")
        self.unchanged(before, r)

    def test_same_version_offered_changes_nothing(self):
        before = self.before()
        r = self.upd()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.unchanged(before, r)
