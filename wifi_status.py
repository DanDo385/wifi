"""Collect a read-only IPv4 Wi-Fi snapshot. No router login or Python packages required."""
import argparse
import ipaddress
import json
import os
import platform
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path


def run(args, timeout=8):
    try:
        return subprocess.run(args, capture_output=True, text=True, errors='replace',
                              timeout=timeout, env={**os.environ, 'LC_ALL': 'C'}).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ''


def powershell(script, timeout=8):
    return run(['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', script], timeout)


def radio_info(system):
    """Return associated adapter, its advertised gateway, and available radio measurements."""
    if system == 'Darwin':
        # CoreWLAN works without the retired airport CLI or a privileged wdutil call.
        script = '''ObjC.import('CoreWLAN'); var w=$.CWWiFiClient.sharedWiFiClient.interface;
        JSON.stringify({dev:ObjC.unwrap(w.interfaceName), rssi_dbm:Number(w.rssiValue),
        noise_dbm:Number(w.noiseMeasurement), tx_rate_mbps:Number(w.transmitRate),
        channel:Number(w.wlanChannel.channelNumber)})'''
        raw = run(['osascript', '-l', 'JavaScript', '-e', script])
        data = json.loads(raw) if raw.strip() else {}
        dev = data.pop('dev', None)
        if not dev:
            m = re.search(r'Hardware Port: (?:Wi-Fi|AirPort)\s+Device: (\S+)',
                          run(['networksetup', '-listallhardwareports']))
            dev = m[1] if m else None
        gateway = run(['ipconfig', 'getoption', dev, 'router']).strip() if dev else None
        return dev, gateway, {k: v for k, v in data.items() if v is not None and
                              (-127 < v < 0 if k.endswith('_dbm') else v > 0)}
    if system == 'Linux':
        for path in sorted(Path('/sys/class/net').glob('*/wireless')):
            dev = path.parent.name
            route = run(['ip', '-4', 'route', 'show', 'default', 'dev', dev])
            link = run(['iw', 'dev', dev, 'link'])
            gateway = re.search(r'^default via ([\d.]+)', route, re.M)
            if not gateway and 'Connected to ' not in link:
                continue
            radio = {}
            for key, pattern in [('rssi_dbm', r'signal:\s*(-?[\d.]+) dBm'),
                                 ('tx_rate_mbps', r'tx bitrate:\s*([\d.]+) MBit/s'),
                                 ('frequency_mhz', r'freq:\s*(\d+)')]:
                m = re.search(pattern, link)
                if m:
                    radio[key] = float(m[1])
            return dev, gateway[1] if gateway else None, radio
    if system == 'Windows':
        text = powershell("$a=Get-NetAdapter -Physical | Where-Object { $_.NdisPhysicalMedium -in @(1,9) -and $_.Status -eq 'Up' } | Select-Object -First 1; if($a){ $g=(Get-NetIPConfiguration -InterfaceIndex $a.ifIndex).IPv4DefaultGateway; @{dev=$a.Name;gateway=$g.NextHop} | ConvertTo-Json -Compress }")
        if text.strip():
            a = json.loads(text)
            radio = {}
            # netsh headings can be localized or hidden by location permissions.
            blocks = re.split(r'(?m)^\s*Name\s*:\s*', run(['netsh', 'wlan', 'show', 'interfaces']))
            for block in blocks[1:]:
                if block.splitlines()[0].strip() == a['dev']:
                    for key, label in [('signal_pct', 'Signal'), ('channel', 'Channel'),
                                       ('tx_rate_mbps', r'Transmit rate \(Mbps\)')]:
                        m = re.search(r'(?m)^\s*' + label + r'\s*:\s*(\d+(?:\.\d+)?)', block)
                        if m:
                            radio[key] = float(m[1])
            return a['dev'], a['gateway'], radio
    return None, None, {}


def parse_unix_ping(text):
    counts = re.search(r'(\d+) packets transmitted,\s*(\d+) (?:packets )?received', text)
    if not counts or not int(counts[1]):
        return None
    sent, received = map(int, counts.groups())
    result = {'sent': sent, 'received': received, 'loss_pct': round(100 * (sent-received) / sent, 1)}
    times = re.search(r'(?:rtt|round-trip).*?= ([\d.]+)/([\d.]+)/([\d.]+)', text)
    if times:
        result.update(zip(('min_ms', 'avg_ms', 'max_ms'), map(float, times.groups())))
    return result


def ping(system, address, count):
    if system == 'Windows':
        # Only validated IPv4 literals and bounded integers enter PowerShell.
        text = powershell(f"$p=New-Object Net.NetworkInformation.Ping; $r=@(for($i=0;$i -lt {count};$i++){{ $v=$p.Send('{address}',1000); if($v.Status -eq 'Success'){{$v.RoundtripTime}}; if($i+1 -lt {count}){{Start-Sleep -Milliseconds 500}} }}); if($Error.Count -eq 0){{ConvertTo-Json -InputObject $r -Compress}}", count*2+8)
        if not text.strip():
            return None
        times = json.loads(text)
        result = {'sent': count, 'received': len(times), 'loss_pct': round(100*(count-len(times))/count, 1)}
        if times:
            result.update(min_ms=min(times), avg_ms=round(sum(times)/len(times), 2), max_ms=max(times))
        return result
    wait = '1000' if system == 'Darwin' else '1'
    return parse_unix_ping(run(['ping', '-n', '-c', str(count), '-W', wait, address], count+5))


def ipv4(value):
    try:
        return str(ipaddress.IPv4Address(value))
    except ipaddress.AddressValueError:
        raise argparse.ArgumentTypeError('expected an IPv4 address, e.g. 192.168.1.1') from None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--router', type=ipv4, default=os.getenv('WIFI_ROUTER'), help='router/modem IPv4 (default: WIFI_ROUTER or Wi-Fi gateway)')
    parser.add_argument('--upstream', type=ipv4, help='optional comparison host beyond the router')
    parser.add_argument('--count', type=int, default=5, metavar='1..30', help='pings per target (default: 5)')
    args = parser.parse_args()
    if not 1 <= args.count <= 30:
        parser.error('--count must be between 1 and 30')
    system = platform.system()
    dev, gateway, radio = radio_info(system)
    try:
        target = ipv4(args.router or gateway)
    except argparse.ArgumentTypeError:
        parser.error('no IPv4 Wi-Fi gateway detected; specify --router ADDRESS')
    if args.upstream == target:
        parser.error('--upstream must differ from the router target')
    report = {'schema': 1, 'measured_at': datetime.now(timezone.utc).isoformat(timespec='seconds'),
              'interface': dev, 'router': target, 'radio': radio,
              'router_ping': ping(system, target, args.count)}
    if args.upstream:
        report.update(upstream=args.upstream, upstream_ping=ping(system, args.upstream, args.count))
    print(json.dumps(report, indent=2))
    if report['router_ping'] is None:
        print('Router ping unavailable: check ping permissions and the selected target.', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
