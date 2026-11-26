"""MeshCom OTA updater with optional Safeboot activation and rate limiting."""
import argparse
import hashlib
import signal
import hmac
import re
import html
import sys
import time
from pathlib import Path

import requests
from requests_toolbelt.multipart.encoder import MultipartEncoder, MultipartEncoderMonitor


def stop_on_ctrl_c(signum, frame):
    """Stop on Ctrl+C."""
    raise KeyboardInterrupt


def log(message):
    print('\n[{}] {}'.format(time.strftime('%H:%M:%S'), message), flush=True)


def digest(path):
    """Calculate the firmware MD5 digest."""
    md5 = hashlib.md5()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            md5.update(block)
    return md5.hexdigest()


def progress(done, total, started):
    """Display upload progress and average speed."""
    ratio = min(done / total, 1.0) if total else 0.0
    width = 35
    filled = int(width * ratio)
    bar = '#' * filled + '-' * (width - filled)
    elapsed = max(time.monotonic() - started, 0.001)
    speed = done / elapsed / 1024.0
    sys.stdout.write('\r[{}] {:5.1f}%  {:.2f}/{:.2f} MiB  {:.1f} KiB/s'.format(
        bar, ratio * 100, done / 1048576.0, total / 1048576.0, speed))
    sys.stdout.flush()


def read_firmware_version(base, session, connect_timeout):
    """Read firmware version and build from the node information page."""
    try:
        response = session.get(
            base + '/?page=info',
            timeout=(min(connect_timeout, 3), 3),
            allow_redirects=False,
            headers={'Connection': 'close'})
        if response.status_code != 200:
            return None, None

        match = re.search(
            r'<td\s*>\s*Firmware\s*</td>\s*<td\s*>\s*Meshcom\s*'
            r'(v?\d+\.\d+[A-Za-z0-9._-]*)',
            response.text, re.IGNORECASE)
        if not match:
            return None, None
        version = html.unescape(match.group(1))
        build_match = re.search(
            r'\(build:\s*([^<)]{1,100})\)',
            response.text[match.end():match.end() + 300], re.IGNORECASE)
        build = html.unescape(build_match.group(1).strip()) if build_match else None
        return version, build
    except requests.exceptions.RequestException:
        return None, None


def log_firmware_version(label, version, build):
    """Display optional firmware metadata."""
    if version is None:
        log('{}: unavailable (continuing).'.format(label))
    else:
        detail = ' (build: {})'.format(build) if build else ''
        log('{}: {}{}.'.format(label, version, detail))


def enter_ota(base, session, args):
    """Activate OTA and wait for Safeboot."""
    timeout = (args.connect_timeout, args.read_timeout)
    session.headers.update({'X-MC': '1'})
    if args.web_password is not None:
        log('Web authentication...')
        nonce_response = session.get(base + '/?loginnonce', timeout=timeout)
        nonce_response.raise_for_status()
        nonce = nonce_response.text.strip()
        if len(nonce) != 32 or any(c not in '0123456789abcdefABCDEF' for c in nonce):
            raise ValueError('Invalid login nonce; check firmware and web password')
        mac = hmac.new(args.web_password.encode('utf-8'), nonce.encode('ascii'), hashlib.sha256).hexdigest()
        auth_response = session.get(base + '/?login=' + nonce + '.' + mac, timeout=timeout)
        if auth_response.status_code != 200 or 'mcs' not in session.cookies:
            raise ValueError('Web authentication failed (HTTP {})'.format(auth_response.status_code))
        log('Web authentication OK.')

    log('Setting OTA...')
    try:
        response = session.get(base + '/callfunction/?otaupdate',
                               timeout=(min(args.connect_timeout, 3), args.ota_command_timeout),
                               allow_redirects=False)
    except requests.exceptions.RequestException:
        pass
    else:
        if response.status_code != 200:
            raise ValueError('OTA command rejected: HTTP {} {}'.format(
                response.status_code, response.text[:250]))
        try:
            result = response.json()
        except ValueError:
            raise ValueError('Invalid OTA command response: {}'.format(response.text[:250]))
        if result.get('otaupdate') != 'ok':
            raise ValueError('OTA command not confirmed: {}'.format(response.text[:250]))

    if args.ota_wait:
        log('Waiting for OTA reboot ({:g} s)...'.format(args.ota_wait))
        time.sleep(args.ota_wait)

    log('Checking OTA service...')
    deadline = time.monotonic() + args.ota_timeout
    attempt = 0
    last_reason = 'no response'
    while time.monotonic() < deadline:
        attempt += 1
        try:
            probe = session.get(base + '/update',
                                timeout=(min(args.connect_timeout, 2), 2),
                                allow_redirects=False,
                                headers={'Connection': 'close'})
            if probe.status_code == 200 and '<title>MeshCom OTA</title>' in probe.text:
                log('OTA OK - Safeboot ready.')
                return
            last_reason = 'HTTP {} on /update; OTA page not detected'.format(probe.status_code)
        except requests.exceptions.RequestException as exc:
            last_reason = '{}: {}'.format(type(exc).__name__, exc)
        log('OTA check {}: {}'.format(attempt, last_reason))
        remaining = deadline - time.monotonic()
        if remaining > 0:
            time.sleep(min(2, remaining))
    raise ValueError('OTA service not confirmed within {:g} s (last check: {}). Upload not started.'.format(
        args.ota_timeout, last_reason))


