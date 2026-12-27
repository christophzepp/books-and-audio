"""Pure excerpts from Lidarr Cleaner. Source ranges and commit in sources.json. GPLv3."""
import fnmatch

PROGRAM_TYPES = (".exe, .bat, .cmd, .com, .scr, .pif, .msi, .vbs, .vbe, .wsf, .hta, .ps1, .reg, .lnk, .dll, "
                 ".sh, .bash, .py, .pl, .rb, .js, .jar, .apk, .dmg")

# The starting list: the old file-cleanup.sh's list without .cue (cue sheets are kept),
# plus files seen in real downloads (.asd, .discogs_id, "from SoulseekQt"), plus programs/scripts.
DEFAULT_JUNK = (".jpg, .jpeg, .png, .gif, .bmp, .tif, .tiff, .nfo, .txt, .log, .lrc, .htm, .html, .url, .pdf, "
                ".m3u, .m3u8, .sfv, .md5, .sha1, .sha256, .ffp, .st5, .accurip, .wvp, .ini, .xml, "
                ".ds_store, thumbs.db, desktop.ini, .smbdelete*, .asd, .discogs_id, from soulseekqt, "
                + PROGRAM_TYPES)

# Extras that are normal next to music. Not on your junk list = kept quietly, not reported as unknown.
KNOWN_EXTRAS = DEFAULT_JUNK + ", .cue, .webp, .jfif, .md, .json, .sqlite, .db"


def parse_patterns(value) -> list:
    """Turns ".jpg, thumbs.db, .smbdelete*" (or a list) into lower-case filename patterns."""
    items = value if isinstance(value, (list, tuple)) else str(value or "").split(",")
    patterns = []
    for item in items:
        p = str(item).strip().lower()
        if not p:
            continue
        if "*" in p or "?" in p:
            patterns.append(p)                 # already a wildcard pattern
        elif p.startswith("."):
            patterns.append("*" + p)           # ".jpg" -> any file ending in .jpg
        else:
            patterns.append(p)                 # "thumbs.db" -> that exact name
    return patterns


def _matches(name: str, patterns: list) -> bool:
    low = name.lower()
    return any(fnmatch.fnmatchcase(low, p) for p in patterns)
