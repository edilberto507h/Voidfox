#!/usr/bin/env python3
"""
VoidFOX Builder

Builds VoidFOX from upstream Betterfox.

Features:
- Downloads upstream Betterfox.
- Applies custom preference overlays.
- Validates upstream sections and preferences.
- Detects duplicate preferences.
- Maintains independent VoidFOX build numbers.
- Tracks SHA-256 hashes.
- Generates a preference changelog.
- Skips unchanged files.
- Logs every synchronization locally.
- Uses atomic file writes.

Usage:
    python build.py
    python build.py --upstream PATH
"""

import argparse
import hashlib
import json
import re
import sys
import urllib.request
import urllib.error

from datetime import datetime, timezone
from pathlib import Path


# =====================================================================
# CONFIGURATION
# =====================================================================

UPSTREAM_URL = (
    "https://raw.githubusercontent.com/"
    "yokoffing/Betterfox/main/user.js"
)

ROOT = Path(__file__).resolve().parent

OUTPUT_FILE = ROOT / "user.js"
SNAPSHOT_FILE = ROOT / "upstream" / "betterfox.js"

VERSION_FILE = ROOT / "voidfox-version.json"
CHANGELOG_FILE = ROOT / "CHANGELOG.md"
SYNC_LOG_FILE = ROOT / "sync.log"
GITIGNORE_FILE = ROOT / ".gitignore"

VOIDFOX_VERSION = "1.0"

HEADER_TITLE = "VoidFOX"
HEADER_URL = "https://github.com/edilberto507h/Voidfox"


# =====================================================================
# CUSTOM PREFERENCES
# =====================================================================

OVERLAYS = {

    "FASTFOX": {
        "set": {},
        "remove": [],
        "disable": [],
        "add": [],
    },

    "SECUREFOX": {
        "set": {
            "browser.contentblocking.category": '"standard"',
            "browser.cache.disk.enable": "true",
            "browser.search.suggest.enabled": "true",
        },
        "remove": [],
        "disable": [],
        "add": [],
    },

    "PESKYFOX": {
        "set": {},
        "remove": [
            "browser.ai.control.default",
            "browser.ml.enable",
            "browser.ml.chat.enabled",
            "browser.ml.chat.menu",
            "browser.tabs.groups.smart.enabled",
            "browser.ml.linkPreview.enabled",
            "browser.download.manager.addToRecentDocs",
        ],
        "disable": [],
        "add": [
            ("layout.word_select.eat_space_to_next_word", "false"),
        ],
    },
}


# =====================================================================
# FOOTER
# =====================================================================

FOOTER_BODY = '''
/** PERSONAL PREFERENCES ***/
user_pref("ui.key.menuAccessKeyFocuses", false);

// Ask for confirmation when closing a window with multiple tabs
user_pref("browser.tabs.warnOnClose", true);

// Disable address bar popping out
user_pref("browser.urlbar.openViewOnFocus", false);

// Disable tab previews when hovering over them
user_pref("browser.tabs.hoverPreview.enabled", false);

/** TRY YOURSELF ***/
// PREF: disable Firefox AI features
// user_pref("browser.ai.control.default", "blocked");
// user_pref("browser.ml.enable", false);
// user_pref("browser.ml.chat.enabled", false);
// user_pref("browser.ml.chat.menu", false);
// user_pref("browser.tabs.groups.smart.enabled", false);
// user_pref("browser.ml.linkPreview.enabled", false);

// PREF: don't add downloads to the OS recent-files list
// user_pref("browser.download.manager.addToRecentDocs", false);

// PREF: disable all DRM content
// user_pref("media.eme.enabled", false);

// PREF: disable Firefox Sync
// user_pref("identity.fxaccounts.enabled", false);
// user_pref("dom.push.enabled", false);
// user_pref("dom.push.connection.enabled", false);
// user_pref("browser.tabs.firefox-view", false);

// PREF: disable using the OS's geolocation service
// user_pref("geo.provider.ms-windows-location", false); // [WINDOWS]
// user_pref("geo.provider.use_corelocation", false); // [MAC]
// user_pref("geo.provider.use_gpsd", false); // [LINUX] broken on Linux?
// user_pref("geo.provider.use_geoclue", false); // [FF102+] [LINUX]
'''


