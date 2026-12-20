# Goodix 27c6:55a2 fingerprint reader on Linux

Makes the Goodix `27c6:55a2` USB fingerprint reader work with fprintd (login,
sudo, lock screen) through a small libfprint TOD driver and a Python bridge.

Tested on a Lenovo ThinkBook 14s Yoga ITL (20WE), Fedora 44, firmware
`GF3206_RTSEC_APP_10063` / IAP `MILAN_RTSEC_IAP_10027`. Other laptops with the
same reader should behave the same, but are untested.

> **Read the warnings below before installing.** This is a community driver
> built by reverse engineering. It is not affiliated with Goodix or Lenovo.

## How it works

```
fprintd ─ libfprint-tod ─ goodix55a2 TOD module ──(UNIX socket, root only)──► goodix55a2-bridge ──USB/TLS──► sensor
```

- **`bridge/goodix55a2-bridge.py`** (root service) talks to the sensor: USB
  framing, TLS-PSK session, chip config, image capture (56×176, 12-bit) and
  touch detection. It also does the matching: SIFT features + RANSAC with a
  similarity transform, against templates stored in `/var/lib/goodix55a2`.
  libfprint's own NBIS matcher can't match images this small. The sensor
  sees only a strip of the finger, so every touch that matches with margin
  (15+ inliers) is added to the template, up to 30 learned touches; it
  improves with use. Vary the finger placement while enrolling.
- **`tod/goodix55a2.c`** is a libfprint TOD driver. For every enroll,
  verify or identify it opens a new connection to the bridge and sends one
  request. fprintd stores only a template ID in the print.
- The bridge only uses touches that start **after** the request (the finger has
  to be lifted first), so a touch can never be queued up and replayed later.
  Closing the connection cancels the request.
- While a request waits for a finger the bridge lights the sensor's **status
  LED** (command `0xae`, see the reverse-engineering notes) and blinks it, the
  way the Windows driver does. `GOODIX_LED=on|blink|off` (default `blink`)
  selects the behaviour; it is switched off again when the request ends.

Bridge protocol (one request per connection, line based):

| Request | Replies |
|---|---|
| `ENROLL <stages>` | `FINGER 0/1`, `STAGE <n>`, `RETRY <code>`, then `DONE <template-id>` |
| `VERIFY <id>` | `MATCH`, `NOMATCH` or `RETRY <code>` |
| `IDENTIFY <id> ...` | `MATCH <id>`, `NOMATCH` or `RETRY <code>` |

## Warnings

- **The sensor's pairing key is overwritten.** The reader talks TLS with a
  pre-shared key (PSK) that Windows or the factory provisioned and that
  can't be read back. On first use the bridge writes the community all-zero
  PSK (white-box form) into the sensor. The firmware is **not** flashed or
  erased.
- **Dual boot with Windows:** Windows Hello fingerprint stops working after
  this. If Windows re-pairs the sensor, the bridge rewrites the key the next
  time it runs, so the two systems will keep taking the pairing from each
  other.
- **Security model:** anything that can write to `/run/goodix55a2/bridge.sock`
  can answer fprintd's match requests, so the directory is root-only (0700).
  The matcher is a heuristic. In testing, other fingers scored 0–6 inliers and
  overlapping touches of the enrolled finger 15–90, with the match threshold
  at 12. Because matched touches are learned, a false accept would also be
  added to the template. Treat it as a convenience feature, not a
  high-assurance biometric.
- No warranty: see [LICENSE](LICENSE).

## Install

All packages need **libfprint with TOD support** (`libfprint-tod`), which
replaces the distro's plain libfprint.

### Arch Linux (AUR)

```sh
yay -S libfprint-tod-goodix-55a2      # pulls libfprint-tod from the AUR
sudo systemctl enable --now goodix55a2-bridge.service
sudo systemctl restart fprintd.service
```

### Fedora

```sh
sudo dnf copr enable grahamwhiteuk/libfprint-tod
sudo dnf swap libfprint libfprint-tod
sudo dnf install ./libfprint-tod-goodix-55a2-*.fc44.x86_64.rpm   # from GitHub Releases
```

The RPM also installs a small SELinux module (`selinux/goodix55a2.te`). fprintd
runs confined on Fedora and is otherwise not allowed to connect to the bridge
socket, so enrolling fails with `enroll-unknown-error`.

### Debian / Ubuntu

```sh
sudo apt install ./libfprint-tod-goodix-55a2_*_amd64.deb         # from GitHub Releases
```

On Debian and Ubuntu, `libfprint-2-tod1` and `fprintd` come from the
regular archive.

### From source

Build dependencies: `gcc`, `make`, `pkg-config`, glib/gio headers, and the
libfprint-tod development files (`libfprint-tod-devel` on Fedora,
`libfprint-2-tod-dev` on Debian/Ubuntu, included in `libfprint-tod` on Arch).
With SELinux enabled (Fedora/RHEL) also `checkpolicy`; `install.sh` then builds
and loads the SELinux module.
Runtime dependencies: `python3`, pyusb, numpy, OpenCV (`cv2`).

```sh
git clone https://github.com/mfat/goodix-55a2-linux
cd goodix-55a2-linux
make
sudo ./install.sh
```

