# Firmware images: ESP-SDR (GPL-3.0)

The images in these folders are builds of **ESP-SDR**, licensed under the GNU General Public License version 3 (see
`LICENSE` at the top of this repository; the same licence covers this whole project). The source for each image is
public in the fork [github.com/karlg100/esp-sdr](https://github.com/karlg100/esp-sdr), which is itself based on
upstream ESP-SDR.

Each image records the commit it was built from (search the `.bin` for `ESP-SDR-VERSION`). Where that build had
uncommitted changes ("-dirty"), the table gives the commit those changes were published in.

| Folder | Built | Source |
| --- | --- | --- |
| `esp32`, `esp32-230k` | 18 Nov 2026, from `3ab3b65` plus the 230400-baud UART change | [`b680b11`](https://github.com/karlg100/esp-sdr/tree/b680b1101e481fbd61510883c771392ab92cff3a) (branch `air-scanner-230k`) |
| `esp32c3`, `esp32c6`, `esp32s3` | 19 Nov 2026 | [`b680b11`](https://github.com/karlg100/esp-sdr/tree/b680b1101e481fbd61510883c771392ab92cff3a) (branch `air-scanner-230k`) |
| `esp32c5` | 21 Nov 2026 (UTC), from `1cad993` plus the ZSURVEY changes | [`6110417`](https://github.com/karlg100/esp-sdr/tree/6110417) (branch `air-scanner-modem`) |

To rebuild any of them from source, see [docs/building-firmware.md](../docs/building-firmware.md)
(`scripts/build-firmware.sh`).

ESP-SDR is built with Espressif's ESP-IDF (Apache-2.0); its components are included in the binaries under their own
licences, as listed in the ESP-IDF source tree.
