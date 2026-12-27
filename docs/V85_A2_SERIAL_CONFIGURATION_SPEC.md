# V8.5 stage A2: serial configuration

## Options

| Field of `pb_rt_serial` | Program | Accepted | Otherwise |
|---|---|---|---|
| `port`, `port_length` | `--port` | A path that begins with `/dev/`, up to 4,095 bytes, no NUL | `EINVAL` |
| `baud` | `--baud` | 460800 (default), 921600 | `ENOTSUP` |
| `board_profile` | `--board` | 1 to 5; 0 accepts any | `EINVAL`; another board at the handshake is `EPROTO` |
| `device_seed` | `--device-seed` | Any; 0 continues the device's own series | — |

`pb_rt_create` checks these values and copies the path. It does not touch the device.

## Line settings

| Setting | Value | Can be changed? |
|---|---|---|
| Data bits, parity, stop bits | 8, none, 1 | No |
| Hardware and software flow control | Off | No |
| Mode | Raw: no echo, no translation, all 256 byte values pass | No |
| Handshake rate | 115200 | No |
| DTR and RTS | Both low after opening, so an ESP32 is not held in reset | No |

The protocol and the firmware fix these values, so an option could only break the link. After every
change the settings are read back. A driver that ignored a part of them is refused with `ENOTSUP`.

## Not supported

| Configuration | Result | Alternative |
|---|---|---|
| Profile `compat`: ASCII packets at 115200 | `ENOTSUP` | The Python transport |
| Other baud rates | `ENOTSUP` | — |
| 7 bits, parity, 2 stop bits, flow control | No option | — |
| A regular file, pipe or socket | `ENOTTY` | — |
| A path outside `/dev/` | `EINVAL` | — |

## The port

- It is opened with `O_NOCTTY`, `O_NONBLOCK` and `O_CLOEXEC`.
- An advisory lock (`flock`) is taken, the one pyserial takes with `exclusive=True`. A port in use by
  such a program is `EBUSY`. A program that takes no lock is not detected.
- **The previous settings are not restored on close.** The next program must set its own.
- Opening a USB serial port can restart a board. This depends on the board and was not tested.

## What the samples are called

| Device number | `source_kind` |
|---|---|
| Pseudo-terminal | `software_fixture`: software is always at the other end |
| `ttyUSB`, `ttyACM` | `physical_usb` |
| Other terminals, such as `ttyS` | `custom` |

The sample source stays `SYNTHETIC` in every case, because the firmware generates its movements.
