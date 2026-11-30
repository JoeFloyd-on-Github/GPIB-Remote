# Device documentation

The sources behind each device type in `devices/types/`: the manuals used, where they came from,
and what was learned on the bench where a manual was missing or wrong. Each device has its own
folder with a `README.md` (GPIB notes) and, where a manual was used, a `manuals/` folder with the
file as downloaded.

| Device | Type | Bench address | Sources | Page |
|---|---|---|---|---|
| HP 3455A digital voltmeter | `hp.3455a` 1.0.0 | 1 | Operating and Service Manual (two scans); status bytes decoded on the bench | [hp-3455a](hp-3455a/README.md) |
| HP 3456A digital voltmeter | `hp.3456a` 1.0.0 | 17 | Quick reference card; Operating and Service Manual (read online); bench | [hp-3456a](hp-3456a/README.md) |
| HP 3457A multimeter | `hp.3457a` 1.3.1 | 23 | Operating Manual (commands); Service Manual (accuracy specifications, not kept: 37.5 MB); bench (DC volts, ohms) | [hp-3457a](hp-3457a/README.md) |
| HP 3589A spectrum/network analyzer | `hp.3589a` 1.0.2 | 30 | HP-IB Programmer's Reference (scan, read by OCR); read-only Check on the bench | [hp-3589a](hp-3589a/README.md) |
| HP 6632A system DC power supply | `hp.6632a` 1.4.0 | 5 | Operating Manual, Sections III to VI; bench | [hp-6632a](hp-6632a/README.md) |
| HP 8714ES RF network analyzer | `hp.8714es` 1.3.0 | 16 | Programmer's Guide (added later); every command also checked on the analyzer | [hp-8714es](hp-8714es/README.md) |
| Tektronix TDS 684B oscilloscope | `tektronix.tds684b` 1.1.3 | 29 | TDS Family Programmer Manual (`070-9876-00`); bench check passed | [tektronix-tds684b](tektronix-tds684b/README.md) |
| Tektronix TDS 754C oscilloscope | `tektronix.tds754c` 1.0.0 | 28 | TDS Family Programmer Manual (`070-9876-00`); bench check | [tektronix-tds754c](tektronix-tds754c/README.md) |
| HP 5334A universal counter | `hp.5334a` 1.0.2 | 3 | Operating and Programming Manual (`05334-90029`/`05334-90047`); bench check | [hp-5334a](hp-5334a/README.md) |

Types made in earlier sessions name their manuals in the type file (`references:`) but no copy
was kept: Agilent E3631A (User's Guide, chapter 4). The 3457A's Operating Manual was added
later, with type 1.2.0.

## Sources

| File | Device | Downloaded from |
|---|---|---|
| `hp-3455a/manuals/HP_3455A_Operating_and_Service_Manual_archive-org.pdf` | 3455A | https://dn760001.eu.archive.org/0/items/hp_3455a/3455a_text.pdf |
| `hp-3455a/manuals/HP_3455A_Operating_and_Service_Manual_qsl-net.pdf` | 3455A | https://www.qsl.net/n9zia/test/HP3455A_Service_Manual.pdf |
| `hp-3456a/manuals/HP_3456A_Quick_Reference_Hepperle_2016.pdf` | 3456A | http://www.mh-aerotools.de/hp/documents/HP%203456A%20-%20Quick-Reference.pdf |
| (read online, not downloaded) | 3456A | https://www.manualslib.com/manual/1303474/Hp-3456a.html (pages 57 and 307) |
| `hp-3457a/manuals/HP 3457A Operating Manual.pdf` | 3457A | https://github.com/MikeDombo/HP3457A-GPIB (`HP 3457A Operating.pdf`, a scan with a text layer) |
| (not kept, 37.5 MB) | 3457A | https://github.com/MikeDombo/HP3457A-GPIB (`HP 3457A Service.pdf`, Service Manual edition 3, 1988) |
| `hp-3589a/manuals/HP_3589A_HP-IB_Programmers_Reference_03589-90026_opweb.pdf` | 3589A | https://www.opweb.de/pdf/hewlett-packard--3589a--user--ID3890.pdf (from https://www.opweb.de/en/manufacturer/hewlett-packard/3589a; Keysight's copy needs a sign-in) |
| `hp-6632a/manuals/HP_6632A_33A_34A_Operating_Manual.pdf` | 6632A | https://xn--jyvskyl-7wae.hacklab.fi/wp-content/uploads/2025/10/HP_6632A_33A_34A_Operating_manual.pdf |
| (not downloaded; the scan above is clearer) | 6632A | https://www.keysight.com/tr/en/assets/9018-05839/user-manuals/9018-05839.pdf |
| `hp-8714es/manuals/HP 8714ES Programming Guide 9018-40026.pdf` | 8714ES | added to the repo by the owner (Keysight document 9018-40026; part 08714-90015, June 2000) |
| `tektronix-tds684b/manuals/Tektronix_TDS684B_Programmer_Manual_070-9876-00.pdf` | TDS 684B / 754C | https://w140.com/tekwiki/images/f/fe/070-9876-00.pdf |
| `hp-5334a/manuals/HP_5334A_5334B_Operating_and_Programming_Manual.pdf` | 5334A / 5334B | https://archive.org/download/manualsbase-id-458425/458425.pdf |

The manuals are copyright Hewlett-Packard / Keysight Technologies; the quick reference card is
by Martin Hepperle. They are kept here as references for this project's device types.

## Bench instruments

All on GPIB board 0 of the Raspberry Pi server. `bus.listeners` finds 1, 5, 16, 17 and 30.

- 1: HP 3455A (DVM, instance `dmm1`)
- 5: HP 6632A (instance `bench-psu`)
- 16: HP 8714ES (instance `vna`)
- 17: HP 3456A (DVM, instance `dmm17`)
- 29: Tektronix TDS 684B (oscilloscope)
- 28: Tektronix TDS 754C (oscilloscope)
- 3: HP 5334A (universal counter; does not appear in `listeners`, address directly)
- 30: HP 3589A (spectrum/network analyzer, instance `sa3589`)

Safety rules followed when testing: no outputs turned on or energised by tests, and the meters
are never switched to ohms (the ohms functions push a test current into whatever is on the
input; on the 3455A that disturbed the connected circuit).
