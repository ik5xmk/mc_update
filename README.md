# MeshCom OTA Firmware Updater — `mc_update.py`

A Python command-line tool for updating LoRa MeshCom nodes over HTTP with a configurable upload rate.

## Purpose

The standard MeshCom web-based OTA updater may time out or lose its connection when uploading firmware over slow, unstable or cellular (4G/5G) networks. `mc_update.py` provides an alternative: it sends the firmware using the MeshCom OTA protocol while pacing the multipart upload at a configurable average rate.

This can reduce transfer-related failures without requiring physical access to the node or a USB connection. It does not guarantee recovery from every network or firmware error.

## Features

- Configurable upload rate in KiB/s, with live progress, transferred size and average speed.
- Optional automatic activation of OTA (Safeboot) on a running MeshCom node.
- Support for nodes already in OTA mode.
- Optional web authentication for OTA activation.
- Firmware MD5 calculation and OTA preparation.
- Configurable network timeouts and reboot delays.
- Informational firmware version and build comparison before and after the update, when available.
- Reinstallation of the same firmware version is allowed.
- Ctrl+C interruption handling.

The underlying upload procedure has been successfully tested on LilyGO T-Beam and Heltec WiFi LoRa 32 V3 boards.

![description](mc_update.jpg)

## Requirements

- Python 3.7 or later (a currently supported Python release is recommended).
- Network access to the MeshCom node's HTTP service, including after reboot into Safeboot.
- The correct MeshCom firmware `.bin` file for your board.

| Python dependency | Purpose |
| --- | --- |
| `requests` | HTTP communication |
| `requests-toolbelt` | Multipart firmware upload and progress monitoring |

All other imported modules are included in the Python standard library.

## Installation

Download `mc_update.py` from this repository and open a terminal in the directory containing the script.

### Linux / Raspberry Pi / macOS

```bash
python3 -m pip install requests requests-toolbelt
```

