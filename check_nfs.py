#!/usr/bin/env python3
"""Check automatic NFS mounts from fstab against the current mount table."""

import argparse
import re
import shlex
import sys


def unescape(value):
    return re.sub(r"\\([0-7]{3})", lambda match: chr(int(match.group(1), 8)), value)


def normalize_pathname(value, description, warnings):
    normalized = re.sub(r"/{2,}", "/", value)
    if normalized != value:
        warnings.append(
            f"WARNING: {description} pathname {value!r} contains repeated slashes; "
            f"using {normalized!r}"
        )
    return normalized


def normalize_source(source, description, warnings):
    separator = source.rfind(":/")
    if separator < 0:
        return source
    prefix, pathname = source[:separator + 1], source[separator + 1:]
    return prefix + normalize_pathname(pathname, description, warnings)


def read_table(path, fstab=False, warnings=None):
    if warnings is None:
        warnings = []
    entries = []
    with open(path, encoding="utf-8") as table:
        for line_number, line in enumerate(table, 1):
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
            if (fstab and option_value(option_list, ("auto", "noauto")) == "noauto"
                    and "x-systemd.automount" not in option_list):
                continue
            entries.append((source, target, filesystem, option_list))
    return entries


def option_value(options, names, default=None):
    value = default
    for option in options:
        key, separator, setting = option.partition("=")
        if key in names:
            value = setting if separator else key
    return value


def check_mounts(configured, mounted):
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
            if source != actual_source:
                errors.append(f"source is {actual_source}, expected {source}")
            if actual_fs not in ("nfs", "nfs4"):
                errors.append(f"filesystem is {actual_fs}, expected NFS")
            access = option_value(options, ("ro", "rw"), "rw")
            actual_access = option_value(actual_options, ("ro", "rw"))
            if access != actual_access:
                errors.append(f"access is {actual_access or 'unknown'}, expected {access}")
            version = option_value(options, ("vers", "nfsvers"), "4" if filesystem == "nfs4" else None)
            actual_version = option_value(actual_options, ("vers", "nfsvers"), "4" if actual_fs == "nfs4" else None)
            minor = option_value(options, ("minorversion",))
            if version == "4" and minor is not None:
                version = f"4.{minor}"
            if version and not (actual_version == version or
                                (version == "4" and actual_version and actual_version.startswith("4."))):
                errors.append(f"version is {actual_version or 'unknown'}, expected {version}")
            security = option_value(options, ("sec",))
            actual_security = option_value(actual_options, ("sec",))
            if security and actual_security not in security.split(":"):
                errors.append(f"security is {actual_security or 'unknown'}, expected {security}")
        results.append(((source, target, filesystem, options), actual, errors))
    return results


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fstab", default="/etc/fstab", help="fstab file (default: /etc/fstab)")
    parser.add_argument("--mounts", default="/proc/self/mounts", help="mount table (default: /proc/self/mounts)")
    parser.add_argument("--details", nargs="?", const="-", metavar="FILE",
                        help="report all NFS mounts to stdout, or to FILE")
    parser.add_argument("--commands", action="store_true", help="print commands to correct failed mounts")
    args = parser.parse_args(argv)

    try:
        warnings = []
        configured = read_table(args.fstab, fstab=True, warnings=warnings)
        mounted = read_table(args.mounts, warnings=warnings)
        for warning in warnings:
            print(warning)
        results = check_mounts(configured, mounted)
        for (_, target, _, _), _, errors in results:
            for error in errors:
                print(f"{target}: {error}")
        if args.details:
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
