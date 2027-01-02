"""Create the Linux source distribution. Run in a verified clean source tree.

No desktop installers, host configuration, deployment state or client files.
The build context includes only the audited application inventory and a fixed
list of documentation/build assets. The output's default Compose is standalone.
"""

import argparse
import hashlib
import json
import re
from pathlib import Path, PurePosixPath
import zipfile

ROOT = Path(__file__).resolve().parents[1]
FOLDER = "books-audio"
EXTRA = """
Dockerfile .dockerignore compose.server.yaml versions25.json INSTALLATIONSFREI31.md
PARITY32-ZUGANG.md PARITY32-ARR.md PARITY32-KATALOG.md PARITY32-BEETS.md
INTEGRATION32.html INTEGRATION32.csv
INTEGRATION33.html INTEGRATION33.csv PARITY33-INVENTAR.md PARITY33-BEETS.md
PARITY33-BIBLIOTHEK.md TESTBETRIEB33.md ENTWICKLUNG34.md NTFY35.md RELEASES35.md HOST-NTFY35.md
PARITY31-ARR.md PARITY31-BEETS.md PARITY31-MCP.md PARITY31-KATALOG.md PARITY31-DATENBANK.md
INTEGRATION31.csv INTEGRATION31.html ORIGINALMODULE.md INTEGRATION24.md
BETA36.md NACHTLAUF37.md BETA38.md BETA39.md BETA40.md BETA41.md BETA42.md BETA43.md BETA44.md BETA45.md BETA46.md BETA47.md BETA48.md BETA49.md BETA50.md BETA51.md BETA52.md BETA53.md BETA54.md BETA55.md BETA56.md BETA57.md BETA58.md BETA59.md BETA60.md BETA61.md BETA62.md BETA63.md BETA64.md BETA65.md BETA66.md BETA67.md BETA68.md BETA69.md BETA70.md BETA71.md BETA72.md BETA73.md BETA74.md BETA75.md compose.delivery75.yaml host_plan40/runtime65.patch host_plan40/books-audio-ops67.socket host_plan40/books-audio-ops67@.service compose.catalog54.yaml Sicherheit50.md compose.recovery50.yaml
DOCKGE.md BETRIEB.md DIENSTE26.md HOST22.md MIGRATION22.md RESTORE.md
host_plan40/README.md host_plan40/runtime62.patch host_plan40/plan40.py host_plan40/books_audio_roll60.py host_plan40/dedup_guard59.py host_plan40/library59.py host_plan40/lidarr-dubletten-59.conf host_plan40/books-audio-plan40.service
AI22.md BETA30.md BETA27.md BETA28.md LIDARR29.md CARDCAL26.md LIVETV26.md DAV26.md
TRACKING.md TRACKING26.md SERIES22.md MUSIC22.md
CARE23.md CARE24.md CARE25.md DISCOVERY23.md DISCOVERY24.md DISCOVERY25.md
IMPORTS23.md IMPORTS24.md IMPORTS25.md DIREKT25.md CODECTOOLS25.md
""".split()
CHECKS = """
test_connection_hub74.py test_profile_links74.py test_discovery74.py test_minusabs74.py test_delivery75.cjs
test_central73.py test_services73.py test_music73.py test_ops73.py test_sync73.py
test_dav26.py test_music_batch.py test_music_wave53.py test_music_wave_routes53.py
test_ai72.py test_booksources30.py test_central72.py test_gpodder_relay.py test_lidarr29.py test_livetv26.py test_minuspod_routes27.py test_music72.py test_ops72.py test_services72.py test_sync72.py test_tracking26.py
test_sync71.py test_music71.py test_host71.py test_links71.py test_services71.py
test_backup71.py test_connection_manager.py test_folder_manager.py test_maintenance_settings.py test_admin_runtime.py
test_rpodder_sync27.py test_music_stage56.py
test_music70.py test_ops70.py test_sync70.py test_overview70.py
test_sync.py test_delivery_monitor.py test_native_tracking_relay.py
test_69_ai.py test_diagnosis69.py test_media69.py test_night69.py
test_media63.py test_catalog64.py test_night65.py test_audio66.py test_problems68.py
test_media62.py test_dockge62.py test_registry62.py test_night_budget62.py
test_retirement61.py test_kopia61.py
test_backup60.py test_roll60.py test_reports60.py test_series60.py test_music_queue60.py
test_catalog57.py test_catalog_arr57.py test_catalog_other57.py
test_costs46.py test_ai22.py test_music_pipeline46.py test_library47.py test_media48.py test_attention49.py test_safety50.py test_recovery50.py test_operations_busy51.py test_music_catchup.py
test_music_auto45.py test_music_repair45.py test_music_repair45_tags.py
test_music_watch45.py test_music_watch_sources45.py
test_music_archive44.py test_music_acoustic52.py test_music_identity52.py test_music_recognition52.py test_music_routes52.py test_music_copy52.py test_music_import52.py
test_music_lookup54.py test_music_bitrate54.py test_music_catalog43.py test_music_advice43.py test_progress43.py test_music_batch43.py test_music_fingerprint43.py test_music_match43.py test_music_repair43.py
test_managed40.py test_music_orphans40.py test_transitions40.py test_host_activity40.py test_host_profile40.py test_ntfy40.py
test_tdarr_batch39.py test_tdarr_report39.py test_host38.py test_images38.py test_hibiscus38.py test_ntfy_receipts38.py
test_intro_recovery57.py test_night36.py test_media_plan36.py test_media_adapter36.py test_host36.py test_probe36.py test_protection36.py test_protected37.py
test_catalogue33.py test_inventory33.py test_library33.py test_music_blocks33.py
test_connections34.py test_care34.py test_library34.py
test_ntfy35.py test_ntfy_host35.py test_ntfy_apps35.py test_ntfy_inputs35.py test_releases35.py test_github59.py test_receipt59.py test_status59.py test_dedup_guard59.py test_library_window59.py
test_care33.py test_care25.py test_providers32.py test_providers31.py test_admin_web.py
test_arr23.py test_samples31.py test_discovery23_native.py test_discovery23.py test_music22.py
""".split()
DIRS = {"admin_static", "third_party", "cardcal26_engine", "dav26_engine", "lidarr29_engine", "delivery75"}


