"""Render ALL README pictures from the one demo world (scripts/demo_world.py), always with the version of pyproject.toml.

The pictures come from the built UI of the version in pyproject.toml; the version chip and the slot numbers are not typed in
anywhere. Every picture carries a text chunk "aiwerkstatt-version" with the version it was rendered at.
Run (after `cd frontend && npm run build`, needs playwright + Pillow; WebKit for the phone pictures):
  python3 scripts/readme_images.py [--out docs/screenshots] [--work DIR] [--only 02,18,25]
  python3 scripts/readme_images.py --check [--out docs/screenshots]   # strict: every picture shows the pyproject version
Writes 01-17 (scripts/readme_scenes.py: the classic app), 18-19 (company, chat), 20-25 (knowledge, plans, issues, releases,
updates, reports): wide 1280 px and phone 390 px at scale 2 (the classic app wide ones at scale 2). Every picture is rendered
twice with the browser's colour scheme emulated: NN-name.png (light) and NN-name-dark.png (dark). The README shows both with
<picture> and prefers-color-scheme (scripts/readme_images.py --check also verifies the pairs). --scheme light|dark|both.
"""
import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path[:0] = [HERE]
import demo_world as world  # noqa: E402

STAMP = "aiwerkstatt-version"
# (script, scene file in the work folder, picture name, phone picture)
PAGES = [("company", "01-company", "18-company", "18-company-phone"), ("chat", "01-conversation", "19-chat", "19-chat-phone"),
         ("knowledge", "03-doc", "20-knowledge", None), ("plans", "01-list", "21-plans", None),
         ("issues", "01-list", "22-issues", None), ("releases", "01-list", "23-releases", None),
         ("updates", "01-list", "24-updates", None), ("reports", "01-report", "25-report", None)]
SCHEMES = {"light": ("hell", ""), "dark": ("dunkel", "-dark")}   # scheme -> (rundgang colour name, file suffix)
CLASSIC = ["01-login", "02-gallery", "03-project", "03-project-phone", "04-thread", "05-providers", "06-live-app", "07-onboarding",
           "08-usage", "09-users", "10-publish", "10-publish-phone", "11-account", "12-task-model", "12-task-model-phone",
           "12-working", "13-activity", "14-live-agent", "15-queue-priority", "16-review-flow", "17-quota-controller"]


def browser_python():
    """The interpreter that has playwright (this one, else AIW_PLAYWRIGHT_PYTHON); Pillow is only needed by this script."""
    if os.environ.get("AIW_PLAYWRIGHT_PYTHON"):
        return os.environ["AIW_PLAYWRIGHT_PYTHON"]
    try:
        import playwright  # noqa: F401
        return sys.executable
    except ImportError:
        return sys.executable      # no playwright here: point AIW_PLAYWRIGHT_PYTHON at an interpreter that has it


def save(img, path):
    """Save a picture with the version stamp (PNG text chunk)."""
    from PIL.PngImagePlugin import PngInfo
    info = PngInfo()
    info.add_text(STAMP, world.VERSION)
    img.save(path, optimize=True, pnginfo=info)


def stamp_of(path):
    from PIL import Image
    return Image.open(path).text.get(STAMP) if path.endswith(".png") else None


def trim_blank(img, pad=48):
    """Cut the empty page below the content (full-page shots of short pages are as high as the browser window)."""
    from PIL import ImageStat
    g = img.convert("L")
    last = 0
    for y in range(g.height):
        if ImageStat.Stat(g.crop((0, y, g.width, y + 1))).stddev[0] > 6:
            last = y
    return img.crop((0, 0, img.width, min(img.height, last + pad)))


def pictures_in_readme():
    with open(os.path.join(ROOT, "README.md"), encoding="utf-8") as f:
        return sorted(set(re.findall(r"docs/screenshots/([0-9][0-9][\w-]*\.png)", f.read())))