# =====================================================================
# REGULAR EXPRESSIONS
# =====================================================================

PREF_RE = re.compile(
    r"""^(\s*)user_pref\s*\(\s*(['"])([^'"]+)\2\s*,\s*(.*?)\s*\)\s*;\s*(.*)$"""
)

SUBHEADER_RE = re.compile(
    r"^\s*/\*\*.*\*\*\*/\s*$"
)

VERSION_RE = re.compile(
    r"version:\s*([0-9]+(?:\.[0-9]+)*)",
    re.IGNORECASE
)


# =====================================================================
# UTILITIES
# =====================================================================

def sha256(data):
    """Calculate SHA-256 hash."""

    if isinstance(data, str):
        data = data.encode("utf-8")

    return hashlib.sha256(data).hexdigest()


def utc_now():
    """Return UTC timestamp."""

    return datetime.now(timezone.utc).isoformat(
        timespec="seconds"
    )


def atomic_write(path, content):
    """Write a file only when its content changes."""

    path.parent.mkdir(parents=True, exist_ok=True)

    if isinstance(content, str):
        content = content.encode("utf-8")

    if path.exists() and path.read_bytes() == content:
        return False

    temporary = path.with_name(path.name + ".tmp")

    try:
        with temporary.open("wb") as file:
            file.write(content)

        temporary.replace(path)

    finally:
        if temporary.exists():
            temporary.unlink()

    return True


# =====================================================================
# DOWNLOAD
# =====================================================================

def fetch_upstream():

    request = urllib.request.Request(
        UPSTREAM_URL,
        headers={
            "User-Agent": "VoidFOX-Builder"
        }
    )

    try:

        with urllib.request.urlopen(
            request,
            timeout=30
        ) as response:

            if response.status != 200:
                raise RuntimeError(
                    f"HTTP error: {response.status}"
                )

            data = response.read()

        if not data:
            raise RuntimeError(
                "Downloaded upstream file is empty."
            )

        text = data.decode("utf-8-sig")

        if "SECTION: FASTFOX" not in text:
            raise RuntimeError(
                "Invalid Betterfox user.js."
            )

        return text

    except urllib.error.URLError as exc:

        raise RuntimeError(
            f"Unable to download Betterfox: {exc}"
        ) from exc


# =====================================================================
# VALIDATION
# =====================================================================

def validate_overlays():

    for section, overlay in OVERLAYS.items():

        groups = [
            set(overlay["set"]),
            set(overlay["remove"]),
            set(overlay["disable"]),
            {key for key, value in overlay["add"]},
        ]

        for index, group in enumerate(groups):

            for other in groups[index + 1:]:

                overlap = group & other

                if overlap:
                    raise ValueError(
                        f"Conflicting preferences in {section}: "
                        f"{', '.join(sorted(overlap))}"
                    )


def marker_index(lines, name):

    for index, line in enumerate(lines):

        if (
            name in line
            and line.lstrip().startswith("*")
        ):
            return index

    raise ValueError(
        f"Missing upstream marker: {name}"
    )


def section_body(lines, start, end):

    start_index = marker_index(lines, start)
    end_index = marker_index(lines, end)

    if end_index <= start_index:
        raise ValueError(
            f"Invalid section order: {start} -> {end}"
        )

    return lines[start_index + 2:end_index - 1]


def drop_empty_subsections(lines):

    output = []
    index = 0

    while index < len(lines):

        if SUBHEADER_RE.match(lines[index]):

            end = index + 1

            while (
                end < len(lines)
                and not SUBHEADER_RE.match(lines[end])
            ):
                end += 1

            if not any(
                line.strip()
                for line in lines[index + 1:end]
            ):
                index = end
                continue

        output.append(lines[index])
        index += 1

    return output


