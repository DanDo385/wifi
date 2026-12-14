# Wi-Fi check

Two Python 3.8+ scripts. No pip install, admin privileges, router password, or particular router brand required. Run them on the computer experiencing the problem. They measure the client's radio link and reachability to an IPv4 target; they do not inspect modem line statistics, router logs, or change settings.

## Measure

```sh
python3 wifi_status.py
python3 wifi_status.py --router 192.168.1.1 --count 10 > snapshot.json
```

By default the target is the gateway advertised on a Wi-Fi interface. Override it with `--router` or the `WIFI_ROUTER` environment variable (the flag wins). For a separate modem use its reachable management IPv4 address. Add `--upstream 1.1.1.1` only if you want a second ping to an external host; the two ping windows run sequentially. Choose a host you expect to answer ICMP.

- **macOS:** uses CoreWLAN for signal, noise, channel and transmit rate when available. The DHCP gateway may be unavailable on manually configured connections; pass `--router`.
- **Linux:** uses `ip` (iproute2) for gateway discovery, `iw` for radio measurements and `ping` (iputils) for latency.
- **Windows:** use `py -3` in place of `python3`. Uses Windows PowerShell network cmdlets, .NET Ping and `netsh wlan`. Radio fields may be unavailable on localized systems or without location permission. In older Windows PowerShell use `py -3 wifi_status.py | Out-File -Encoding utf8 snapshot.json` to save UTF-8.

A missing radio field means unavailable. A `null` ping means the tool could not measure it; zero replies means no ICMP echo replies, not proof that the router is offline. An explicit target uses the OS route, which may go over Ethernet or a VPN. The transmit rate is a negotiated link rate, not a speed test. The snapshot includes local addresses and the interface name: review it before sharing.

## Get performance suggestions

With **Ollama** running locally, download a model once (`ollama pull llama3.2`), then run:

```sh
python3 wifi_analyze.py snapshot.json
# Or collect and analyze in one pipeline:
python3 wifi_status.py --count 10 | python3 wifi_analyze.py
```

The default model endpoint is `http://127.0.0.1:11434/v1`. To use another OpenAI-compatible service, set `--base-url` and `--model` (or `WIFI_AI_BASE_URL` and `WIFI_AI_MODEL`). If authentication is required, inject the provider's token through `WIFI_AI_KEY`; do not put it in command history. Use HTTPS for non-loopback services. Hosted analysis sends metrics to that provider and may incur charges.

**No model server?** Run `python3 wifi_analyze.py snapshot.json --prompt` and paste the output into the AI assistant you already use. This option makes no network request. Both modes use the same allowlist of numeric radio and ping metrics: no IPs, interface names, timestamps, SSIDs or credentials in the prompt. Suggestions are advisory; neither script applies them.

For an intermittent issue, capture one snapshot where it happens and another near the access point, using the same targets and count. Compare loss and average latency before changing a setting. A single spike does not establish a cause.

## Tests

```sh
python3 -m unittest -v test_wifi
```
