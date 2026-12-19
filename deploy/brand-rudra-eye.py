"""Apply the RUDRA-AI display brand to the pinned upstream globe checkout."""

import re
import sys
from pathlib import Path

root = Path(sys.argv[1])
brand = re.compile(r"\b(?:god(?:['\u2019]|&#39;|&apos;)?s|rudra) eye(?: view)?\b", re.I)
wordmark = re.compile(r"""GOD'S EYE (<(?:span class="title-accent"|b)>)VIEW""", re.I)
files = (
    "index.html",
    "public/manifest.webmanifest",
    "public/logo.svg",
    "src/ui/views/SceneChromeView.vue",
    "src/ui/views/stories/StoriesHeader.vue",
)
for name in files:
    path = root / name
    original = path.read_bytes()
    text = original.decode("utf-8")
    updated = brand.sub("Rudra EYE", wordmark.sub(r"Rudra \g<1>EYE", text))
    if updated != text:
        path.write_bytes(updated.encode("utf-8"))
