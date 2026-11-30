# check-nfs

Check automatic Linux NFS mounts in `/etc/fstab` against `/proc/self/mounts`.
Requires Python 3; no additional packages are needed.

```sh
python3 check_nfs.py
python3 check_nfs.py --details
python3 check_nfs.py --details report.txt --commands
```

Errors are always printed to stdout. `--details` reports all configured
automatic NFS mounts, either to stdout or to the specified file. `--commands`
prints suggested commands for failed mounts. For an existing mount these
unmount and mount it again, since NFS protocol and security settings may not be
changeable with a remount. Review these potentially disruptive commands before
running them with appropriate privileges.

The checker skips `noauto` entries unless `x-systemd.automount` is set.
An automount that has not yet been triggered is reported as not mounted.
Repeated slashes in mountpoint and NFS export pathnames are reduced to a single
slash and reported as warnings; these warnings alone do not make the check fail.
It compares the source and filesystem,
read/write mode (defaulting to `rw`), and any configured `vers`/`nfsvers` and
`sec` options. An `nfs4` entry implies version 4, and version 4 accepts any 4.x
minor version unless `minorversion` is specified. A colon-separated `sec` list
accepts any listed flavor. Other options are shown in the detailed report but
are not checked. Sources are compared literally. The mount table reflects the
current process's mount namespace.

Use `--fstab FILE` and `--mounts FILE` to inspect alternate tables. Exit status
is 0 if all checked mounts match, 1 if any do not, and 2 for input or output
errors. Suggested commands use the system fstab, even when `--fstab` is set.

Run the tests with `python3 -m unittest -v test_check_nfs`.