# =====================================================================
# OVERLAY ENGINE
# =====================================================================

def apply_overlay(body, overlay, section):

    output = []

    found = {
        "set": set(),
        "remove": set(),
        "disable": set(),
    }

    stats = {
        "set": 0,
        "remove": 0,
        "disable": 0,
        "add": 0,
    }

    for line in body:

        match = PREF_RE.match(line)

        if not match:
            output.append(line)
            continue

        indent, quote, key, value, trailing = match.groups()

        if key in overlay["remove"]:

            found["remove"].add(key)
            stats["remove"] += 1
            continue

        if key in overlay["disable"]:

            found["disable"].add(key)

            output.append(
                f'{indent}// user_pref("{key}", {value});'
                f'{trailing} [VoidFOX]'
            )

            stats["disable"] += 1
            continue

        if key in overlay["set"]:

            found["set"].add(key)

            output.append(
                f'{indent}user_pref("{key}", '
                f'{overlay["set"][key]});{trailing}'
            )

            stats["set"] += 1
            continue

        output.append(line)

    # SET must always find its upstream preference.
    missing = set(overlay["set"]) - found["set"]

    if missing:
        raise ValueError(
            f"{section}: SET preferences not found: "
            f"{', '.join(sorted(missing))}"
        )

    # REMOVE and DISABLE are warnings.
    for action in ("remove", "disable"):

        missing = (
            set(overlay[action]) - found[action]
        )

        for key in sorted(missing):

            print(
                f"WARNING [{section}]: "
                f"{action.upper()} preference not found: {key}"
            )

    output = drop_empty_subsections(output)

    while output and not output[-1].strip():
        output.pop()

    # Prevent duplicate additions.
    existing = {
        match.group(3)
        for line in output
        if (match := PREF_RE.match(line))
    }

    for key, value in overlay["add"]:

        if key in existing:

            print(
                f"WARNING [{section}]: "
                f"ADD preference already exists: {key}"
            )

            continue

        output.append(
            f'user_pref("{key}", {value});'
        )

        existing.add(key)
        stats["add"] += 1

    print(
        f"[{section}] "
        f"SET: {stats['set']} | "
        f"REMOVE: {stats['remove']} | "
        f"DISABLE: {stats['disable']} | "
        f"ADD: {stats['add']}"
    )

    return output


# =====================================================================
# BANNERS
# =====================================================================

def make_banner(width, *content):

    top = "/" + "*" * (width - 1)
    bottom = "*" * (width - 1) + "/"

    middle = [
        f" * {text}".ljust(width - 1) + "*"
        for text in content
    ]

    return [top, *middle, bottom]


# =====================================================================
# BUILD
# =====================================================================

