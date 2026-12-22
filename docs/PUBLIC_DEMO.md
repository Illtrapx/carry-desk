# Public demo

This is the keyless public demo. It uses the labelled synthetic fixture and the same ranking math as live mode. It does not need `CMC_PRO_API_KEY` or Telegram credentials.

Do not deploy from this document unless Kartik chooses a host. The commands below are enough to run the demo on any machine that can keep a Python process alive.

## Run it

From the repository root, with Python 3.9 or newer:

```sh
python3 -m carrydesk serve --demo --host 127.0.0.1 --port 8000 --cache-ttl 600
```

Open [the dashboard](http://127.0.0.1:8000). The page title, banner and source line all say the data is synthetic.

`--cache-ttl 600` matches the existing public-dashboard guidance: one process refresh every ten minutes. Demo mode does not spend API credits either way.

## Put it behind Caddy

Keep Carry Desk on loopback and reverse-proxy the public hostname.

```caddyfile
carry.example.com {
    reverse_proxy 127.0.0.1:8000
}
```

Replace `carry.example.com` with the chosen domain. The dashboard and `/api/opps` accept GET and HEAD only.

## Other hosts

Any host that can run a long-lived process can use:

```sh
python3 -m carrydesk serve --demo --host 0.0.0.0 --port "$PORT"
```

Bind `0.0.0.0` only when the platform requires it. Prefer loopback plus a reverse proxy when you control the machine.

## What the demo is not

- It is not live CoinMarketCap data.
- Persistence on the demo dashboard is a labelled synthetic history built from the same fixture.
- Live collection, probing, calibration and Telegram alerts still need credentials and are separate from this demo.