def main():
    parser = argparse.ArgumentParser(description='MeshCom OTA firmware updater (Python 3.7+)')
    parser.add_argument('--host', required=True, help='Device IP or hostname[:port]')
    parser.add_argument('--file', required=True, type=Path, help='Firmware .bin path')
    parser.add_argument('--rate', type=float, default=0, help='Upload limit in KiB/s (0 = unlimited)')
    parser.add_argument('--pause', type=float, default=15, help='Delay after OTA start (seconds; default 15)')
    parser.add_argument('--connect-timeout', type=float, default=15, help='Connection timeout (seconds; default 15)')
    parser.add_argument('--read-timeout', type=float, default=15, help='HTTP read timeout (seconds; default 15)')
    parser.add_argument('--reboot-wait', type=float, default=15, help='Delay after upload (seconds; default 15)')
    parser.add_argument('--reboot-check', type=float, default=15, help='Post-reboot check timeout (seconds; default 15)')
    parser.add_argument('--upload-response-timeout', type=float, default=15,
                        help='Upload response timeout (seconds; default 15)')
    parser.add_argument('--ota', action='store_true', help='Activate OTA before upload')
    parser.add_argument('--ota-command-timeout', type=float, default=15,
                        help='OTA command response timeout (seconds; default 15)')
    parser.add_argument('--ota-wait', type=float, default=15, help='Delay after OTA command (seconds; min/default 15)')
    parser.add_argument('--ota-timeout', type=float, default=15, help='Safeboot detection timeout (seconds; default 15)')
    parser.add_argument('--web-password', default=None, help='Web password for protected nodes')
    args = parser.parse_args()
    path = args.file
    if not path.is_file() or path.suffix.lower() != '.bin':
        parser.error('Specify an existing .bin firmware file')
    if any(x < 0 for x in (args.pause, args.reboot_wait, args.reboot_check, args.rate, args.ota_wait)) or args.connect_timeout <= 0 or args.read_timeout <= 0 or args.ota_timeout <= 0 or args.ota_command_timeout <= 0 or args.upload_response_timeout <= 0:
        parser.error('Timeouts must be positive; delays and rate must be nonnegative')
    if args.ota and args.ota_wait < 10:
        parser.error('--ota-wait must be at least 10 seconds when --ota is enabled')
    if '://' in args.host or '/' in args.host or '?' in args.host or '#' in args.host:
        parser.error('--host must be an IP or hostname[:port], without scheme or path')
    base = 'http://' + args.host
    size = path.stat().st_size
    log('Firmware: {} ({:.2f} MiB)'.format(path, size / 1048576.0))
    log('Calculating MD5...')
    md5 = digest(path)
    log('MD5: {}'.format(md5))
    timeout = (args.connect_timeout, args.read_timeout)
    session = requests.Session()
    session.trust_env = False
    log('Reading installed firmware version...')
    before_version, before_build = read_firmware_version(base, session, args.connect_timeout)
    log_firmware_version('Firmware before update', before_version, before_build)
    try:
        if args.ota:
            try:
                enter_ota(base, session, args)
            except (ValueError, requests.exceptions.RequestException) as exc:
                log('OTA activation failed: {}'.format(exc))
                return 4
            session.cookies.clear()
            session.headers.pop('X-MC', None)
        log('Preparing firmware update...')
        r = session.get(base + '/ota/start', params={'mode': 'fr', 'hash': md5}, timeout=timeout)
        if r.status_code != 200:
            log('Update preparation failed (HTTP {}): {}'.format(r.status_code, r.text[:500]))
            return 1
        log('Firmware update prepared.')
        if args.pause:
            log('Upload delay: {:g} s'.format(args.pause))
            time.sleep(args.pause)
        if args.rate:
            log('Uploading firmware (limit {:.1f} KiB/s)...'.format(args.rate))
        else:
            log('Uploading firmware (unlimited rate)...')
        with path.open('rb') as stream:
            encoder = MultipartEncoder(fields={'file': (path.name, stream, 'application/octet-stream')})
            started = time.monotonic()
            last_display = [0.0]
            rate_bytes = args.rate * 1024.0

            def callback(monitor):
                if rate_bytes > 0:
                    target_elapsed = monitor.bytes_read / rate_bytes
                    wait = target_elapsed - (time.monotonic() - started)
                    if wait > 0:
                        time.sleep(wait)
                now = time.monotonic()
                if now - last_display[0] >= 0.15 or monitor.bytes_read >= monitor.len:
                    progress(monitor.bytes_read, monitor.len, started)
                    last_display[0] = now

            monitor = MultipartEncoderMonitor(encoder, callback)
            try:
                r = session.post(base + '/ota/upload', data=monitor,
                                 headers={'Content-Type': monitor.content_type},
                                 timeout=(args.connect_timeout, args.upload_response_timeout))
            except (requests.exceptions.ReadTimeout, requests.exceptions.ConnectionError) as exc:
                if monitor.bytes_read < monitor.len:
                    raise
                r = None
                log('Upload stream complete; HTTP response unavailable (device may be rebooting).')
            progress(monitor.bytes_read, monitor.len, started)
            print()
        if r is not None:
            if r.status_code != 200:
                log('Upload rejected (HTTP {}): {}'.format(r.status_code, r.text[:500]))
                return 1
            log('Upload accepted (HTTP 200).')
    except requests.exceptions.Timeout:
        log('Network timeout. OTA state uncertain; do not retry automatically.')
        return 2
    except requests.exceptions.RequestException as exc:
        log('Network error: {}. Check device before retrying.'.format(exc))
        return 2
    finally:
        session.close()

    if args.reboot_wait:
        log('Waiting for reboot ({:g} s)...'.format(args.reboot_wait))
        time.sleep(args.reboot_wait)
    log('Checking device after reboot...')
    deadline = time.monotonic() + args.reboot_check
    while time.monotonic() < deadline:
        try:
            r = requests.get(base + '/update', timeout=(min(args.connect_timeout, 3), 3),
                             allow_redirects=False, proxies={'http': None, 'https': None})
            if r.status_code == 200 and '<title>MeshCom OTA</title>' in r.text:
                log('Device still in Safeboot; waiting for normal firmware...')
                time.sleep(min(3, max(0, deadline - time.monotonic())))
                continue
            log('Device HTTP service reachable (HTTP {}).'.format(r.status_code))
            with requests.Session() as version_session:
                version_session.trust_env = False
                after_version, after_build = read_firmware_version(
                    base, version_session, args.connect_timeout)
            log_firmware_version('Firmware after update', after_version, after_build)
            if before_version and after_version:
                if (before_version, before_build) == (after_version, after_build):
                    log('Firmware metadata unchanged; reinstalling the same version is allowed.')
                else:
                    log('Firmware metadata changed after update.')
            elif after_version:
                log('Post-update version read OK; previous version unavailable.')
            else:
                log('Firmware version could not be verified from the web interface.')
            return 0
        except requests.exceptions.RequestException:
            sys.stdout.write('.')
            sys.stdout.flush()
            time.sleep(min(3, max(0, deadline - time.monotonic())))
    log('Device not reachable before timeout. Check manually.')
    return 3


if __name__ == '__main__':
    signal.signal(signal.SIGINT, stop_on_ctrl_c)
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print('\n')
        log('Interrupted (Ctrl+C). Device OTA state must be checked.')
        sys.exit(130)