def build(upstream_text):

    lines = upstream_text.splitlines()

    bx = next(
        (
            index
            for index, line in enumerate(lines)
            if line.lstrip().startswith("* Betterfox")
        ),
        None
    )

    if bx is None or bx == 0:
        raise ValueError(
            "Unable to identify Betterfox header."
        )

    width = len(lines[bx - 1])

    version_match = VERSION_RE.search(upstream_text)

    upstream_version = (
        version_match.group(1)
        if version_match
        else "unknown"
    )

    preamble = lines[:bx - 1]

    header = make_banner(
        width,
        HEADER_TITLE,
        f"version: {VOIDFOX_VERSION} "
        f"(synced with Betterfox v{upstream_version})",
        f"url: {HEADER_URL}",
    )

    fastfox = (
        make_banner(width, "SECTION: FASTFOX")
        + apply_overlay(
            section_body(
                lines,
                "SECTION: FASTFOX",
                "SECTION: SECUREFOX"
            ),
            OVERLAYS["FASTFOX"],
            "FASTFOX"
        )
    )

    securefox = (
        make_banner(width, "SECTION: SECUREFOX")
        + apply_overlay(
            section_body(
                lines,
                "SECTION: SECUREFOX",
                "SECTION: PESKYFOX"
            ),
            OVERLAYS["SECUREFOX"],
            "SECUREFOX"
        )
    )

    peskyfox = (
        make_banner(width, "SECTION: PESKYFOX")
        + apply_overlay(
            section_body(
                lines,
                "SECTION: PESKYFOX",
                "SECTION: SMOOTHFOX"
            ),
            OVERLAYS["PESKYFOX"],
            "PESKYFOX"
        )
    )

    footer = (
        make_banner(width, "SECTION: VoidFOX")
        + FOOTER_BODY.splitlines()
        + [""]
        + make_banner(width, "END: VoidFOX")
    )

    blocks = [
        preamble,
        header,
        fastfox,
        securefox,
        peskyfox,
        footer,
    ]

    output = "\n\n".join(
        "\n".join(block).strip("\n")
        for block in blocks
    )

    output = output.rstrip("\n") + "\n"

    # Detect active duplicate preferences.
    active = {}

    for line_number, line in enumerate(
        output.splitlines(),
        start=1
    ):

        match = PREF_RE.match(line)

        if match:

            key = match.group(3)

            active.setdefault(key, []).append(
                line_number
            )

    duplicates = {
        key: positions
        for key, positions in active.items()
        if len(positions) > 1
    }

    if duplicates:

        details = "; ".join(
            f"{key}: lines {positions}"
            for key, positions in duplicates.items()
        )

        raise ValueError(
            f"Duplicate active preferences: {details}"
        )

    return output, upstream_version


# =====================================================================
# PREFERENCE COMPARISON
# =====================================================================

def extract_preferences(text):

    preferences = {}

    for line in text.splitlines():

        match = PREF_RE.match(line)

        if match:

            key = match.group(3)
            value = match.group(4).strip()

            preferences[key] = value

    return preferences


def compare_preferences(old_text, new_text):

    old = extract_preferences(old_text)
    new = extract_preferences(new_text)

    added = sorted(set(new) - set(old))
    removed = sorted(set(old) - set(new))

    modified = sorted(
        key
        for key in set(old) & set(new)
        if old[key] != new[key]
    )

    return added, removed, modified


def format_preference_changes(old_text, new_text):

    added, removed, modified = compare_preferences(
        old_text,
        new_text
    )

    lines = []

    for key in added:
        lines.append(f"- Added: `{key}` = `{extract_preferences(new_text)[key]}`")

    for key in removed:
        lines.append(f"- Removed: `{key}`")

    old = extract_preferences(old_text)
    new = extract_preferences(new_text)

    for key in modified:
        lines.append(
            f"- Modified: `{key}`: "
            f"`{old[key]}` → `{new[key]}`"
        )

    if not lines:
        lines.append(
            "- No active preference changes detected."
        )

    return lines


# =====================================================================
# VERSION MANAGEMENT
# =====================================================================

def load_version():

    if not VERSION_FILE.exists():
        return {}

    try:

        data = json.loads(
            VERSION_FILE.read_text(encoding="utf-8")
        )

        if not isinstance(data, dict):
            raise ValueError("Invalid version metadata.")

        return data

    except (json.JSONDecodeError, OSError) as exc:

        raise RuntimeError(
            f"Unable to read version metadata: {exc}"
        ) from exc


def create_version(
    previous,
    upstream_version,
    upstream_hash,
    output_hash,
    output_changed,
):

    previous_build = previous.get("build", 0)

    if not isinstance(previous_build, int) or previous_build < 0:
        raise ValueError("Invalid previous build number.")

    upstream_changed = (
        previous.get("upstream_sha256") != upstream_hash
    )

    version_changed = (
        previous.get("voidfox_version") != VOIDFOX_VERSION
    )

    if not previous:
        build_number = 1
    elif output_changed:
        build_number = previous_build + 1
    else:
        build_number = previous_build

    changed = (
        not previous
        or output_changed
        or upstream_changed
        or version_changed
        or previous.get("betterfox_version") != upstream_version
    )

    return {
        "voidfox_version": VOIDFOX_VERSION,
        "build": build_number,
        "full_version": f"{VOIDFOX_VERSION}.{build_number}",
        "betterfox_version": upstream_version,
        "upstream_sha256": upstream_hash,
        "user_js_sha256": output_hash,
        "built_at_utc": (
            utc_now()
            if changed
            else previous["built_at_utc"]
        ),
    }

    
