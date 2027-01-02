let currentUser = null;
let dashboardInterval = null;

function toggleTheme() {
    const body = document.body;
    const text = document.getElementById("themeText");
    const icon = document.getElementById("themeIcon");

    const moonPath = "M21.752 15.002A9.718 9.718 0 0118 15.75c-5.385 0-9.75-4.365-9.75-9.75 0-1.33.266-2.597.748-3.752A9.753 9.753 0 003 11.25C3 16.635 7.365 21 12.75 21a9.753 9.753 0 009.002-5.998z";
    const sunPath = "M12 2.25a.75.75 0 01.75.75v2.25a.75.75 0 01-1.5 0V3a.75.75 0 01.75-.75zM7.5 12a4.5 4.5 0 119 0 4.5 4.5 0 01-9 0zM18.894 6.166a.75.75 0 00-1.06-1.06l-1.591 1.59a.75.75 0 101.06 1.061l1.591-1.59zM21.75 12a.75.75 0 01-.75.75h-2.25a.75.75 0 010-1.5H21a.75.75 0 01.75.75zM17.834 18.894a.75.75 0 001.06-1.06l-1.59-1.591a.75.75 0 10-1.061 1.06l1.591 1.591zM12 18a.75.75 0 01.75.75V21a.75.75 0 01-1.5 0v-2.25A.75.75 0 0112 18zM7.758 17.303a.75.75 0 00-1.061-1.06l-1.591 1.59a.75.75 0 001.06 1.061l1.591-1.59zM6 12a.75.75 0 01-.75.75H3a.75.75 0 010-1.5h2.25A.75.75 0 016 12zM6.697 7.757a.75.75 0 001.06-1.06l-1.59-1.591a.75.75 0 00-1.061 1.06l1.59 1.591z";

    if (body.getAttribute("data-theme") === "light") {
        body.removeAttribute("data-theme");
        localStorage.setItem("theme", "dark");
        text.textContent = "Light Mode";
        icon.innerHTML = `<path d="${sunPath}"/>`;
    } else {
        body.setAttribute("data-theme", "light");
        localStorage.setItem("theme", "light");
        text.textContent = "Dark Mode";
        icon.innerHTML = `<path fill-rule="evenodd" clip-rule="evenodd" d="${moonPath}"/>`;
    }
}

if (localStorage.getItem("theme") === "light") {
    document.body.setAttribute("data-theme", "light");
    document.getElementById("themeText").textContent = "Dark Mode";
    document.getElementById("themeIcon").innerHTML = `<path fill-rule="evenodd" clip-rule="evenodd" d="M21.752 15.002A9.718 9.718 0 0118 15.75c-5.385 0-9.75-4.365-9.75-9.75 0-1.33.266-2.597.748-3.752A9.753 9.753 0 003 11.25C3 16.635 7.365 21 12.75 21a9.753 9.753 0 009.002-5.998z"/>`;
}

function toggleVisibility(inputId, btn) {
    const input = document.getElementById(inputId);
    const iconOpen = btn.querySelector('.eye-open');
    const iconClosed = btn.querySelector('.eye-closed');
    if (input.type === "password") {
        input.type = "text";
        iconOpen.classList.add('hidden');
        iconClosed.classList.remove('hidden');
    } else {
        input.type = "password";
        iconOpen.classList.remove('hidden');
        iconClosed.classList.add('hidden');
    }
}

function switchScreen(screenId) {
    document.getElementById('authScreen').classList.add('hidden');
    document.getElementById('registerScreen').classList.add('hidden');
    document.getElementById('forgotScreen').classList.add('hidden');
    document.getElementById('dashboardScreen').classList.add('hidden');
    document.getElementById(screenId).classList.remove('hidden');
    document.querySelectorAll('p[id$="Status"]').forEach(p => p.textContent = '');
}

function getAuthHeaders() {
    const headers = { "Content-Type": "application/json" };
    if (currentUser && currentUser.session_token) {
        headers["Authorization"] = "Bearer " + currentUser.session_token;
    }
    return headers;
}

async function apiCall(endpoint, payload) {
    try {
        const res = await fetch(endpoint, {
            method: "POST",
            headers: getAuthHeaders(),
            body: JSON.stringify(payload)
        });
        const data = await res.json().catch(() => ({ error: "Invalid server response" }));
        return { status: res.status, data: data };
    } catch (_err) {
        return { status: 0, data: { error: "Network error communicating with server." } };
    }
}

