import modem


def test_z_networks_groups_frames_into_pans():
    rows = [dict(channel=25, dwell_ms=400, ed_dbm=-90, n=4, dropped=0, ts=0, frames=[
        dict(t=1, rssi=-60, lqi=10, len=60, psdu="61880441a5ef1257e34802cf5b"),
        dict(t=2, rssi=-66, lqi=9, len=60, psdu="61880541a557e3ef124802e3f7"),
        dict(t=3, rssi=-65, lqi=10, len=5, psdu="020004"),                       # ACK: counted on the channel
        dict(t=4, rssi=-64, lqi=10, len=69, psdu="41d8c5fc56ffffa47dae89d1a40c7a7f3b01f04d4c4d4cb155"),
    ])]
    z = modem.z_networks(rows)
    pans = {n["pan"]: n for n in z["networks"]}
    assert pans["0xa541"]["stack"] == "Zigbee" and pans["0xa541"]["frames"] == 2 and pans["0xa541"]["devices"] == 2
    assert pans["0x56fc"]["stack"] == "Thread"
    assert z["channels"][0]["acks"] == 1 and z["channels"][0]["frames"] == 4
