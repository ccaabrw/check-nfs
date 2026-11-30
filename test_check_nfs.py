"""Unit tests for the check-nfs automatic NFS mount checker.

Tests use temporary fstab and mount-table text files to exercise parsing,
normalization, mismatch detection, reporting, and command generation.  This
keeps the suite independent of the test host's configured mounts and privileges.
"""

import contextlib
import io
from pathlib import Path
import tempfile
import unittest

import check_nfs


class CheckNfsTests(unittest.TestCase):
    def run_checker(self, fstab, mounts, *options):
        """Create isolated fstab and mounts fixtures, then run the CLI main().

        Temporary files prevent tests from depending on the host's real mount
        namespace or /etc/fstab.  Redirecting stdout lets assertions verify
        warnings, mismatch text, reports, and suggested commands exactly.
        """
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "fstab").write_text(fstab, encoding="utf-8")
            (root / "mounts").write_text(mounts, encoding="utf-8")
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                status = check_nfs.main([
                    "--fstab", str(root / "fstab"), "--mounts", str(root / "mounts"),
                    *options,
                ])
            return status, stdout.getvalue()

    def test_correct_mount_and_skipped_entries(self):
        status, output = self.run_checker(
            "server:/data /data nfs rw,vers=4,sec=krb5:krb5p 0 0\n"
            "server:/manual /manual nfs noauto 0 0\n"
            "/dev/sda /local ext4 defaults 0 0\n",
            "server:/data /data nfs4 rw,vers=4.2,sec=krb5p 0 0\n",
            "--details",
        )
        self.assertEqual(status, 0)
        self.assertIn("/data: OK", output)
        self.assertNotIn("/manual", output)

    def test_reports_option_mismatches_and_command(self):
        status, output = self.run_checker(
            "server:/data /data nfs ro,nfsvers=3,sec=krb5p 0 0\n",
            "server:/data /data nfs4 rw,vers=4.1,sec=sys 0 0\n",
            "--commands",
        )
        self.assertEqual(status, 1)
        self.assertIn("access is rw, expected ro", output)
        self.assertIn("version is 4.1, expected 3", output)
        self.assertIn("security is sys, expected krb5p", output)
        self.assertIn("umount -- /data && mount -- /data", output)

    def test_default_access_and_minor_version(self):
        status, output = self.run_checker(
            "server:/data /data nfs4 defaults,minorversion=1 0 0\n",
            "server:/data /data nfs4 ro,vers=4.2 0 0\n",
        )
        self.assertEqual(status, 1)
        self.assertIn("access is ro, expected rw", output)
        self.assertIn("version is 4.2, expected 4.1", output)

    def test_automatic_overrides_and_systemd_automount(self):
        status, output = self.run_checker(
            "server:/first /first nfs noauto,auto 0 0\n"
            "server:/second /second nfs noauto,x-systemd.automount 0 0\n"
            "server:/manual /manual nfs auto,noauto 0 0\n",
            "",
        )
        self.assertEqual(status, 1)
        self.assertIn("/first: not mounted", output)
        self.assertIn("/second: not mounted", output)
        self.assertNotIn("/manual", output)

    def test_missing_mount_and_escaped_path_are_safely_quoted(self):
        status, output = self.run_checker(
            r"server:/data /mnt/a\040b nfs defaults 0 0" + "\n",
            "",
            "--commands",
        )
        self.assertEqual(status, 1)
        self.assertIn("/mnt/a b: not mounted", output)
        self.assertIn("mount -- '/mnt/a b'", output)

    def test_repeated_slashes_warn_and_match_without_error(self):
        status, output = self.run_checker(
            "server:/export//share /mnt//data nfs defaults 0 0\n",
            "server:/export/share /mnt/data nfs4 rw,vers=4.2 0 0\n",
            "--details",
            "--commands",
        )
        self.assertEqual(status, 0)
        self.assertIn("WARNING:", output)
        self.assertIn("using '/mnt/data'", output)
        self.assertIn("using '/export/share'", output)
        self.assertIn("/mnt/data: OK", output)
        self.assertNotIn("ERROR", output)
        self.assertNotIn("umount", output)
        self.assertNotIn("mount --", output)

    def test_repeated_slashes_in_mount_table_are_normalized(self):
        status, output = self.run_checker(
            "server:/export/share /mnt/data nfs defaults 0 0\n",
            "server:/export//share /mnt//data nfs4 rw,vers=4.2 0 0\n",
        )
        self.assertEqual(status, 0)
        self.assertIn("WARNING:", output)
        self.assertNotIn("ERROR", output)

    def test_wrong_source_and_covered_mount(self):
        status, output = self.run_checker(
            "server:/data /data nfs defaults 0 0\n",
            "server:/data /data nfs rw,vers=3 0 0\n"
            "/dev/sda /data ext4 rw 0 0\n",
        )
        self.assertEqual(status, 1)
        self.assertIn("source is /dev/sda, expected server:/data", output)
        self.assertIn("filesystem is ext4, expected NFS", output)

    def test_details_file_and_errors_to_stdout(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "fstab").write_text("server:/data /data nfs defaults 0 0\n", encoding="utf-8")
            (root / "mounts").write_text("", encoding="utf-8")
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                status = check_nfs.main([
                    "--fstab", str(root / "fstab"), "--mounts", str(root / "mounts"),
                    "--details", str(root / "report"),
                ])
            self.assertEqual(status, 1)
            self.assertIn("/data: not mounted", stdout.getvalue())
            self.assertIn("/data: ERROR", (root / "report").read_text(encoding="utf-8"))

    def test_bad_input_is_reported(self):
        status, output = self.run_checker("incomplete line\n", "")
        self.assertEqual(status, 2)
        self.assertIn("expected at least four fields", output)


if __name__ == "__main__":
    unittest.main()
