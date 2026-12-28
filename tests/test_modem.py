import modem


def test_z_networks_groups_frames_into_pans():
    rows = [dict(channel=25, dwell_ms=400, ed_dbm=-90, n=4, dropped=0, ts=0, frames=[
        dict(t=1, rssi=-60, lqi=10, len=60, psdu="6188042b1a3c2d4e5f4802cf5b"),
        dict(t=2, rssi=-66, lqi=9, len=60, psdu="6188052b1a4e5f3c2d4802e3f7"),
        dict(t=3, rssi=-65, lqi=10, len=5, psdu="020004"),                       # ACK: counted on the channel
        dict(t=4, rssi=-64, lqi=10, len=69, psdu="41d8c53412ffff08070605040302027f3b01f04d4c4d4cb155"),
    ])]
    z = modem.z_networks(rows)
    pans = {n["pan"]: n for n in z["networks"]}
    assert pans["0x1a2b"]["stack"] == "Zigbee" and pans["0x1a2b"]["frames"] == 2 and pans["0x1a2b"]["devices"] == 2
    assert pans["0x1234"]["stack"] == "Thread"
    assert z["channels"][0]["acks"] == 1 and z["channels"][0]["frames"] == 4
