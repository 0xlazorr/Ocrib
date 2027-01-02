# Fetch Relay

Fetch Relay is a self-hosted remote download broker and multi-platform device agent. Pair any device using a one-time 6-digit PIN, then dispatch direct download URLs to online devices from a web dashboard anywhere.

## Features

- **PIN-Based Pairing:** Link new receiver devices using a one-time 6-digit PIN exchanged for a persistent device token.
- **Self-Hosted Broker:** Central Python broker with SQLite storage and a web dashboard for device management, privacy locking, and routing history.
- **Multi-Platform Agents:** Native receiver agents for Linux (C and Rust), macOS (LaunchAgent), Windows (Windows Service + NSIS installer), and Android (foreground service).
- **Docker Deployment:** Run the full broker stack with `docker-compose`.

## Getting Started (Broker / Server)

### Option A: Docker (Recommended)
1. Install [Docker](https://docs.docker.com/get-docker/) and [Docker Compose](https://docs.docker.com/compose/install/).
2. Clone the repository and start the stack:
   ```bash
   git clone https://github.com/0xlazorr/fetch-relay.git
   cd fetch-relay
   make docker-up
   ```
3. Open the dashboard at `http://your-server-ip:5000`.

### Option B: Run Locally
1. Ensure Python 3 is installed.
2. Initialize the SQLite database:
   ```bash
   make setup
   ```
3. Start the broker:
   ```bash
   make broker
   ```

For cloud VPS deployment behind Nginx and Let's Encrypt TLS, see [hosting_guide.md](hosting_guide.md).

## Setting Up a Receiver Agent

On the device that will receive files:

1. Build the C agent (requires `gcc` and `libcurl`):
   ```bash
   make agent
   ```
   Or build a Debian package on Linux with `./build_deb.sh`, install on macOS with `./install_mac.sh`, or compile the Rust agent in `agent.rs`.
2. Start the agent pointing to your broker:
   ```bash
   ./remote_agent <your-server-ip-or-domain> 8080
   ```
3. Note the 6-digit PIN printed by the agent.
4. Sign in to the web dashboard and enter the PIN under "1. Link New Device".

## Architecture

- **Broker (`broker.py`):** Serves the web dashboard on port `5000` and maintains persistent TCP connections with paired agents on port `8080` using explicit `DeviceStatus` and `ConnectionState` state machines.
- **Agents (`agent.c`, `agent.rs`, `windows_service.c`, `android/`):** Lightweight background daemons that connect to the broker, validate incoming HTTP/HTTPS URLs, sanitize filenames, and stream files directly to disk.
- **Database (`setup_db.py`, SQLite):** Stores PBKDF2-hashed user accounts, device tokens, and routing history.

## Security

- User accounts use PBKDF2-HMAC-SHA256 (200,000 iterations) and expiring sessions.
- Device auth tokens are saved with `0600` permissions on POSIX systems and zeroized on exit.
- In production, place the web dashboard behind a TLS reverse proxy (Nginx + Certbot) and restrict direct access to port `5000`.

## License

This project is provided as-is for personal and self-hosted remote file management.