def asset(root, name):
    key = PurePosixPath(name)
    if not key.parts or key.is_absolute() or ".." in key.parts or str(key) != name or "\\" in name:
        raise ValueError("Invalid asset path")
    path = root / name
    if path.resolve(strict=True) != path or not path.is_file():
        raise ValueError("Invalid source asset: " + name)
    return path.read_bytes()


def files(root):
    root = root.resolve(strict=True)
    inventory = json.loads(asset(root, "versions25.json"))
    for name in sorted(inventory):
        parts = PurePosixPath(name).parts
        top = len(parts) == 1 and (
            name in {"VERSION", "requirements.txt"} or (name.endswith(".py") and not name.startswith("test_"))
        )
        if not top and (len(parts) < 2 or parts[0] not in DIRS):
            raise ValueError("Unexpected server asset: " + name)
        if any(s.startswith(".") or s in {"node_modules", "__pycache__"} for s in parts) or name.endswith(
            (".key", ".sqlite", ".db", ".env", ".pem", ".enc", ".pyc", ".log", ".exe", ".msi", ".pkg")
        ):
            raise ValueError("Refusing private or host-specific asset: " + name)
        body = asset(root, name)
        if hashlib.sha256(body).hexdigest() != inventory[name]:
            raise ValueError("Inventory mismatch: " + name)
        yield name, body
    # Optional, separately installed Linux reporters, never copied into the image.
    for name in ("collector.py", "observer36.py", "backup_meta.py", "books-kernel35.service", "books-kernel35.timer",
                 "books-meta35.service", "books-meta35.timer", "books-night37.service", "books-night37.timer", "README.md"):
        path = "host_ntfy35/" + name
        yield path, asset(root, path)
    for name in EXTRA:
        yield name, asset(root, name)
    # Keep fixtures out of the service image. Only the independent test
    # recipe receives the exact offline test suite and its dependencies.
    for name in CHECKS:
        yield name, asset(root, name)
    yield "Dockerfile.probe", asset(root, "Dockerfile") + b"\nCOPY test_*.py compose.test33.yaml ./\nCOPY host_plan40/*.py ./host_plan40/\n"
    yield (
        "Dockerfile.probe.dockerignore",
        asset(root, ".dockerignore")
        + ("\n!compose.test33.yaml\n!host_plan40/\n!host_plan40/*.py\n" + "".join("!" + f + "\n" for f in CHECKS)).encode(),
    )
    yield (
        "compose.test33.yaml",
        asset(root, "compose.test33.yaml").replace(
            b"dockerfile: Dockerfile\n", b"dockerfile: Dockerfile.probe\n"
        ),
    )
    # Optional overlays never auto-load and cannot guess a production path or network.
    for name in ("compose.sources29.yaml", "compose.sources30.yaml", "compose.services26.yaml"):
        template = asset(root, name).decode("utf-8")
        template = re.sub(
            r"\$\{([A-Z0-9_]+):-(?:/opt/stacks/[^}]*|media-stack_[^}]*|floppy-network)\}",
            lambda m: "${" + m[1] + ":?Set " + m[1] + "}",
            template,
        )
        yield name, template.replace("compose.dockge.yaml", "compose.yaml").encode("utf-8")
    yield "compose.yaml", asset(root, "compose.server.yaml")
    yield "README.md", asset(root, "INSTALLATIONSFREI31.md")


def build(dest, root=ROOT):
    data = list(files(root))
    with zipfile.ZipFile(dest, mode="x") as archive:
        for name, body in data:
            info = zipfile.ZipInfo(FOLDER + "/" + name, date_time=(2026, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            archive.writestr(info, body, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
    with zipfile.ZipFile(dest) as archive:
        if archive.testzip() is not None or len(set(archive.namelist())) != len(data):
            raise ValueError("Invalid ZIP.")
    return len(data)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Build server ZIP without a host installer")
    parser.add_argument("dest", type=Path)
    opt = parser.parse_args()
    print(build(opt.dest), "Dateien")
