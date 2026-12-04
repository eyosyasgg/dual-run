import unittest
from unittest.mock import patch

from dual_run.usb import usb_handoff


class UsbHandoffTest(unittest.TestCase):
    def setUp(self):
        self.disk = {"path": "/dev/sdz", "maj:min": "65:0", "size": 12345,
                     "diskseq": 9, "mountpoints": [], "children": [
                         {"path": "/dev/sdz1", "type": "part", "mountpoints": ["/run/media/user/FLASH"]}]}

    def test_rejects_replacement_before_unmount(self):
        with patch("dual_run.usb.usb_disks", return_value=[self.disk]), patch("pathlib.Path.read_text", return_value="10"), patch("dual_run.usb.run") as unmount:
            with self.assertRaisesRegex(ValueError, "replaced"), usb_handoff(self.disk):
                self.fail("Replacement accepted")
            unmount.assert_not_called()

    def test_refuses_system_mount(self):
        self.disk["children"][0]["mountpoints"] = ["/"]
        with patch("dual_run.usb.usb_disks", return_value=[self.disk]), patch("pathlib.Path.read_text", return_value="9"), patch("dual_run.usb.run") as unmount:
            with self.assertRaisesRegex(ValueError, "in use"), usb_handoff(self.disk):
                self.fail("System mount accepted")
            unmount.assert_not_called()
