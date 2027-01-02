# Fetch Relay Global Hosting Guide

This guide walks through deploying the Fetch Relay broker to a cloud server so you can dispatch downloads to paired devices from anywhere.

## Prerequisites

1. **A Cloud Server (VPS):** A Linux virtual private server (1 GB RAM on Ubuntu 22.04+ is sufficient) from a provider such as DigitalOcean, Linode, AWS, or Hetzner.
2. **A Domain Name (Optional):** A domain (for example, `fetch-relay.yourdomain.com`) simplifies TLS setup and agent configuration.

## Step 1: Server Preparation

Connect to your VPS via SSH and update packages:

```bash
ssh root@your_server_ip
sudo apt update && sudo apt upgrade -y
```

## Step 2: Install Docker and Docker Compose

```bash
sudo apt install docker.io docker-compose -y
sudo systemctl enable --now docker
```

## Step 3: Deploy Fetch Relay

1. Clone the repository onto the server:
   ```bash
   git clone https://github.com/0xlazorr/fetch-relay.git /opt/fetch-relay
   cd /opt/fetch-relay
   ```
   Alternatively, copy a local checkout with `scp`:
   ```bash
   scp -r /path/to/local/fetch-relay root@your_server_ip:/opt/fetch-relay
   cd /opt/fetch-relay
   ```

2. Start the broker with Docker Compose:
   ```bash
   make docker-up
   ```
   If `make` is not installed, run `docker-compose up --build -d`.

The Fetch Relay broker now listens on:
- Port `5000` for the web dashboard.
- Port `8080` for persistent agent TCP connections.

## Step 4: Configure the Firewall

Allow SSH, dashboard, and agent ports through `ufw` (and mirror these rules in your cloud provider's security group):

```bash
sudo ufw allow 22/tcp    # SSH
sudo ufw allow 5000/tcp  # Web Dashboard (remove after enabling Nginx HTTPS)
sudo ufw allow 8080/tcp  # Agent TCP
sudo ufw enable
```

## Step 5: Connect Receiver Agents

On a receiving device, launch the agent against your server IP or domain:

```bash
./remote_agent YOUR_SERVER_IP 8080
```

Open `http://YOUR_SERVER_IP:5000`, sign in, and pair the device with the 6-digit PIN printed by the agent.

## Step 6: Production HTTPS with Nginx and Certbot

Avoid exposing port `5000` directly on the public internet. Reverse proxy the web dashboard through Nginx with a Let's Encrypt certificate:

1. Install Nginx and Certbot:
   ```bash
   sudo apt install nginx certbot python3-certbot-nginx -y
   ```

2. Create `/etc/nginx/sites-available/fetch-relay` (replacing `fetch-relay.yourdomain.com` with your domain):
   ```nginx
   server {
       listen 80;
       server_name fetch-relay.yourdomain.com;

       location / {
           proxy_pass http://127.0.0.1:5000;
           proxy_set_header Host $host;
           proxy_set_header X-Real-IP $remote_addr;
           proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
       }
   }
   ```

3. Enable the site and test the configuration:
   ```bash
   sudo ln -s /etc/nginx/sites-available/fetch-relay /etc/nginx/sites-enabled/
   sudo nginx -t
   sudo systemctl restart nginx
   ```

4. Provision TLS with Certbot:
   ```bash
   sudo certbot --nginx -d fetch-relay.yourdomain.com
   ```

5. Update firewall rules so port `5000` is no longer exposed publicly:
   ```bash
   sudo ufw allow 80/tcp
   sudo ufw allow 443/tcp
   sudo ufw delete allow 5000/tcp
   ```

Your dashboard is now reachable at `https://fetch-relay.yourdomain.com`. Keep port `8080` open (or proxied via a TLS TCP stream) for agents:

```bash
./remote_agent fetch-relay.yourdomain.com 8080
```