# =====================================================================
# CHANGELOG
# =====================================================================

def update_changelog(
    old_text,
    new_text,
    upstream_version,
    build_number,
    upstream_changed,
    output_changed,
):

    if not upstream_changed and not output_changed:
        return False

    timestamp = datetime.now(timezone.utc).strftime(
        "%Y-%m-%d %H:%M:%S UTC"
    )

    title = (
        f"\n## VoidFOX {VOIDFOX_VERSION}.{build_number}"
        f" - {timestamp}\n"
    )

    lines = [
        title,
        f"- Betterfox upstream: `{upstream_version}`",
        f"- Upstream changed: `{upstream_changed}`",
        f"- VoidFOX user.js changed: `{output_changed}`",
        "",
        "### Preference changes",
    ]

    lines.extend(
        format_preference_changes(old_text, new_text)
    )

    entry = "\n".join(lines) + "\n"

    previous = (
        CHANGELOG_FILE.read_text(encoding="utf-8")
        if CHANGELOG_FILE.exists()
        else "# VoidFOX Changelog\n"
    )

    atomic_write(
        CHANGELOG_FILE,
        previous.rstrip() + "\n\n" + entry
    )

    return True


# =====================================================================
# LOCAL SYNC LOG
# =====================================================================

def ensure_gitignore():

    entry = "/sync.log"

    existing = (
        GITIGNORE_FILE.read_text(encoding="utf-8")
        if GITIGNORE_FILE.exists()
        else ""
    )

    entries = {
        line.strip()
        for line in existing.splitlines()
    }

    if entry not in entries:

        content = existing

        if content and not content.endswith("\n"):
            content += "\n"

        content += entry + "\n"

        atomic_write(GITIGNORE_FILE, content)


def log_sync(
    status,
    upstream_version,
    upstream_changed,
    output_changed,
    build_number,
):

    timestamp = utc_now()

    line = (
        f"[{timestamp}] "
        f"status={status} "
        f"betterfox={upstream_version} "
        f"build={VOIDFOX_VERSION}.{build_number} "
        f"upstream_changed={upstream_changed} "
        f"user_js_changed={output_changed}\n"
    )

    SYNC_LOG_FILE.parent.mkdir(
        parents=True,
        exist_ok=True
    )

    with SYNC_LOG_FILE.open(
        "a",
        encoding="utf-8",
        newline="\n"
    ) as file:

        file.write(line)


# =====================================================================
# MAIN
# =====================================================================

