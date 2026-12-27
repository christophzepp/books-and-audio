"""Event artwork adapted from Cleanuparr NotificationProviderBase / EmailProvider.cs.
GPLv3, see third_party/care/cleanuparr/LICENSE. Never fetch images, delegate HTTPS
rendering to explicitly enabled providers using public poster identifiers only.
"""

import re

CHANNELS = ("apprise", "discord", "telegram", "notifiarr", "email", "webhook")
PATTERNS = (
    r"image\.tmdb\.org/t/p/(?:w(?:92|154|185|342|500|780)|original)/[A-Za-z0-9_-]{1,80}\.(?:jpg|jpeg|png|webp)",
    r"(?:artworks|thetvdb)\.thetvdb\.com/banners/(?:v4/series/\d+/posters|posters|series/\d+/posters)/[A-Za-z0-9_-]{1,80}\.(?:jpg|png)",
    r"coverartarchive\.org/release(?:-group)?/[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}/(?:front|[0-9]{1,20})(?:-(?:250|500|1200))?(?:\.jpg)?",
    r"i\.scdn\.co/image/[a-f0-9]{40,64}",
)


def clean(value):
    if not isinstance(value, str) or len(value) > 256:
        return ""
    return (
        value if any(re.fullmatch("https://" + pat, value) for pat in PATTERNS) else ""
    )


def artwork(row):
    # The *arr APIs return a local thumbnail URL and, occasionally, a public remoteUrl.
    # Never export local URLs, signed CDNs, titles, authorization headers or query strings.
    if not isinstance(row, dict):
        return ""
    for key in ("movie", "series", "album", "book", "artist", "episode", ""):
        source = row.get(key) if key else row
        if not isinstance(source, dict):
            continue
        pictures = source.get("images")
        if not isinstance(pictures, list):
            continue
        for picture in pictures[:25]:
            if not isinstance(picture, dict) or str(
                picture.get("coverType", "")
            ).lower() not in ("cover", "poster", "album", "front"):
                continue
            image = clean(picture.get("remoteUrl")) or clean(picture.get("url"))
            if image:
                return image
    return ""
