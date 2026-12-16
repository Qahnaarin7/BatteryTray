import runpy
import unittest
from unittest.mock import patch
from device_icons import classify, DEVICE_TYPES

tray = runpy.run_path("battery_tray.pyw")


class Icons(unittest.TestCase):
    def test_types(self):
        for name,kind in (("Redmi Buds 6 Play","earbuds"),("AirPods Pro","earbuds"),
                          ("EMBERton III","speaker"),("USB Microphone","microphone"),
                          ("Galaxy Watch","watch"),("Smart Band 9","band"),
                          ("BT Keyboard","keyboard"),("TWS Charging Case","case"),
                          ("Surface Pen","pen"),("DualSense","controller"),("???","bluetooth")):
            self.assertEqual(classify(name, (), None,None,None,None),kind)
        for major,minor,kind in ((15,7,"pen"),(15,9,"touchpad"),(37,1,"earbuds"),(6,0,"remote")):
            self.assertEqual(classify("X",(),major,minor,None,None),kind)

    def test_glyphs(self):
        for ink in ("#161616","#f6f6f6"):
            images = set()
            for kind in DEVICE_TYPES:
                for size in (16,24,48):
                    icon = tray["make_device_glyph"](kind,ink,size,size)
                    self.assertTrue(icon.getbbox(),kind)
                    self.assertLessEqual(max(icon.size),size)
                icon = tray["make_icon"](70,kind,ink=ink).resize((16,16))
                self.assertTrue(icon.crop((0,0,16,11)).getbbox())
                images.add(icon.tobytes())
            self.assertEqual(len(images),len(DEVICE_TYPES))
            self.assertEqual(tray["make_icon"](90,"future").tobytes(),tray["make_icon"](90,"other").tobytes())

    def test_persistence(self):
        data = {}
        def save(path,name,value):
            data[name] = value
        with patch.dict(tray["App"].__init__.__globals__,
                        read_setting=lambda path,name:data.get(name,""),write_setting=save):
            original = tray["Device"]("X","bluetooth","Bluetooth",True,82,identity="test")
            app = tray["App"]()
            app.detected = (original,)
            app.set_device_kind("test","earbuds")
            app = tray["App"]()
            app.detected = (original,)
            self.assertEqual(app.display_devices()[0].kind,"earbuds")
            app.set_device_kind("test",None)
            self.assertEqual(app.devices,(original,))


if __name__ == "__main__":
    unittest.main()
