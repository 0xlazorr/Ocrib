# Ocrib

Remote download proxy consisting of a Python web/TCP broker and a C receiver agent paired via a one-time 6-digit PIN.

## Components

- `broker.py`: Flask web dashboard, SQLite store, and TCP agent coordinator.
- `agent.c` / `windows_service.c`: C client agent using `libcurl` to stream downloads directly to the target host.

## Setup

### Broker

```bash
make setup
make broker
```

Or with Docker:
```bash
make docker-up
```

### Receiver Agent

```bash
./install.sh
./remote_agent <broker-host>
```

Enter the displayed 6-digit PIN in the web dashboard to pair the device.

## Security Notes

Deploy the broker behind a TLS reverse proxy (such as Nginx with HTTPS) so credentials, pairing tokens, and download requests are encrypted in transit.
