#!/bin/bash
# Fetch Relay Agent Debian Packaging Script

set -e

PKG_DIR="deb_build"
DEB_VERSION="1.0.0"
DEB_NAME="fetch-relay-agent_${DEB_VERSION}_amd64"
DEB_PATH="${PKG_DIR}/${DEB_NAME}"

echo "=== Building Fetch Relay Agent Debian Package ==="

# 1. Clean previous build files
rm -rf "$PKG_DIR"
mkdir -p "${DEB_PATH}/DEBIAN"
mkdir -p "${DEB_PATH}/usr/bin"
mkdir -p "${DEB_PATH}/lib/systemd/system"
mkdir -p "${DEB_PATH}/etc/default"

# 2. Compile the agent binary
echo "Compiling agent.c..."
gcc -Wall -O2 agent.c -lcurl -o "${DEB_PATH}/usr/bin/remote_agent"

# 3. Copy systemd service file
cp fetch-relay-agent.service "${DEB_PATH}/lib/systemd/system/"

# 4. Create default configuration file
cat << 'EOF' > "${DEB_PATH}/etc/default/fetch-relay-agent"
# Configuration for Fetch Relay Remote Agent Service
# Point to your Fetch Relay cloud broker IP or domain name
FETCH_RELAY_SERVER="127.0.0.1"
FETCH_RELAY_PORT="8080"
EOF

# 5. Create control file
cat << EOF > "${DEB_PATH}/DEBIAN/control"
Package: fetch-relay-agent
Version: ${DEB_VERSION}
Section: utils
Priority: optional
Architecture: amd64
Depends: libc6, libcurl4
Maintainer: 0xlazorr <107036465+0xlazorr@users.noreply.github.com>
Description: Fetch Relay Remote Download Agent
 A lightweight background daemon that runs on receiver devices
 to trigger and stream remote file downloads.
EOF

# 6. Create post-installation script (postinst)
cat << 'EOF' > "${DEB_PATH}/DEBIAN/postinst"
#!/bin/sh
set -e

# Create fetch-relay user and group if they do not exist
if ! getent group fetch-relay >/dev/null; then
    groupadd -r fetch-relay
fi

if ! getent passwd fetch-relay >/dev/null; then
    useradd -r -g fetch-relay -d /var/lib/fetch-relay -s /sbin/nologin -c "Fetch Relay Agent daemon" fetch-relay
fi

# Create state directory
mkdir -p /var/lib/fetch-relay
chown -R fetch-relay:fetch-relay /var/lib/fetch-relay
chmod 750 /var/lib/fetch-relay

# Reload systemd, enable and start service
systemctl daemon-reload || true
systemctl enable fetch-relay-agent.service || true
systemctl restart fetch-relay-agent.service || true

echo "Fetch Relay Agent service installed and started successfully."
EOF
chmod 755 "${DEB_PATH}/DEBIAN/postinst"

# 7. Create pre-removal script (prerm)
cat << 'EOF' > "${DEB_PATH}/DEBIAN/prerm"
#!/bin/sh
set -e

if [ "$1" = "remove" ] || [ "$1" = "deconfigure" ]; then
    echo "Stopping Fetch Relay Agent service..."
    systemctl stop fetch-relay-agent.service || true
    systemctl disable fetch-relay-agent.service || true
fi
EOF
chmod 755 "${DEB_PATH}/DEBIAN/prerm"

# 8. Create post-removal script (postrm)
cat << 'EOF' > "${DEB_PATH}/DEBIAN/postrm"
#!/bin/sh
set -e

if [ "$1" = "purge" ]; then
    echo "Purging configuration and data files for Fetch Relay Agent..."
    rm -rf /var/lib/fetch-relay
    rm -f /etc/default/fetch-relay-agent
fi

systemctl daemon-reload || true
EOF
chmod 755 "${DEB_PATH}/DEBIAN/postrm"

# 9. Build the debian package
echo "Packaging using dpkg-deb..."
dpkg-deb --build --root-owner-group "$DEB_PATH"

# 10. Copy package to root directory
cp "${DEB_PATH}.deb" ./fetch-relay-agent.deb
echo "=== Success! Package built: fetch-relay-agent.deb ==="
