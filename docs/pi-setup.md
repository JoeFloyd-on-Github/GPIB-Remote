# Raspberry Pi setup (as built, 2026-11-26)

Host: `192.168.1.157`, user `pi` (SSH key login).

| Item | Value |
|---|---|
| Board | Raspberry Pi 2 Model B Rev 1.1 (armv7l, 4 cores, 1 GB) |
| OS | Raspbian 8 "Jessie", kernel `4.1.18-v7+ #846` (Feb 2016), kept by choice |
| Python | 3.4.2 (system) |
| GPIB adapter | NI GPIB-USB-HS, USB `3923:709b`, driver `ni_usb_gpib`, board type `ni_usb_b` |
| GPIB library | linux-gpib 4.3.6 (kernel + user), installed to `/usr/local` |
| Instruments | Agilent E3631A at primary address 5 (`HEWLETT-PACKARD,E3631A,0,1.6-5.0-1.0`) |

## Steps that were needed

1. **Expand the root filesystem.** It was 3.7 GB and 99% full on a 14.5 GB card.
   `sudo raspi-config --expand-rootfs`, reboot.
2. **apt sources.** `mirrordirector.raspbian.org` no longer serves Jessie. `/etc/apt/sources.list`
   now points at `http://legacy.raspbian.org/raspbian/` (original saved as `sources.list.orig`).
   `archive.raspberrypi.org/debian jessie` still works.
