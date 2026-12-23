# The US police, fire and EMS channel list

`channels-us.db.gz` (on the `data` branch) is a small SQLite file the Police & Fire page downloads. It is the same nationwide
file for everyone: a scanner never sends its location anywhere.

- **Source:** the FCC's weekly "Land Mobile - Private" licence file and the Census Bureau's ZIP code centres, both US
  government works in the public domain. Rebuilt monthly by `.github/workflows/channels.yml` with `scripts/build-channels.py`.
- **In it:** agency names, call signs, frequencies (25–1000 MHz), analog or digital, licensed site positions, town and ZIP centres.
- **Left out:** the names, phone numbers, e-mail and street addresses of contacts, and licences held by individuals.
- **Lapsed licences** are kept for five years and marked: agencies often go on using a channel after the paperwork ran out.
- **Police, fire or EMS** is worked out from the licence's own wording. A town often licenses everything in one name, so some
  channels only say "local government".
- **Limits:** a licence says what an agency may use, not what it does use. Tones, talkgroups and federal users aren't in it.
