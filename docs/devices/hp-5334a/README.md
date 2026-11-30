# HP 5334A Universal Counter

100 MHz universal counter. GPIB address **3** on the bench.

- **Type:** `hp.5334a` `1.0.2` ([1.0.2.yaml](../../../devices/types/hp.5334a/1.0.2.yaml))
- **Identity (`ID`):** `HP5334A`

## Sources

- *HP 5334A/B Universal Counter Operating and Programming Manual*, HP part `05334-90029` / `05334-90047`
  ([manuals/HP_5334A_5334B_Operating_and_Programming_Manual.pdf](manuals/HP_5334A_5334B_Operating_and_Programming_Manual.pdf)),
  downloaded from Internet Archive (`https://archive.org/download/manualsbase-id-458425/458425.pdf`), Table 3-12.

## Remote-control basics

- **Front-panel address:** Unlike the HP 5334B (which has rear-panel DIP switches), the HP 5334A displays its HP-IB address briefly at power-on and configures it from the front panel.
- **`FindLstn` quirk:** The HP 5334A does **not** show up in `gpibctl listeners` (`FindLstn`), but responds normally when addressed directly (`gpibctl poll 3`, `gpibctl query 3 "ID"`, `gpibctl read 3`).
- **Termination:** LF (`\n`) and EOI.
- **Error query:** `TE` (Transmit Error) returns `0.0` when there is no error.
- **Settings:** Write-only pre-SCPI mnemonics (Table 3-12); `restore: true` remembers and reapplies settings made through the server.
- **Readings:** Talking the counter directly (`read: true`) returns a prefixed numeric string such as `V            +0E+00` (function prefix + value). When no input signal triggers a gate, a plain GPIB read blocks until timeout (`EABO`). `1.0.2` adds `ready_bit: 1` (status byte bit 0 = Data Ready, Table 3-11) so the server serial-polls first and skips the read whenever no measurement is ready.

## Bench status

- `1.0.2`: adds `ready_bit: 1` and `poll: 2s` on `reading` so polling stays non-blocking when no signal is present.
- `1.0.1`: removed `poll: 2s` and lowered timeout to `3s` to avoid stalling on untriggered reads.
- `1.0.0`: `ID` (`HP5334A`), `TE` (`0.0`), `poll 3` (`1`), and `read 3` (`V            +0E+00`) verified on address `3`.
