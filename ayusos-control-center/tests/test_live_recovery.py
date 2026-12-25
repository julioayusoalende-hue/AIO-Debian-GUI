import contextlib
import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "package/usr/lib/aio-debian-gui/extensions"))
sys.path.insert(0, str(ROOT.parent / "package/usr/lib/aio-debian-gui"))
from ayusos.aio_core import ayusos_live_recovery as live, ayusos_recovery, ayusos_snapshots

UUID = "12345678-1234-1234-1234-123456789abc"
OTHER = "01234567-1234-1234-1234-123456789abc"
SID = "2026-12-25_12-00-00"
DEV = {"uuid": UUID, "path": "/dev/vda2", "devno": "252:2", "label": "AyusOS", "size": 40000000000}


class LiveRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.top = Path(self.temp.name)
        self.snapshot = self.top / "timeshift-btrfs/snapshots" / SID
        self.root_marker(self.top / "@")
        self.root_marker(self.snapshot / "@")
        (self.snapshot / "info.json").write_text(json.dumps({
            "type": "btrfs", "sys-uuid": UUID, "comments": "Antes de APT", "tags": "O"
        }))
    def tearDown(self):
        self.temp.cleanup()
    def root_marker(self, root):
        (root / "etc").mkdir(parents=True, exist_ok=True)
        (root / "etc/ayusos-release").write_text('NAME="AyusOS Linux"\nAYUSOS_VERSION="2.0"\n')
    def scan(self):
        with patch.object(live, "_read_only_top", return_value=contextlib.nullcontext(self.top)):
            return live._scan_device(DEV)
    def test_scans_real_metadata_only(self):
        rows, skipped, recognized = self.scan()
        self.assertTrue(recognized)
        self.assertEqual(skipped, 0)
        self.assertEqual(rows[0]["device_uuid"], UUID)
        self.assertEqual(rows[0]["id"], SID)
        self.assertEqual(rows[0]["comment"], "Antes de APT")
    def test_rejects_snapshot_for_other_filesystem(self):
        (self.snapshot / "info.json").write_text(json.dumps({"type":"btrfs", "sys-uuid":OTHER}))
        rows, skipped, recognized = self.scan()
        self.assertTrue(recognized)
        self.assertEqual(rows, [])
        self.assertEqual(skipped, 1)
    def test_rejects_home_snapshot(self):
        (self.snapshot / "@home").mkdir()
        self.assertEqual(self.scan(), ([], 1, True))
    def test_rejects_symlinked_snapshot_metadata(self):
        marker = self.top / "@"/"etc/ayusos-release"
        (self.snapshot / "info.json").unlink()
        (self.snapshot / "info.json").symlink_to(marker)
        self.assertEqual(self.scan(), ([], 1, True))
    def test_unrelated_btrfs_root_not_listed(self):
        (self.top / "@"/"etc/ayusos-release").unlink()
        self.assertEqual(self.scan(), ([], 0, False))
    def test_duplicate_uuid_and_mounted_devices_rejected(self):
        def row(uuid, path, devno, mounts):
            return {"uuid":uuid,"path":path,"maj:min":devno,"fstype":"btrfs",
                    "type":"part","ro":False,"mountpoints":mounts,"size":1000}
        raw = {"blockdevices":[row(UUID,"/dev/vda2","252:2",[None]),
                               row(UUID,"/dev/vdb2","252:18",[None]),
                               row(OTHER,"/dev/vdc2","252:34",["/mnt"])]}
        with patch.object(live,"_run",return_value=json.dumps(raw)):
            devices, errors = live._devices()
        self.assertEqual(devices, [])
        self.assertTrue(any("UUID repetido" in e for e in errors))
        self.assertTrue(any("montado" in e for e in errors))
    def test_mount_is_read_only_and_never_recursive_delete(self):
        with patch.object(live.tempfile,"mkdtemp",return_value="/run/fixture"), \
             patch.object(live,"_run",side_effect=["","Total devices 1",""]) as run, \
             patch.object(live.os,"rmdir") as remove:
            with live._read_only_top(DEV):
                pass
        self.assertIn("ro,nologreplay,subvolid=5,nodev,nosuid,noexec", run.call_args_list[0].args)
        self.assertEqual(run.call_args_list[-1].args,("umount","--","/run/fixture"))
        remove.assert_called_once_with("/run/fixture")
    def test_empty_and_failure_distinguished(self):
        with patch.object(live, "is_live_session", return_value=True), \
             patch.object(live, "_exclusive", side_effect=contextlib.nullcontext), \
             patch.object(live, "_devices", return_value=([], [])):
            result = live.list_live_snapshots()
            self.assertTrue(result["success"])
            self.assertIn("No se detectó", result["message"])
        with patch.object(live, "is_live_session", return_value=True), \
             patch.object(live, "_exclusive", side_effect=contextlib.nullcontext), \
             patch.object(live, "_devices", return_value=([DEV], [])), \
             patch.object(live, "_scan_device", side_effect=RuntimeError("montaje fallido")):
            result = live.list_live_snapshots()
            self.assertFalse(result["success"])
            self.assertIn("montaje fallido", result["message"])
    def test_restore_targets_same_uuid_and_exact_snapshot(self):
        rows = self.scan()[0]
        with patch.object(live,"is_live_session",return_value=True), \
             patch.object(live,"_exclusive",side_effect=contextlib.nullcontext), \
             patch.object(live,"_devices",return_value=([DEV],[])), \
             patch.object(live,"_scan_device",return_value=(rows,0,True)), \
             patch.object(live,"_run",return_value="Restore completed") as run:
            self.assertEqual(live.restore_live_snapshot(SID,UUID),(True,"Restore completed"))
        self.assertEqual(run.call_args.args,
                         ("timeshift","--restore","--snapshot",SID,"--btrfs",
                          "--snapshot-device",UUID,"--target-device",UUID,"--skip-grub","--scripted","--yes"))
    def test_restore_never_runs_on_wrong_target_or_snapshot(self):
        rows = self.scan()[0]
        with patch.object(live,"is_live_session",return_value=True), \
             patch.object(live,"_exclusive",side_effect=contextlib.nullcontext), \
             patch.object(live,"_devices",return_value=([DEV],[])), \
             patch.object(live,"_scan_device",return_value=(rows,0,True)), \
             patch.object(live,"_run") as run:
            for sid, uuid in ((SID,OTHER),("2026-12-25_12-01-00",UUID),("../bad",UUID),(SID,"--yes")):
                self.assertFalse(live.restore_live_snapshot(sid,uuid)[0])
            run.assert_not_called()
    def test_restore_refuses_changed_identity(self):
        rows = self.scan()[0]
        different = DEV | {"devno":"252:18"}
        with patch.object(live,"is_live_session",return_value=True), \
             patch.object(live,"_exclusive",side_effect=contextlib.nullcontext), \
             patch.object(live,"_devices",side_effect=[([DEV],[]),([different],[])]), \
             patch.object(live,"_scan_device",return_value=(rows,0,True)), \
             patch.object(live,"_run") as run:
            self.assertFalse(live.restore_live_snapshot(SID,UUID)[0])
            run.assert_not_called()
    def test_helper_live_rejects_unsafe_old_operations(self):
        with patch.object(live,"is_live_session",return_value=True), \
             patch.object(ayusos_recovery,"repair_system") as repair, \
             patch.object(ayusos_recovery,"regenerate_grub") as grub, \
             patch.object(ayusos_snapshots,"restore_timeshift_snapshot") as restore, \
             patch.object(ayusos_snapshots,"create_timeshift_snapshot") as create, \
             patch.object(ayusos_snapshots,"delete_timeshift_snapshot") as delete:
            for action in ("repair","grub","restore","snapshot-create","snapshot-delete"):
                self.assertFalse(ayusos_recovery.execute(action,SID)["success"])
            for p in (repair,grub,restore,create,delete):
                p.assert_not_called()
    def test_helper_live_lists_and_restores_explicit_target(self):
        payload={"success":True,"snapshots":self.scan()[0],"live_recovery":True,"message":"ok"}
        with patch.object(live,"is_live_session",return_value=True), \
             patch.object(live,"list_live_snapshots",return_value=payload), \
             patch.object(ayusos_snapshots,"get_snapshot_status",return_value={"btrfs_root":False}) as status, \
             patch.object(live,"restore_live_snapshot",return_value=(True,"ok")) as restore:
            self.assertEqual(ayusos_recovery.execute("snapshots"),payload)
            self.assertTrue(ayusos_recovery.execute("snapshot-status")["status"]["live_recovery"])
            status.assert_called_once_with(timeshift_rows=payload["snapshots"])
            self.assertTrue(ayusos_recovery.execute("restore-live",SID,device_uuid=UUID)["success"])
            restore.assert_called_once_with(SID,UUID)
    def test_restore_live_never_operates_from_installed_system(self):
        with patch.object(live,"is_live_session",return_value=False), \
             patch.object(live,"restore_live_snapshot") as restore:
            self.assertFalse(ayusos_recovery.execute("restore-live",SID,device_uuid=UUID)["success"])
            restore.assert_not_called()


if __name__ == "__main__":
    unittest.main()