3. **Build tools:** `apt-get install bc flex bison autoconf automake libtool pkg-config python3-dev`.
4. **Kernel headers for 4.1.18-v7+ #846.** No package exists, and the firmware repo's history was
   rewritten so the bootloader changelog hash (`abf7e13...`) no longer resolves. Used instead:
   - Kernel source: `raspberrypi/linux` commit `bf0bc44d74d6afd714642f6052c011ceb43375df`
     (last rpi-4.1.y commit before the #846 build time), unpacked to `/usr/src/linux-src/linux`.
   - `.config` from `/proc/config.gz` (`sudo modprobe configs`).
   - `Module.symvers` from firmware commit `35282eba1adeed529bed32ba7f32f6b9361679af`
     (`extra/Module7.symvers`, build #845; symbol CRCs match well enough that modules load).
   - `echo + > .scmversion` so the release string is `4.1.18-v7+`, then `make modules_prepare`.
   - `/lib/modules/4.1.18-v7+/build` and `source` symlink to that tree.
5. **linux-gpib 4.3.6 kernel part** (`~/src/linux-gpib-4.3.6/linux-gpib-kernel-4.3.6`):
   the LPVO driver uses `usb_find_common_endpoints` (kernel 4.12+), so its line was removed from
   `drivers/gpib/Makefile`. Then `make && sudo make install && sudo depmod -a`.
6. **linux-gpib user part:** `./configure --sysconfdir=/etc --disable-documentation
   --disable-perl-binding --disable-tcl-binding --disable-guile-binding --disable-php-binding
   PYTHON=python3`, `make`, `sudo make install`, `sudo ldconfig`. Installs `libgpib.so`,
   `ibtest`, `ibterm`, `/usr/local/sbin/gpib_config`, udev rules and the Python 3.4 `gpib`/`Gpib` modules.
7. **`/etc/gpib.conf`:** interface minor 0, `board_type = "ni_usb_b"`, name `gpib0`, pad 0;
   device `e3631a` at pad 5. The stock example is kept as `/etc/gpib.conf.example`.
8. **Permissions:** group `gpib` created, `pi` added. The installed udev rules load the module,
   run `gpib_config` when the adapter appears and make `/dev/gpib0` `root:gpib 0660`.

Verified after a reboot: `/dev/gpib0` appears, and `pi` (no sudo) can query `*IDN?`.

## Server runtime (phase 0, 2026-11-27)

9. **Python 3.11.18** built from source by `deploy/build-python.sh` into `/opt/gpibremote/python`
   (tarball downloaded on the PC and copied over). Extra build deps: `libffi-dev libbz2-dev
   liblzma-dev libreadline-dev libncursesw5-dev libsqlite3-dev libgdbm-dev uuid-dev`.
   gcc 4.9.2 handles `-std=c11` fine. Took ~1 h 20 min. Not built, as intended: `_ssl`,
   `_hashlib` (hashlib uses its built-in implementations) and `_tkinter`.
10. **Packages offline:** `python deploy/fetch_packages.py` on the PC fills `deploy/packages/`
    (pure wheels or sdists, sha256-checked); `install.sh` installs them with
    `pip --no-index --find-links`. PyYAML 6.0.3 builds in pure-Python mode.
11. **Service:** `sudo deploy/install.sh` from a checkout (`~/GPIB-Remote`):
    - system user `gpibremote` (group `gpib`), app copied to `/opt/gpibremote/app`,
      venv in `/opt/gpibremote/venv`, data dir `/var/lib/gpibremote` (phase 1);
    - `gpibremote.service` enabled; it waits up to 30 s for `/dev/gpib0`, then listens on TCP 9000.
    - Since phase 3 it also serves the web client on HTTP port 8080 (`web:` in
      `/etc/gpibremote/server.yaml`; the defaults apply when that section is missing):
      open `http://192.168.1.157:8080/`. Plain HTTP and WebSocket, no TLS: LAN or VPN only.
    - Logs, including the audit log: `journalctl -u gpibremote`.

Verified: `*IDN?` from the PC through the service, and again after a reboot with no manual steps.
To update the server: `git -C ~/GPIB-Remote pull && sudo ~/GPIB-Remote/deploy/install.sh`,
or with the installer CI builds (no checkout or `deploy/packages` needed on the Pi):
copy `gpibremote-<version>.run` over and `sudo sh gpibremote-<version>.run`. Both enable start at
boot and restart the service unless given `--no-enable` / `--no-start`. Steps 1-10 (linux-gpib,
Python) are still done by hand once; the installer checks for them.

**Helper sandbox** (optional, for device types with helper code: device-type-format.md,
section 20): as the pi user, `~/GPIB-Remote/deploy/build-helper-runtime.sh` clones MicroPython
v1.29.0 (or give it a release tarball copied from the PC), builds the `gpibhelper` variant with
the venv's Python for the build scripts, checks that seccomp strict mode switches on and that a
file open is killed, and installs `/opt/gpibremote/helper/gpibhelper` (sudo for that step only).
Then `sudo systemctl restart gpibremote`; the log says `device helpers: sandboxed`. `install.sh`
reports whether it is there, and the uninstaller keeps it. The Pi's kernel (4.1) has seccomp
strict mode but not seccomp filters or user namespaces, which is why the sandbox is strict mode.
To run the sandbox tests on the Pi:
`GPIBREMOTE_HELPER_RUNTIME=/opt/gpibremote/helper/gpibhelper python -m unittest test_helpers`
from `tests/` (PYTHONPATH as in docs/simulation-and-testing.md).

The service has no GitHub access (no keys, no remote). Device data in `/var/lib/gpibremote/data`
is saved to the repo's `device-data` branch from a PC with `scripts/save_device_data.py`.

## WiFi (TP-Link Archer T2U Nano, 2026-11-27)

The adapter is USB `2357:011e` (Realtek RTL8811AU, 802.11ac). Kernel 4.1 has no driver for it,
so an out-of-tree driver is built, like linux-gpib.

1. **Source:** [morrownr/8821au-20210708](https://github.com/morrownr/8821au-20210708) (branch `main`,
   tarball sha256 `10bd2f76881c6ca96f56ac1e32d1f26a4443e8c279f68ddbb8552c88e5c61165`), downloaded on
   the PC and copied to `~/wifi/` on the Pi (no TLS on the Pi). It officially supports kernels from 5.4.
2. **Patch for kernel 4.1:** `strscpy()` arrived in kernel 4.3. In `os_dep/linux/os_intfs.c`, after
   the existing `#define strlcpy strscpy` block:
   ```c
   /* GPIB-Remote: strscpy() arrived in kernel 4.3; older kernels have strlcpy(). */
   #if (LINUX_VERSION_CODE < KERNEL_VERSION(4, 3, 0))
   #define strscpy(dst, src, n) strlcpy(dst, src, n)
   #endif
   ```
   Nothing else needed changing; gcc 4.9 only warns about newer `-Wno-...` options.
3. **Build and install** (a few minutes after the first full build, which takes ~20 min):
   ```
   cd ~/wifi/8821au-20210708-main && make -j3
   sudo install -m 644 8821au.ko /lib/modules/$(uname -r)/kernel/drivers/net/wireless/
   sudo depmod -a && sudo modprobe 8821au
   ```
   `depmod` registers the USB alias, so the module loads at boot whenever the adapter is plugged in.
4. **Network:** `/etc/network/interfaces` already had `allow-hotplug wlan0` with
   `wpa-conf /etc/wpa_supplicant/wpa_supplicant.conf`. That file holds `country=US`, the
   `ctrl_interface`/`update_config` lines and one `network={ssid=... psk=<hash>}` block, written with
   `wpa_passphrase "SSID" | grep -v '^\s*#' | sudo tee -a ...` (the grep drops the plain-text
   copy of the password). `wpa_passphrase` writes its error messages to stdout too, so a bad
   attempt leaves a line that makes `wpa_supplicant` reject the whole file: check the file after
   adding a network. Apply with `sudo ifdown wlan0; sudo ifup wlan0`; dhcpcd assigns the address.
5. **Result:** `wlan0` at 192.168.1.28 (DHCP; reserve it on the router to keep it), alongside
   `eth0` at 192.168.1.157, which keeps the lower route metric. The server answers on both:
   `gpibctl --host 192.168.1.28 ls`, `http://192.168.1.28:8080/`.

A kernel upgrade breaks this driver as well as linux-gpib (see Caveats).

## Quick test

```
python3 -c "import Gpib; d=Gpib.Gpib(0,5); d.write('*IDN?'); print(d.read(100))"
```

`scripts/test_e3631a.py` does a fuller check (reads settings, and with `--write` sets and
restores a voltage while the output stays off).

## Caveats

- If the kernel is ever upgraded (`apt-get upgrade` of `raspberrypi-kernel`/`raspberrypi-bootloader`),
  the GPIB modules and the WiFi driver (8821au.ko, see WiFi above) must be rebuilt against the new
  kernel. Consider `sudo apt-mark hold raspberrypi-kernel raspberrypi-bootloader`.
- Jessie's Python is 3.4; a newer Python is built without `ssl` (the system uses plain TCP, no TLS),
  so Python packages are copied from the PC rather than fetched with pip. See `docs/PLAN.md`.