Packagers: `make install DESTDIR=... LIBEXECDIR=...` installs the TOD module,
the bridge, the systemd unit and the tmpfiles rule. On SELinux distributions,
`make selinux install-selinux` adds the policy module and
`goodix55a2-selinux install|remove` loads/unloads it (see the RPM spec). See `packaging/` and
`debian/`.

## Usage

Don't touch the sensor during the first enrollment's opening seconds: the
bridge takes its calibration frame then.

```sh
fprintd-enroll          # 10 touches; lift fully, move slightly between touches
fprintd-verify
```

To use the fingerprint for login and sudo on Fedora:
`sudo authselect enable-feature with-fingerprint`.

Tips: cover the whole finger pad during enrollment (center, edges, a little
rotation). If verification misses often, delete the print and enroll again.

The status LED blinks while the sensor waits for a finger. To keep it solidly
on instead, or to turn it off, set `GOODIX_LED` in the service environment, e.g.
`sudo systemctl edit goodix55a2-bridge` with `[Service]` /
`Environment=GOODIX_LED=on`.

## Uninstall

Remove the package, or for a source install run `sudo ./uninstall.sh`. The
script also deletes the stored templates and the fprintd prints made with this
driver. The PSK in the sensor stays as it is.

## Troubleshooting

```sh
journalctl -u goodix55a2-bridge -f      # bridge log: requests, scores, errors
fprintd-list $USER                       # should list "Goodix 55a2 Fingerprint Sensor (bridge)"
```

- `goodix55a2-bridge unavailable`: the service isn't running. Check
  `systemctl status goodix55a2-bridge`.
- `goodix55a2-bridge unavailable: Could not connect: Permission denied` (fprintd
  log) on Fedora: SELinux is blocking fprintd. Check
  `sudo ls -Z /run/goodix55a2` shows `goodix55a2_run_t`; if not, run
  `sudo /usr/libexec/goodix55a2-selinux install /usr/share/selinux/packages/goodix55a2.pp`
  and restart the bridge.
- `unexpected firmware`: your reader runs firmware this project hasn't
  seen. Please open an issue with the firmware string from the log.
- After a libfprint-tod update, rebuild and reinstall the module
  (`make clean && make && sudo ./install.sh`, or reinstall the package).

## Reverse-engineering notes

- **Chip config:** the 55a2 config comes from the Goodix Windows driver
  (`Wbdi.dll` 3.1.581.610, Lenovo package `3asi04af5za4ulb0.exe`; its INF covers
  `27c6:5503`, `55a2` and `55a4`). It holds 8 sections of `<tag, value>` 16-bit LE
  pairs (section table at bytes 1–16). The last 2 bytes are a checksum:
  `0x10000 - (0xA5A5 + sum of 16-bit LE words)`.
- **Per-sensor calibration:** Windows patches 2 config values from the sensor
  OTP (`_MilanFSerGetTcodeAndDiffFromOtp`). The bridge does the same:

  ```
  v = otp[0x16]                         # valid if v != 0 and otp[0x16] + otp[0x17] == 0xFF
  tcode = ((v >> 4) + 1) << 4           # -> tag 0x5c, section 4
  diff  = ((((v & 0xF) + 2) * 100 << 8) // tcode // 3) >> 4   # -> high byte of tag 0x82, section 2
  ```

  `diff` is also the finger-detect (FDT) delta: thresholds are `(raw >> 1) + diff`.
  `tests/test_config.py` checks that this reproduces a config captured from Windows.
- **Image:** 12-bit pixels, 4 pixels per 6 bytes, 176×56 (two edge columns
  likely don't image), followed by 4 trailing bytes.
- **Status LED:** command `0xae`, which the community notes call
  `QUERY_MCU_STATE` and therefore looks like a harmless status poll. It is a
  switch: `0xae 000132` turns the LED on, `0xae 010032` turns it off (the two
  payloads only swap their first two bytes). The reply is a plain `01 00`. The
  Windows driver sends these in alternating pairs and lights the sensor while
  it waits for a finger, which is why the LED never came on under an
  open-source driver: nobody was sending the command.

## Credits

- [goodix-fp-linux-dev/goodix-fp-dump](https://github.com/goodix-fp-linux-dev/goodix-fp-dump):
  protocol, TLS flow and PSK handling.
- [tlambertz/goodix-fingerprint-reversing](https://github.com/tlambertz/goodix-fingerprint-reversing)
  ([blog post](https://blog.th0m.as/misc/fingerprint-reversing/)): 55a2 chip
  config, FDT format and image geometry.
- [GuNanOvO/goodix-55x4-linux](https://github.com/GuNanOvO/goodix-55x4-linux):
  notes on the Lenovo Windows driver package.
- [Hydrogell/goodix-27c6-55a4-fingerprint-linux](https://github.com/Hydrogell/goodix-27c6-55a4-fingerprint-linux):
  55a4 driver; its protocol notes identify `0xae` as the status LED switch.
- [libfprint](https://gitlab.freedesktop.org/libfprint/libfprint) and
  [libfprint-tod](https://gitlab.freedesktop.org/3v1n0/libfprint/-/tree/tod).