async function login() {
    const id = document.getElementById('loginId').value;
    const p = document.getElementById('password').value;
    const res = await apiCall('/api/login', { login_id: id, password: p });
    if (res.status === 200) {
        currentUser = res.data;
        switchScreen('dashboardScreen');
        document.getElementById('welcomeMsg').textContent = "Logged in as " + currentUser.username;
        loadDashboard();
        if (dashboardInterval) clearInterval(dashboardInterval);
        dashboardInterval = setInterval(loadDashboard, 5000);
    } else {
        document.getElementById('authStatus').textContent = res.data.error || "Login failed";
    }
}

async function register() {
    const u = document.getElementById('regUser').value;
    const e = document.getElementById('regEmail').value;
    const p = document.getElementById('regPass').value;
    const res = await apiCall('/api/register', { username: u, email: e, password: p });
    const status = document.getElementById('regStatus');
    if (res.status === 200) {
        status.style.color = "#4caf50";
        status.textContent = "Account created. You may now login.";
        setTimeout(() => switchScreen('authScreen'), 2000);
    } else {
        status.style.color = "#ef4444";
        status.textContent = res.data.error || "Registration failed";
    }
}

async function requestReset() {
    const e = document.getElementById('resetEmail').value;
    await apiCall('/api/forgot', { email: e });
    const status = document.getElementById('resetStatus');
    status.style.color = "#4caf50";
    status.textContent = "If the account exists, a reset request was recorded.";
    document.getElementById('requestResetPhase').classList.add('hidden');
    document.getElementById('applyResetPhase').classList.remove('hidden');
}

async function applyReset() {
    const t = document.getElementById('resetToken').value;
    const p = document.getElementById('newPassword').value;
    const res = await apiCall('/api/reset', { token: t, password: p });
    const status = document.getElementById('resetStatus');
    if (res.status === 200) {
        status.style.color = "#4caf50";
        status.textContent = "Password updated! Redirecting...";
        setTimeout(() => switchScreen('authScreen'), 2000);
    } else {
        status.style.color = "#ef4444";
        status.textContent = res.data.error || "Password reset failed";
    }
}

function logout() {
    if (currentUser && currentUser.session_token) {
        apiCall('/api/logout', {});
    }
    currentUser = null;
    if (dashboardInterval) {
        clearInterval(dashboardInterval);
        dashboardInterval = null;
    }
    switchScreen('authScreen');
    document.getElementById('loginId').value = "";
    document.getElementById('password').value = "";
}

async function pairDevice() {
    const token = document.getElementById('newToken').value.trim();
    let name = document.getElementById('newName').value.trim();
    const statusEl = document.getElementById('pairStatus');

    if (!token || token.length < 6) {
        statusEl.style.color = "#ef4444";
        statusEl.textContent = "Please enter a valid 6-digit PIN.";
        return;
    }

    if (!name && currentUser) {
        name = currentUser.username + "'s Device";
    }

    const res = await apiCall('/api/pair', { token: token, name: name });
    if (res.status === 200) {
        statusEl.style.color = "#4caf50";
        statusEl.textContent = "Device linked successfully.";
        document.getElementById('newToken').value = "";
        document.getElementById('newName').value = "";
        loadDashboard();
    } else if (res.status === 401) {
        logout();
        return;
    } else {
        statusEl.style.color = "#ef4444";
        statusEl.textContent = res.data.error || "Pairing failed";
    }
    setTimeout(() => { statusEl.textContent = ""; }, 3000);
}

async function sendLink() {
    const checkboxes = document.querySelectorAll("#deviceCheckboxes input[type='checkbox']:checked");
    const tokens = Array.from(checkboxes).map(cb => cb.value);
    const link = document.getElementById("urlInput").value.trim();
    const statusEl = document.getElementById("routeStatus");

    if (!link) {
        statusEl.style.color = "#ef4444";
        statusEl.textContent = "Error: Please paste a download link first.";
        setTimeout(() => { statusEl.textContent = ""; }, 3000);
        return;
    }

    if (tokens.length === 0) {
        statusEl.style.color = "#ef4444";
        statusEl.textContent = "Error: No online device selected.";
        setTimeout(() => { statusEl.textContent = ""; }, 3000);
        return;
    }

    const res = await apiCall('/api/download', { tokens: tokens, link: link });
    if (res.status === 200) {
        statusEl.style.color = "#4caf50";
        statusEl.textContent = `Transmitted to ${tokens.length} device(s).`;
        document.getElementById("urlInput").value = "";
        loadDashboard();
    } else if (res.status === 401) {
        logout();
        return;
    } else {
        statusEl.style.color = "#ef4444";
        statusEl.textContent = res.data.error || "Error communicating with server.";
    }
    setTimeout(() => { statusEl.textContent = ""; }, 3000);
}