def main():

    parser = argparse.ArgumentParser(
        description="Build VoidFOX from upstream Betterfox."
    )

    parser.add_argument(
        "--upstream",
        help="Use a local Betterfox user.js."
    )

    args = parser.parse_args()

    try:

        validate_overlays()

        # -------------------------------------------------------------
        # GET UPSTREAM
        # -------------------------------------------------------------

        if args.upstream:

            source = Path(args.upstream)

            if not source.is_file():
                raise FileNotFoundError(
                    f"Upstream file not found: {source}"
                )

            upstream_text = source.read_text(
                encoding="utf-8-sig"
            )

            print(f"Using local upstream: {source}")

        else:

            print("Downloading latest Betterfox...")

            upstream_text = fetch_upstream()

        # -------------------------------------------------------------
        # BUILD
        # -------------------------------------------------------------

        print("Building VoidFOX...")

        output, upstream_version = build(
            upstream_text
        )

        # -------------------------------------------------------------
        # READ PREVIOUS FILES
        # -------------------------------------------------------------

        old_output = (
            OUTPUT_FILE.read_text(encoding="utf-8")
            if OUTPUT_FILE.exists()
            else ""
        )

        old_upstream = (
            SNAPSHOT_FILE.read_bytes()
            if SNAPSHOT_FILE.exists()
            else b""
        )

        old_version = load_version()

        upstream_bytes = upstream_text.encode("utf-8")
        output_bytes = output.encode("utf-8")

        # -------------------------------------------------------------
        # CHANGE DETECTION
        # -------------------------------------------------------------

        upstream_changed = (
            old_upstream != upstream_bytes
        )

        output_changed = (
            not OUTPUT_FILE.exists()
            or old_output != output
        )

        upstream_hash = sha256(upstream_bytes)
        output_hash = sha256(output_bytes)

        print()
        print("Checking changes...")

        # -------------------------------------------------------------
        # VERSION
        # -------------------------------------------------------------

        version_data = create_version(
            old_version,
            upstream_version,
            upstream_hash,
            output_hash,
            output_changed,
        )

        build_number = version_data["build"]

        # -------------------------------------------------------------
        # SAVE CHANGED FILES
        # -------------------------------------------------------------

        if output_changed:

            atomic_write(
                OUTPUT_FILE,
                output
            )

            print("Updated: user.js")

        else:

            print("Unchanged: user.js")

        if upstream_changed:

            atomic_write(
                SNAPSHOT_FILE,
                upstream_text
            )

            print("Updated: upstream/betterfox.js")

        else:

            print("Unchanged: upstream/betterfox.js")

        # -------------------------------------------------------------
        # CHANGELOG
        # -------------------------------------------------------------

        if upstream_changed or output_changed:

            update_changelog(
                old_output,
                output,
                upstream_version,
                build_number,
                upstream_changed,
                output_changed,
            )

            print("Updated: CHANGELOG.md")

        else:

            print("Unchanged: CHANGELOG.md")

        # -------------------------------------------------------------
        # VERSION FILE
        # -------------------------------------------------------------

        version_json = json.dumps(
            version_data,
            indent=4,
            ensure_ascii=False
        ) + "\n"

        if atomic_write(
            VERSION_FILE,
            version_json
        ):

            print("Updated: voidfox-version.json")

        # -------------------------------------------------------------
        # GITIGNORE
        # -------------------------------------------------------------

        ensure_gitignore()

        # -------------------------------------------------------------
        # SYNC LOG
        # -------------------------------------------------------------

        status = (
            "UPDATED"
            if upstream_changed or output_changed
            else "NO CHANGES"
        )

        log_sync(
            status,
            upstream_version,
            upstream_changed,
            output_changed,
            build_number,
        )

        # -------------------------------------------------------------
        # SUMMARY
        # -------------------------------------------------------------

        print()
        print("=" * 48)
        print("                 VOIDFOX BUILD")
        print("=" * 48)

        print(f"VoidFOX version : {VOIDFOX_VERSION}")
        print(f"Build number    : {build_number}")
        print(f"Full version    : {version_data['full_version']}")
        print(f"Betterfox       : {upstream_version}")

        print(
            "Upstream        : "
            + ("CHANGED" if upstream_changed else "UNCHANGED")
        )

        print(
            "User.js         : "
            + ("CHANGED" if output_changed else "UNCHANGED")
        )

        print(f"SHA-256         : {output_hash[:16]}...")

        print(
            "Status          : "
            + (
                "SUCCESS - UPDATED"
                if status == "UPDATED"
                else "SUCCESS - NO CHANGES"
            )
        )

        print("=" * 48)

    except (
        OSError,
        ValueError,
        RuntimeError,
        UnicodeError
    ) as exc:

        print(
            f"\nERROR: {exc}",
            file=sys.stderr
        )

        sys.exit(1)


if __name__ == "__main__":
    main()
