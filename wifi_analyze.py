"""Analyze a wifi_status.py snapshot with a local or hosted chat-completions model."""
import argparse
import http.client
import ipaddress
import json
import math
import os
import sys
from pathlib import Path
from urllib.parse import urlsplit


INSTRUCTIONS = ('Review this single Wi-Fi snapshot. Give a short verdict, then up to three prioritized, '
                'reversible performance suggestions. For each cite a measured value and a follow-up test. '
                'If performance looks good, say so instead of prescribing changes. Distinguish local radio '
                'conditions from the routed ping path; never assume the ping used Wi-Fi. ICMP can be '
                'deprioritized. A missing measurement is unknown, not zero. A link rate is not application '
                'throughput. Do not infer congestion, ISP faults, or a better channel from one snapshot. '
                'Do not execute commands or change settings.')
FIELDS = {'radio': ('rssi_dbm', 'noise_dbm', 'signal_pct', 'channel', 'frequency_mhz', 'tx_rate_mbps'),
          'router_ping': ('sent', 'received', 'loss_pct', 'min_ms', 'avg_ms', 'max_ms')}
FIELDS['upstream_ping'] = FIELDS['router_ping']


def metrics(report):
    if not isinstance(report, dict) or report.get('schema') != 1:
        raise ValueError('expected a schema 1 wifi_status.py snapshot')
    result = {}
    for group, keys in FIELDS.items():
        source = report.get(group)
        if source is None:
            continue
        if not isinstance(source, dict):
            raise ValueError(f'invalid {group} measurements')
        subset = {}
        for key in keys:
            if key in source:
                value = source[key]
                if type(value) not in (int, float) or not -1e12 < value < 1e12 or not math.isfinite(value):
                    raise ValueError(f'invalid numeric measurement: {group}.{key}')
                subset[key] = value
        if subset:
            result[group] = subset
    if not result:
        raise ValueError('snapshot has no measurements to analyze')
    return result


def analyze(base, model, key, evidence):
    url = urlsplit(base)
    try:
        local = ipaddress.ip_address(url.hostname or '').is_loopback
    except ValueError:
        local = url.hostname == 'localhost'
    if (not url.hostname or url.username is not None or url.password is not None or url.query or url.fragment
            or not (url.scheme == 'https' or (url.scheme == 'http' and local))):
        raise ValueError('use an HTTPS API base URL, or HTTP on loopback for a local model')
    client = http.client.HTTPSConnection if url.scheme == 'https' else http.client.HTTPConnection
    c = client(url.hostname, url.port, timeout=90)
    headers = {'Content-Type': 'application/json'}
    if key:
        headers['Authorization'] = 'Bearer ' + key
    body = {'model': model, 'messages': [{'role': 'system', 'content': INSTRUCTIONS},
                                         {'role': 'user', 'content': json.dumps(evidence)}]}
    try:
        c.request('POST', url.path.rstrip('/') + '/chat/completions', json.dumps(body), headers)
        response = c.getresponse()
        if response.status != 200:
            raise ValueError(f'model endpoint returned HTTP {response.status}; check the base URL, credentials and model name')
        try:
            content = json.load(response)['choices'][0]['message']['content']
        except (KeyError, IndexError, TypeError, ValueError):
            raise ValueError('model endpoint returned an invalid chat completion') from None
        if not isinstance(content, str) or not content.strip():
            raise ValueError('model endpoint returned no advice')
        return content.strip()
    finally:
        c.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('report', nargs='?', default='-', help='JSON snapshot file (default: stdin)')
    parser.add_argument('--prompt', action='store_true', help='print the redacted prompt instead of calling a model')
    parser.add_argument('--base-url', default=os.getenv('WIFI_AI_BASE_URL', 'http://127.0.0.1:11434/v1'), help='OpenAI-compatible API base (default: local Ollama)')
    parser.add_argument('--model', default=os.getenv('WIFI_AI_MODEL', 'llama3.2'), help='model name (default: llama3.2)')
    args = parser.parse_args()
    try:
        text = sys.stdin.read() if args.report == '-' else Path(args.report).read_text(encoding='utf-8-sig')
        evidence = metrics(json.loads(text))
        if args.prompt:
            print(INSTRUCTIONS, json.dumps(evidence, indent=2), sep='\n\n')
        else:
            print(analyze(args.base_url, args.model, os.getenv('WIFI_AI_KEY'), evidence))
    except ConnectionRefusedError:
        parser.exit(1, 'Model service refused the connection. Start your local model server, set --base-url, or use --prompt.\n')
    except (ValueError, OSError, http.client.HTTPException) as exc:
        parser.exit(1, f'Analysis failed: {exc}\n')


if __name__ == '__main__':
    main()
