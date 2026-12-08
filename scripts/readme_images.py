"""Render the README pictures of the company view and the Chief chat from the one demo world (scripts/demo_world.py).

The pictures come from the built UI of the version in pyproject.toml; the version chip and the slot numbers are not typed in
anywhere. Run (after `cd frontend && npm run build`, needs playwright + Pillow):
  python3 scripts/readme_images.py [--out docs/screenshots] [--work DIR]
Writes 18-company.png, 18-company-phone.png, 19-chat.png, 19-chat-phone.png (light, wide 1280 px and phone 390 px at scale 2).
"""
import argparse
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.path.join(ROOT, "docs", "screenshots"))
    ap.add_argument("--work", default="")
    ap.add_argument("--crop-only", action="store_true", help="the walk-throughs already ran into --work")
    a = ap.parse_args()
    from PIL import Image
    work = a.work or tempfile.mkdtemp(prefix="aiw-readme-")
    for name in () if a.crop_only else ("company", "chat"):
        subprocess.run([sys.executable, os.path.join(HERE, name + "_rundgang.py"), "--out", work,
                        "--breiten", "390,1280", "--farben", "hell"], check=True, cwd=ROOT,
                       env=dict(os.environ, RUNDGANG_HOEHE="1120"))   # the whole chat page in one picture
    for src, dst, phone in (("01-company-1280-hell", "18-company", False), ("01-company-390-hell", "18-company-phone", True),
                            ("01-conversation-1280-hell", "19-chat", False), ("01-conversation-390-hell", "19-chat-phone", True)):
        img = Image.open(os.path.join(work, src + ".png"))
        if phone:   # one screen of the phone, not the whole page
            img = img.crop((0, 0, img.width, min(img.height, 844 * 2)))
        img.save(os.path.join(a.out, dst + ".png"), optimize=True)
    if not a.work:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    main()
