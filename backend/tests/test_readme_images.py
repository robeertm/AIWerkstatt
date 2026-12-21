"""The README pictures come from one render pass of the one demo world (scripts/readme_images.py).

Run: cd backend && python3 -m unittest tests.test_readme_images

Every picture the README shows carries a text chunk "aiwerkstatt-version" (the version of pyproject.toml when it was
rendered). Here: all pictures exist and were rendered in ONE pass (same stamp), the stamp is never newer than the project
version, and no scene script types a released version in by hand (the version comes from scripts/demo_world.py). The strict
rule "the pictures show exactly the version being released" is `python3 scripts/readme_images.py --check`; the release step
renders the set first (docs/releasing.md). No Pillow needed: the PNG chunk is read directly.
"""
import os
import re
import struct
import unittest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
STAMP = b"aiwerkstatt-version"


def read(path):
    with open(os.path.join(ROOT, path), encoding="utf-8") as f:
        return f.read()


def version_tuple(v):
    return tuple(int(x) for x in v.split("."))


def png_stamp(path):
    with open(path, "rb") as f:
        data = f.read()
    pos = 8
    while pos + 8 <= len(data):
        size, kind = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + size]
        if kind == b"tEXt" and body.startswith(STAMP + b"\0"):
            return body[len(STAMP) + 1:].decode("latin-1")
        pos += 12 + size
    return None


def readme_pictures():
    return sorted(set(re.findall(r"docs/screenshots/([0-9][0-9][\w-]*\.png)", read("README.md"))))


class ReadmePictures(unittest.TestCase):
    def test_all_pictures_exist_and_share_one_stamp(self):
        names = readme_pictures()
        self.assertGreaterEqual(len(names), 30)
        stamps = {}
        for n in names:
            path = os.path.join(ROOT, "docs", "screenshots", n)
            self.assertTrue(os.path.isfile(path), n + " is missing")
            stamps[n] = png_stamp(path)
        self.assertNotIn(None, stamps.values(), "pictures without a version stamp: %s" % [n for n, s in stamps.items() if s is None])
        self.assertEqual(len(set(stamps.values())), 1, "pictures from different render passes: %s" % stamps)

    def test_every_picture_comes_light_and_dark_in_a_picture_element(self):
        readme = read("README.md")
        names = readme_pictures()
        light = [n for n in names if not n.endswith("-dark.png")]
        self.assertGreaterEqual(len(light), 30)
        for n in light:
            dark = n[:-4] + "-dark.png"
            self.assertIn(dark, names, n + " has no dark counterpart in the README")
            self.assertIn('<picture><source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/%s"><img src="docs/screenshots/%s"' % (dark, n),
                          readme, n + " is not shown with <picture> and prefers-color-scheme")
            self.assertTrue(os.path.isfile(os.path.join(ROOT, "docs", "screenshots", dark)), dark + " is missing")

    def test_stamp_is_not_newer_than_the_project(self):
        project = re.search(r'^version\s*=\s*"([^"]+)"', read("pyproject.toml"), re.M).group(1)
        stamp = png_stamp(os.path.join(ROOT, "docs", "screenshots", readme_pictures()[0]))
        self.assertLessEqual(version_tuple(stamp), version_tuple(project))

    def test_scene_scripts_do_not_type_the_version_in(self):
        project = version_tuple(re.search(r'^version\s*=\s*"([^"]+)"', read("pyproject.toml"), re.M).group(1))
        # the recent releases (fixture numbers such as a sample repo at 0.8.0 are not this project's version)
        released = {v for v in re.findall(r"^## (\d+\.\d+\.\d+)\b", read("CHANGELOG.md"), re.M)
                    if version_tuple(v)[:2] >= (project[0], max(0, project[1] - 6))}
        feeding = ("company", "chat", "chief_home", "knowledge", "plans", "issues", "releases", "updates", "reports", "errors")
        scripts = [os.path.join(ROOT, "scripts", n + "_rundgang.py") for n in feeding] + [os.path.join(ROOT, "scripts", "readme_scenes.py")]
        for path in scripts:
            for lit in re.findall(r"""["'v](\d+\.\d+\.\d+)["']""", open(path, encoding="utf-8").read()):
                self.assertNotIn(lit, released, "%s types the released version %s in; use demo_world.VERSION" % (os.path.basename(path), lit))


    def test_demo_world_finds_the_root_in_a_flat_supplement(self):
        import importlib.util
        import shutil
        import tempfile
        d = tempfile.mkdtemp(prefix="aiw-flat-")
        self.addCleanup(shutil.rmtree, d, True)
        shutil.copy(os.path.join(ROOT, "scripts", "demo_world.py"), d)
        with open(os.path.join(d, "pyproject.toml"), "w") as f:
            f.write('[project]\nversion = "9.8.7"\n')
        spec = importlib.util.spec_from_file_location("demo_world_flat", os.path.join(d, "demo_world.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        self.assertEqual(mod.VERSION, "9.8.7")
        self.assertEqual(mod.find_root(environ={"AIW_REPO_ROOT": d}), d)


if __name__ == "__main__":
    unittest.main()
