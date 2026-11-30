#!/usr/bin/env python3
"""Check automatic NFS mounts from fstab against the current mount table.

The module reads whitespace-separated Linux table files, normalizes escaped
and repeated path components, and compares each selected fstab entry with the
visible entry for the same mount point in the mount table.  Exit status reports
configuration mismatches separately from file and parsing errors.
"""

import argparse
import re
import shlex
import sys


def unescape(value):
    """Decode Linux table-style octal escapes, such as ``\\040`` for a space."""
    # fstab and /proc/self/mounts represent whitespace and other special
    # characters as three-digit octal sequences.  Convert every escaped value
    # back to its character before comparing paths or displaying diagnostics.
    return re.sub(r"\\([0-7]{3})", lambda match: chr(int(match.group(1), 8)), value)


def normalize_pathname(value, description, warnings):
    """Collapse repeated slashes and record a warning that the value changed."""
    # Linux normally treats repeated slashes as one separator, so simplify the
    # pathname for comparison and make this normalization visible to the user.
    normalized = re.sub(r"/{2,}", "/", value)
    if normalized != value:
        warnings.append(
            f"WARNING: {description} pathname {value!r} contains repeated slashes; "
            f"using {normalized!r}"
        )
    return normalized


def normalize_source(source, description, warnings):
    """Normalize repeated slashes only in the pathname portion of an NFS source.

    This avoids changing host names or server-specific syntax.  For example,
    ``server:/export//data`` is normalized to ``server:/export/data`` while
    a source with no ``:/`` separator, such as a device name, is unchanged.
    """
    separator = source.rfind(":/")
    if separator < 0:
        return source
    prefix, pathname = source[:separator + 1], source[separator + 1:]
    return prefix + normalize_pathname(pathname, description, warnings)


def read_table(path, fstab=False, warnings=None):
    """Parse an fstab or mount table and return normalized entry tuples.

    Fstab filtering is enabled only by ``fstab=True``: entries for non-NFS
    filesystems and explicitly disabled automatic mounts are skipped.  Mount
    table parsing retains all filesystems so check_mounts can diagnose a mount
    point that has been covered by a non-NFS filesystem.
    """
    if warnings is None:
        warnings = []
    entries = []
    with open(path, encoding="utf-8") as table:
        for line_number, line in enumerate(table, 1):
            # Split lines only after ignoring blank lines and comments.  The
            # first four fields are the only fields needed for this checker.
            fields = line.split()
            if not fields or fields[0].startswith("#"):
                continue
            if len(fields) < 4:
                raise ValueError(f"{path}:{line_number}: expected at least four fields")
            source, target, filesystem, options = (unescape(field) for field in fields[:4])
            location = f"{path}:{line_number}"
            source = normalize_source(source, f"{location} source", warnings)
            target = normalize_pathname(target, f"{location} mountpoint", warnings)
            if fstab and filesystem not in ("nfs", "nfs4"):
                continue
            option_list = options.split(",")
            # noauto entries are excluded unless systemd explicitly requests
            # the mount through x-systemd.automount.  A later or earlier auto
            # option does not override noauto unless auto appears last.
            if (fstab and option_value(option_list, ("auto", "noauto")) == "noauto"
                    and "x-systemd.automount" not in option_list):
                continue
            entries.append((source, target, filesystem, option_list))
    return entries


def option_value(options, names, default=None):
    """Return the effective value of a mount option from a parsed option list.

    Options may be bare flags or key/value pairs.  Iterating left to right
    intentionally makes the final matching option the effective one.
    """
    value = default
    for option in options:
        key, separator, setting = option.partition("=")
        if key in names:
            value = setting if separator else key
    return value