On systems with externally managed Python installations, use a virtual environment:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install requests requests-toolbelt
```

### Windows

```bat
python -m pip install requests requests-toolbelt
```

For older Python 3.7 installations, if necessary, install compatible dependency versions:

```bash
python3 -m pip install "requests==2.31.0" "requests-toolbelt==1.0.0"
```

## Download the firmware

Once the tool and its dependencies are installed, the only additional file required for an update is the firmware binary for your board.

1. Visit the [official MeshCom firmware repository](https://github.com/icssw-org/MeshCom-Firmware) or the [MeshCom project website](https://icssw.org/it/meshcom/).
2. Download the latest appropriate firmware `.bin` for your exact board and hardware revision.
3. Save it in the script directory or specify its full path with `--file`.

Use the application firmware intended for OTA updates, not a bootloader, partition table, Safeboot binary or merged flash image. The script does not automatically download firmware or identify the correct board image. Verify the file before uploading it.

## Usage

### Automatically activate OTA and update

```bash
python3 mc_update.py --host 192.168.1.143 --file heltec_wifi_lora_32_V3.bin --ota --rate 64
```

On Windows, use `python` instead of `python3` if appropriate.

### Update a node already in Safeboot

Omit `--ota` to proceed directly with OTA preparation and upload:

```bash
python3 mc_update.py --host 192.168.1.123 --file ttgo_tbeam.bin --rate 32
```

### Slow or cellular connection

```bash
python3 mc_update.py --host 192.168.1.123 --file ttgo_tbeam.bin --ota --rate 32 --ota-wait 30 --ota-timeout 60 --read-timeout 60 --upload-response-timeout 60 --reboot-check 60
```

### Hostname and custom HTTP port

```bash
python3 mc_update.py --host meshcom.local:8080 --file ttgo_tbeam.bin --ota --rate 64
```

The address and port must remain reachable in both normal firmware and Safeboot modes. The tool uses HTTP; use a trusted network or VPN for remote administration. Firmware Web Guard restrictions still apply.

### Command-line help

```bash
python3 mc_update.py --help
```

## Command-line arguments

All time values are in seconds and accept fractional values. The ranges below reflect the actual argument validation for ordinary finite numeric values.

| Argument | Description | Accepted values | Default |
| --- | --- | --- | --- |
| `-h`, `--help` | Show command-line help and exit | Flag | — |
| `--host` | Node address | IP or hostname, optionally `:port`; no scheme or path | Required |
| `--file` | Firmware file | Existing `.bin` file | Required |
| `--ota` | Activate Safeboot before uploading | Flag | Disabled |
| `--rate` | Average upload rate limit | >= 0 KiB/s; 0 = unlimited | 0 |
| `--pause` | Delay after OTA preparation | >= 0 s | 15 s |
| `--connect-timeout` | HTTP connection timeout | > 0 s | 15 s |
| `--read-timeout` | General HTTP read timeout | > 0 s | 15 s |
| `--upload-response-timeout` | HTTP read timeout for the upload request | > 0 s | 15 s |
| `--ota-command-timeout` | Read timeout for the OTA activation command | > 0 s | 15 s |
| `--ota-wait` | Delay after OTA activation | >= 10 s with `--ota`; otherwise unused | 15 s |
| `--ota-timeout` | Safeboot detection window | > 0 s | 15 s |
| `--reboot-wait` | Initial delay after upload | >= 0 s | 15 s |
| `--reboot-check` | Post-reboot detection window | >= 0 s | 15 s |
| `--web-password` | Web password for protected nodes during OTA activation | Password string | None |

OTA activation options and web authentication are used only with `--ota`. A zero `--reboot-check` skips the polling loop and returns the post-reboot timeout exit code. Individual HTTP probes use short internal timeouts; polling windows are not strict wall-clock deadlines. HTTP read timeouts are not total upload duration limits.

If a web password is required, supply `--web-password` with the password value. Be aware that command-line passwords may be visible in shell history and process listings.

## Choosing an upload rate

Start with `--rate 64`, then reduce it if the transfer fails. The rate is measured in KiB/s (1 KiB = 1024 bytes), not kbit/s.

| `--rate` | Suggested use | Approximate upload time for 2 MiB |
| --- | --- | --- |
| 0 | Unlimited; stable connections | Network dependent |
| 128 | Faster, stable connections | 16 s |
| 64 | Recommended starting point | 32 s |
| 32 | Slow or unstable connections | 64 s |
| 16 | Very slow connections | 128 s |
| 8 | Extremely slow connections; experimental | 256 s |

Times exclude preparation, network overhead and reboot delays. The limiter paces the average rate at which the HTTP client reads the multipart stream; it does not set individual TCP packet sizes or guarantee a particular on-wire speed. Actual throughput may be lower. There is no explicit upper rate limit in the script, but very low rates may trigger device-side timeouts.

## Update workflow

1. Validate the firmware file and calculate its MD5 digest.
2. Read the installed firmware version and build, if available.
3. If `--ota` is supplied, activate Safeboot, wait and verify the OTA page.
4. Prepare the OTA session with the firmware MD5.
5. Wait for the configured upload delay and send the firmware in one rate-controlled multipart HTTP request.
6. Wait for the device to reboot and check its HTTP service.
7. Read and compare the firmware version and build again, when available.

The version comparison is informational only. An unchanged version or build does not prevent reinstallation. A completed progress bar indicates that the client has consumed the upload stream, not that the device has necessarily installed it. If the final HTTP response is lost after the stream is consumed, the script proceeds to the reboot check. Confirm the installed firmware manually if metadata is unavailable or the result is uncertain.

## Troubleshooting

| Symptom | Recommended action |
| --- | --- |
| Upload stalls or disconnects | Check the node's state before retrying; reduce `--rate` to 32 or 16. |
| Safeboot is not detected | Check connectivity and increase `--ota-wait` and `--ota-timeout`. |
| HTTP 403 Forbidden | Check web authentication, firmware Web Guard restrictions and network access. Use an authorized LAN/VPN connection. |
| No response after upload | Increase `--reboot-wait` or `--reboot-check`; check the node manually. |
| Firmware version unavailable | The web information page may be inaccessible or incompatible. Check the installed version manually. |
| Missing Python module | Install both dependencies using the same Python interpreter that runs the script. |

Press Ctrl+C to stop the client. This does not necessarily cancel an update on the device. Check the OTA state before restarting. The tool does not automatically retry an interrupted upload.

## Exit codes

| Code | Meaning |
| --- | --- |
| 0 | Post-reboot HTTP check completed; firmware metadata may be unavailable |
| 1 | OTA preparation or upload rejected |
| 2 | Network error or invalid command-line arguments |
| 3 | Post-reboot check timed out |
| 4 | OTA activation or Safeboot detection failed |
| 130 | Interrupted by Ctrl+C |

## Project links

- [MeshCom firmware source code](https://github.com/icssw-org/MeshCom-Firmware)
- [MeshCom project website](https://icssw.org/it/meshcom/)

## Open Source and Disclaimer

This experimental tool is provided as open-source software, free to use in the amateur radio community, without any warranty or technical support.

Changes to the original MeshCom firmware may affect compatibility and cause the tool to stop working.

Use this software entirely at your own risk. For your first update, it is strongly recommended to test the tool on a physically accessible board that can be managed and recovered easily in case of problems. This will help you become familiar with the update procedure before using it on remote devices.
