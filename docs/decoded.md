# Decoded data

What signals said, whatever decoder read them: aircraft, radio stations, lightning, sensors and meters. There is one way in and one
way out, so a new decoder needs no table, endpoint or page of its own.

## Storing it

```python
import decoded
decoded.store(db, device, band, "station", [dict(
    ts=time.time(), freq_mhz=98.5,
    id="98.5",                          # what makes it one thing: a station's frequency, an aircraft's address, a storm
    title="WXAMP",                      # its name
    line="Sample Rate, Nyquist Nights", # one short summary of now
    fields={"Artist": "Sample Rate", "Song": "Nyquist Nights", "Genre": "Rock"},   # to read, in this order
    data={"pi": 21505},                 # raw numbers, for maps and tools
    lat=None, lon=None, rssi=-12.0, snr=None)], source="RDS")
```

- **Kinds** are listed in `decoded.KINDS`: `aircraft`, `flight message`, `flight weather`, `station`, `lightning`, `alert`, `lora`, `ship`, `balloon`, `ham`, `pager`, `other`, and
  `sensor` for what rtl_433 decodes. Decoders that return a `model` and readings, as rtl_433 does, need no `kind`: `decoded.MODELS`
  says which models are ships, balloons and so on, and the rest are sensors.
- **Leave out what isn't known.** The newest value of each field is shown, looking back over the last 12 rows of a thing.
- **`confidence`** is `likely` or `possible` for what is recognised by its shape, such as lightning, rather than decoded and checked.
- **Add a row when something changed**, or every few minutes, not one per message: rows stay as long as the sweeps do (14 days).
  Lightning is the exception, each strike is a row, and is marked on the waterfall.
- **A listener** ([plugins.md](plugins.md)) returns the same dicts with `kind` added, and the scanner stores them.

Rows are in the `decodes` table, with the kind in `model`, the id in `dev_id` and the rest as JSON in `data`.

## Where it shows

- The **Decoded** page: every band, by kind, with search. A card opens to all its fields and what it said before.
- The band's **Decoded** tab: the same cards for that band and the time on the charts.
- **On the charts and in the list of signals**, a station's signal has its call sign, and the aircraft channel says how many there are.
- `GET /api/decoded` and `/api/decoded/history` ([api.md](api.md)), and the MCP tool `list_decoded`. `line_ts` and `at` say how old the
  summary and each field are; a song read more than 10 minutes ago is shown as "earlier". With `trail=1`, things with a
  position get `trail`, a list of `[ts, lat, lon]` for the last 30 minutes.

## A view of its own

A kind can have something above its cards, such as a map. Put it in a script loaded after `ui/decoded.js`:

```js
DEC_VIEW.aircraft = (el, items) => { /* draw into el; called after every refresh */ };
DEC_VIEW.aircraft.trail = true;        // ask for trails
```