def check(out):
    bad = []
    names = pictures_in_readme()
    for name in names:
        if not name.endswith("-dark.png") and name[:-4] + "-dark.png" not in names:
            bad.append("%s: no dark picture in the README" % name)
    for name in names:
        path = os.path.join(out, name)
        got = stamp_of(path) if os.path.isfile(path) else "missing"
        if got != world.VERSION:
            bad.append("%s: %s (pyproject.toml says %s)" % (name, got or "no stamp", world.VERSION))
    for b in bad:
        print("STALE", b)
    print("README pictures: %s" % ("all at %s" % world.VERSION if not bad else "%d stale" % len(bad)))
    return 1 if bad else 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.path.join(ROOT, "docs", "screenshots"))
    ap.add_argument("--work", default="")
    ap.add_argument("--only", default="", help="comma list of picture numbers, e.g. 02,18")
    ap.add_argument("--scheme", default="both", choices=["light", "dark", "both"], help="which colour scheme(s) to render")
    ap.add_argument("--check", action="store_true", help="only verify the stamps against pyproject.toml")
    ap.add_argument("--crop-only", action="store_true", help="the walk-throughs already ran into --work")
    a = ap.parse_args()
    if a.check:
        return check(a.out)
    from PIL import Image
    only = set(x.strip() for x in a.only.split(",") if x.strip())

    def wanted(n):
        return not only or n[:2] in only
    work = a.work or tempfile.mkdtemp(prefix="aiw-readme-")
    env = dict(os.environ, RUNDGANG_HOEHE="1120")   # the whole chat page in one picture
    env.setdefault("PLAYWRIGHT_BROWSERS_PATH", os.path.join(os.path.expanduser("~"), ".cache", "ms-playwright"))
    schemes = ["light", "dark"] if a.scheme == "both" else [a.scheme]
    farben = ",".join(SCHEMES[x][0] for x in schemes)
    if not a.crop_only:
        # the classic app (01-17), one pass per colour scheme (dark pictures get the suffix -dark)
        sel = ",".join(sorted({n[:2] for n in CLASSIC if wanted(n)}))
        if sel:
            for sch in schemes:
                subprocess.run([browser_python(), os.path.join(HERE, "readme_scenes.py"), "--out", os.path.join(work, "classic"),
                                "--only", sel, "--scheme", sch], check=True, cwd=ROOT, env=env)
        for script, scene, wide, phone in PAGES:
            if not (wanted(wide) or (phone and wanted(phone))):
                continue
            wd = os.path.join(work, script)
            engine = [] if phone else ["--engine", "chromium"]
            # the walk-throughs exit 1 on layout findings in scenes that are not README pictures: only the pictures count here
            done = subprocess.run([browser_python(), os.path.join(HERE, script + "_rundgang.py"), "--out", wd,
                                   "--breiten", "390,1280" if phone else "1280", "--farben", farben] + engine,
                                  cwd=ROOT, env=env)
            need = ["%s-%d-%s.png" % (scene, w, SCHEMES[x][0]) for x in schemes for w in ((390, 1280) if phone else (1280,))]
            missing = [n for n in need if not os.path.isfile(os.path.join(wd, n))]
            if missing:
                raise SystemExit("%s_rundgang.py (exit %d) did not write %s" % (script, done.returncode, ", ".join(missing)))
    os.makedirs(a.out, exist_ok=True)
    for sch in schemes:
        color, suffix = SCHEMES[sch]
        for n in CLASSIC:
            src = os.path.join(work, "classic", n + suffix + ".png")
            if wanted(n) and os.path.isfile(src):
                save(Image.open(src), os.path.join(a.out, n + suffix + ".png"))
        for script, scene, wide, phone in PAGES:
            wd = os.path.join(work, script)
            for pic, width, is_phone in ((wide, 1280, False), (phone, 390, True)):
                if not pic or not wanted(pic):
                    continue
                img = Image.open(os.path.join(wd, "%s-%d-%s.png" % (scene, width, color)))
                if is_phone:   # one screen of the phone, not the whole page
                    img = img.crop((0, 0, img.width, min(img.height, 844 * 2)))
                else:
                    img = trim_blank(img)
                save(img, os.path.join(a.out, pic + suffix + ".png"))
    if not a.work:
        shutil.rmtree(work, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
