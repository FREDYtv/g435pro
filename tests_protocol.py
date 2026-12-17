from g435.protocol import *
def test_crc(): assert crc16_xmodem(b"123456789") == 0x31C3
def test_frame():
    f = adf_frame(0x85, b"\x01"); assert len(f) == 64 and f[0] == 0x85 and f[1] == 1
    z = bytearray(f); z[2] = z[3] = 0
    assert crc16_xmodem(z) == f[2] | f[3] << 8
def test_batt():
    assert parse_battery_raw(bytes.fromhex("0700068100") + (4140).to_bytes(2, "little")) == 4140
    assert not is_battery_mv(210)
def test_remote(): assert parse_remote_value(bytes.fromhex("0200e301"), 0xE3) == 1
def test_pct(): assert mv_to_percent(4300) == 100 and mv_to_percent(3300) == 0 and mv_to_percent(3800) == 55
def test_batt_pi():
    assert parse_battery_pi([bytes.fromhex("068100b80e")]) == 3768
    assert parse_battery_pi([bytes.fromhex("0601000000")]) is None