def check_mounts(configured, mounted):
    """Compare configured entries with the visible mounts and build results.

    Each result contains the original configured tuple, the matching mount
    tuple (or None), and a list of human-readable mismatch descriptions.
    Mount tables can contain multiple entries at one target; dictionary
    construction preserves the last entry, matching the currently visible
    mount in the namespace.
    """
    # The last entry at a mount point is the visible mount.
    by_target = {entry[1]: entry for entry in mounted}
    results = []
    for source, target, filesystem, options in configured:
        actual = by_target.get(target)
        errors = []
        if actual is None:
            errors.append("not mounted")
        else:
            actual_source, _, actual_fs, actual_options = actual
            # Source and filesystem values are authoritative identity checks.
            if source != actual_source:
                errors.append(f"source is {actual_source}, expected {source}")
            if actual_fs not in ("nfs", "nfs4"):
                errors.append(f"filesystem is {actual_fs}, expected NFS")
            # Fstab omitting rw/ro means the mount should be read/write.
            access = option_value(options, ("ro", "rw"), "rw")
            actual_access = option_value(actual_options, ("ro", "rw"))
            if access != actual_access:
                errors.append(f"access is {actual_access or 'unknown'}, expected {access}")
            # nfs4 implies protocol version 4; nfs entries require an explicit
            # vers/nfsvers value before it is checked.
            version = option_value(options, ("vers", "nfsvers"), "4" if filesystem == "nfs4" else None)
            actual_version = option_value(actual_options, ("vers", "nfsvers"), "4" if actual_fs == "nfs4" else None)
            minor = option_value(options, ("minorversion",))
            if version == "4" and minor is not None:
                version = f"4.{minor}"
            if version and not (actual_version == version or
                                (version == "4" and actual_version and actual_version.startswith("4."))):
                errors.append(f"version is {actual_version or 'unknown'}, expected {version}")
            # Security may use a colon-separated allowlist of accepted flavors.
            security = option_value(options, ("sec",))
            actual_security = option_value(actual_options, ("sec",))
            if security and actual_security not in security.split(":"):
                errors.append(f"security is {actual_security or 'unknown'}, expected {security}")
        results.append(((source, target, filesystem, options), actual, errors))
    return results


def main(argv=None):
    """Parse command-line arguments, run the check, and report its outcome.

    Warnings are emitted first, followed by concise errors for every mismatch.
    Optional detail and command reports are generated from the same result
    set, and file errors use the process's conventional input/output error
    exit status of 2.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fstab", default="/etc/fstab", help="fstab file (default: /etc/fstab)")
    parser.add_argument("--mounts", default="/proc/self/mounts", help="mount table (default: /proc/self/mounts)")
    parser.add_argument("--details", nargs="?", const="-", metavar="FILE",
                        help="report all NFS mounts to stdout, or to FILE")
    parser.add_argument("--commands", action="store_true", help="print commands to correct failed mounts")
    args = parser.parse_args(argv)

    try:
        # Keep warnings in their read order and print them before mismatch
        # diagnostics so that normalization is clear even when a check fails.
        warnings = []
        configured = read_table(args.fstab, fstab=True, warnings=warnings)
        mounted = read_table(args.mounts, warnings=warnings)
        for warning in warnings:
            print(warning)
        results = check_mounts(configured, mounted)
        # Concise errors are always written to stdout, regardless of --details.
        for (_, target, _, _), _, errors in results:
            for error in errors:
                print(f"{target}: {error}")
        if args.details:
            # Build one report in memory so it can be written either to stdout
            # or to the requested file as one text block.
            lines = []
            for (source, target, filesystem, options), actual, errors in results:
                lines.append(f"{target}: {'ERROR' if errors else 'OK'}")
                lines.append(f"  configured: {source} {filesystem} {','.join(options)}")
                if actual:
                    lines.append(f"  mounted: {actual[0]} {actual[2]} {','.join(actual[3])}")
                else:
                    lines.append("  mounted: no")
                for error in errors:
                    lines.append(f"  error: {error}")
            report = "\n".join(lines)
            if args.details == "-":
                if report:
                    print(report)
            else:
                with open(args.details, "w", encoding="utf-8") as output:
                    if report:
                        print(report, file=output)
        if args.commands:
            # Existing mounts need a remount cycle rather than a remount only,
            # because protocol or security options often cannot be changed in place.
            for (_, target, _, _), actual, errors in results:
                if errors:
                    quoted = shlex.quote(target)
                    if actual:
                        print(f"umount -- {quoted} && mount -- {quoted}")
                    else:
                        print(f"mount -- {quoted}")
        return 1 if any(errors for _, _, errors in results) else 0
    except (OSError, ValueError) as error:
        print(f"check-nfs: {error}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