async function toggleLock(token) {
    const res = await apiCall('/api/toggle_lock', { token: token });
    if (res.status === 401) {
        logout();
        return;
    }
    loadDashboard();
}

function loadDashboard() {
    if (!currentUser || !currentUser.session_token) return;

    const checkedTokens = new Set(
        Array.from(document.querySelectorAll("#deviceCheckboxes input[type='checkbox']:checked"))
            .map(cb => cb.value)
    );

    fetch('/api/dashboard', {
        headers: { "Authorization": "Bearer " + currentUser.session_token }
    })
        .then(res => {
            if (res.status === 401) {
                logout();
                return null;
            }
            return res.json();
        })
        .then(data => {
            if (!data || !Array.isArray(data.devices) || !Array.isArray(data.history)) return;

            const deviceTable = document.getElementById('deviceTable');
            deviceTable.textContent = '';

            const checkboxContainer = document.getElementById('deviceCheckboxes');
            checkboxContainer.textContent = '';
            let hasUnlockedOnline = false;

            data.devices.forEach(d => {
                const tr = document.createElement('tr');

                const tdName = document.createElement('td');
                tdName.textContent = d.name + (d.is_locked ? ' (LOCKED)' : '');
                tr.appendChild(tdName);

                const tdToken = document.createElement('td');
                tdToken.textContent = String(d.token || '').substring(0, 8) + '...';
                tr.appendChild(tdToken);

                const tdStatus = document.createElement('td');
                tdStatus.className = d.status === 'online' ? 'online' : 'offline';
                tdStatus.textContent = String(d.status || '').toUpperCase();
                tr.appendChild(tdStatus);

                const tdLock = document.createElement('td');
                const lockBtn = document.createElement('button');
                lockBtn.type = 'button';
                lockBtn.textContent = d.is_locked ? 'Unlock' : 'Lock';
                lockBtn.style.padding = '5px 10px';
                lockBtn.style.fontSize = '12px';
                lockBtn.style.background = d.is_locked ? '#ef4444' : '#3b82f6';
                lockBtn.style.width = 'auto';
                lockBtn.style.margin = '0';
                lockBtn.addEventListener('click', () => toggleLock(d.token));
                tdLock.appendChild(lockBtn);
                tr.appendChild(tdLock);

                deviceTable.appendChild(tr);

                if (d.status === 'online' && !d.is_locked) {
                    hasUnlockedOnline = true;
                    const rowDiv = document.createElement('div');
                    rowDiv.style.display = 'flex';
                    rowDiv.style.alignItems = 'center';
                    rowDiv.style.marginBottom = '5px';

                    const cb = document.createElement('input');
                    cb.type = 'checkbox';
                    cb.id = 'cb_' + d.token;
                    cb.value = d.token;
                    cb.checked = checkedTokens.has(d.token);
                    cb.style.width = 'auto';
                    cb.style.marginRight = '10px';

                    const label = document.createElement('label');
                    label.htmlFor = cb.id;
                    label.style.margin = '0';
                    label.style.fontSize = '14px';
                    label.style.cursor = 'pointer';
                    label.textContent = d.name;

                    rowDiv.appendChild(cb);
                    rowDiv.appendChild(label);
                    checkboxContainer.appendChild(rowDiv);
                }
            });

            if (!hasUnlockedOnline) {
                const emptySpan = document.createElement('span');
                emptySpan.style.color = 'var(--text-muted)';
                emptySpan.style.fontSize = '14px';
                emptySpan.textContent = 'No devices online/unlocked';
                checkboxContainer.appendChild(emptySpan);
            }

            const historyTable = document.getElementById('historyTable');
            historyTable.textContent = '';

            data.history.forEach(h => {
                const tr = document.createElement('tr');

                const tdTime = document.createElement('td');
                const parsedDate = new Date(h.time + " UTC");
                tdTime.textContent = Number.isNaN(parsedDate.getTime())
                    ? String(h.time || '')
                    : parsedDate.toLocaleString(undefined, {
                        year: 'numeric',
                        month: 'short',
                        day: 'numeric',
                        hour: '2-digit',
                        minute: '2-digit',
                        second: '2-digit'
                    });
                tr.appendChild(tdTime);

                const tdDev = document.createElement('td');
                tdDev.textContent = String(h.name || '');
                tr.appendChild(tdDev);

                const tdLink = document.createElement('td');
                tdLink.textContent = String(h.link || '');
                tr.appendChild(tdLink);

                historyTable.appendChild(tr);
            });
        })
        .catch(() => {});
}
