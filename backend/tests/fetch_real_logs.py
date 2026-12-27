"""Downloads public logs of real flights into tests/real_logs and checks that they are the expected files.

Sources: ArduPilot, pymavlink, MethodicConfigurator and go-dataflash repositories (GPL or LGPL), PX4/pyulog (BSD), and
PX4 Flight Review (https://logs.px4.io, CC-BY 4.0): a quadcopter with a kill switch, a fixed-wing crash after a hand launch, a VTOL.
test_real_logs.py also checks any other .bin file you put in that folder.
"""
import hashlib
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

FOLDER = Path(__file__).parent / "real_logs"
LOGS = [
    ("mechanical_fail.log",
     "https://raw.githubusercontent.com/ArduPilot/ardupilot/Copter-4.3/Tools/LogAnalyzer/examples/mechanical_fail.log",
     "056e4ad1a5e9703ea9687976a45524fc017413c1d00e615959479e21ec436e72"),
    ("nan.log",
     "https://raw.githubusercontent.com/ArduPilot/ardupilot/Copter-4.3/Tools/LogAnalyzer/examples/nan.log",
     "d3d8ee40e038a3e8b3ac9b4b017da8a388bf87398adb7956f93c7c293d6cd21a"),
    ("robert_lefebvre_octo_PM.log",
     "https://raw.githubusercontent.com/ArduPilot/ardupilot/Copter-4.3/Tools/LogAnalyzer/examples/robert_lefebvre_octo_PM.log",
     "02c6cce6189a3d1d9691cc8f1a22c689ee6031f7f14de177ef8185bf43d342dd"),
    ("tradheli_brownout.log",
     "https://raw.githubusercontent.com/ArduPilot/ardupilot/Copter-4.3/Tools/LogAnalyzer/examples/tradheli_brownout.log",
     "d566519ab7b0b2e3cffff99c7b67fcc4739dda9bb486637c8313a92f88d358ae"),
    ("pymavlink_test.BIN",
     "https://raw.githubusercontent.com/ArduPilot/pymavlink/master/tests/test.BIN",
     "a51f040b2ad7f55185c1da5705f226f51469b86562c4ff76d05c99e0e52c2bf4"),
    ("tarot_x4_2024-08-05.bin",
     "https://raw.githubusercontent.com/ArduPilot/MethodicConfigurator/HEAD/ardupilot_methodic_configurator/vehicle_templates/ArduCopter/Tarot_X4/2024-08-05%2018-48-54.bin",
     "a4dc00507cc8448c0ce320279e70040de3af3439dd4c3dd5363a7fa388609108"),
    ("quadplane_matekf405te_plane462.bin",
     "https://raw.githubusercontent.com/pryamcem/go-dataflash/HEAD/testdata/testlog.bin",
     "9eb715d612bf4ddd06e956e2a26bf75932946903c13528774410a28bd5563096"),
    ("pyulog_sample.ulg",
     "https://raw.githubusercontent.com/PX4/pyulog/main/test/sample.ulg",
     "81952e6059bc095717e7911c010e07f85749d6b04d332a5ffc51575a3fd0a558"),
    ("pyulog_appended.ulg",
     "https://raw.githubusercontent.com/PX4/pyulog/main/test/sample_appended.ulg",
     "029136ccf20f5af2154508b1be5ce8c3abdc0706b8015791f87743e18075c3f9"),
    ("pyulog_small.ulg",
     "https://raw.githubusercontent.com/PX4/pyulog/main/test/sample_log_small.ulg",
     "68d1020f688109f027dba08d2950247cc0ae34aaefdcf37e4a7d60838f3e1aa3"),
    ("pyulog_events.ulg",
     "https://raw.githubusercontent.com/PX4/pyulog/main/test/sample_px4_events.ulg",
     "4b43a23a7b7f649004facba5c7835d800bbc8cc13e71cbc96678d971451e3d7e"),
    ("copter_v34.tlog",
     "https://raw.githubusercontent.com/ArduPilot/pymavlink/master/generator/swift/Tests/MAVLinkTests/Testdata/flight.tlog",
     "16c79fedb900a61e9f67bca6133dd49a40a66f6b431e75138c8d9023c9a31523"),
    ("px4_quad_v19.ulg",
     "https://cdn.logs.px4.io/4aa67ae4-ac39-475e-80a6-3f9a30887f2a.ulg",
     "03517b7968531c883067742312e1ea174ef5d3b5578c463ebd83a230e62c076f"),
    ("px4_wing_crash_v114.ulg",
     "https://cdn.logs.px4.io/70ed1cfb-45c0-4265-a4dd-2359e0ecb857.ulg",
     "f50f5a38999b1814134eadae16865936a21e83b87c543a18319ea52a670f3217"),
    ("px4_vtol_v115.ulg",
     "https://cdn.logs.px4.io/d0066b83-c114-480b-b0f7-912f972f5924.ulg",
     "69e0c5f2db5a5087ad9de8ab31fde0a832797ffde450eb67c7c58d9c760b5251"),
]


def fetch(item):
    name, url, sha256 = item
    path = FOLDER / name
    if path.exists():
        return f"{name}: already here"
    data = urllib.request.urlopen(url, timeout=60).read()
    if hashlib.sha256(data).hexdigest() != sha256:
        return f"{name}: the file at the source has changed, not saved"
    path.write_bytes(data)
    return f"{name}: {len(data):,} bytes"


if __name__ == "__main__":
    FOLDER.mkdir(exist_ok=True)
    with ThreadPoolExecutor() as pool:
        print("\n".join(pool.map(fetch, LOGS)))
