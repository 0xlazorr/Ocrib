#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <ctype.h>
#include <winsock2.h>
#include <ws2tcpip.h>
#include <curl/curl.h>
#include <time.h>
#include <windows.h>

#define DEFAULT_PORT 8080
#define DEFAULT_HOST "127.0.0.1"
#define AUTH_KEY_FILE "auth.key"
#define SERVICE_NAME "FetchRelayAgentService"
#define MAX_TOKEN_LEN 128
#define MAX_BUFFER_LEN 2048
#define MAX_FILENAME_LEN 128

typedef enum {
    AGENT_STATE_DISCONNECTED = 0,
    AGENT_STATE_PAIRING,
    AGENT_STATE_AUTHENTICATING,
    AGENT_STATE_ACTIVE,
    AGENT_STATE_STOPPING
} AgentState;

SERVICE_STATUS        g_ServiceStatus = {0};
SERVICE_STATUS_HANDLE g_StatusHandle = NULL;
HANDLE                g_ServiceStopEvent = NULL;

VOID WINAPI ServiceMain(DWORD argc, LPTSTR *argv);
VOID WINAPI ServiceCtrlHandler(DWORD request);
DWORD WINAPI AgentThread(LPVOID lpParam);

char server_host[256] = DEFAULT_HOST;
int server_port = DEFAULT_PORT;

static int is_stopping(void)
{
    if (g_ServiceStopEvent == NULL) return 0;
    return WaitForSingleObject(g_ServiceStopEvent, 0) == WAIT_OBJECT_0;
}

static size_t write_chunk_to_disk(void *ptr, size_t size, size_t nmemb, FILE *stream)
{
    return fwrite(ptr, size, nmemb, stream);
}

static void send_desktop_notification(const char *filename)
{
    char message[256];
    snprintf(message, sizeof(message), "Download Complete: %s", filename);
    MessageBoxA(NULL, message, "Fetch Relay Agent", MB_OK | MB_ICONINFORMATION);
}

static void trim_newline(char *s)
{
    while (*s) {
        if (*s == '\n' || *s == '\r') {
            *s = '\0';
            break;
        }
        s++;
    }
}

static int is_valid_http_url(const char *url)
{
    if (!url) return 0;
    size_t len = strlen(url);
    if (len < 10 || len >= MAX_BUFFER_LEN) return 0;
    if (strncmp(url, "http://", 7) != 0 && strncmp(url, "https://", 8) != 0) {
        return 0;
    }
    for (size_t i = 0; i < len; i++) {
        unsigned char c = (unsigned char)url[i];
        if (c < 0x20 || c == 0x7f) return 0;
    }
    return 1;
}

static void sanitize_filename(const char *url, char *out, size_t out_size)
{
    if (!out || out_size < 2) return;

    const char *base = strrchr(url, '/');
    base = (base != NULL) ? base + 1 : "downloaded_file";

    size_t j = 0;
    for (size_t i = 0; base[i] != '\0' && base[i] != '?' && base[i] != '#' && j + 1 < out_size; i++) {
        unsigned char c = (unsigned char)base[i];
        if (isalnum(c) || c == '.' || c == '_' || c == '-') {
            out[j++] = (char)c;
        } else {
            out[j++] = '_';
        }
    }
    out[j] = '\0';

    if (j == 0 || out[0] == '.' || out[0] == '-' || strcmp(out, "..") == 0) {
        snprintf(out, out_size, "%s", "downloaded_file");
    }
}

int main(int argc, char *argv[])
{
    if (argc > 1) {
        strncpy(server_host, argv[1], sizeof(server_host) - 1);
        server_host[sizeof(server_host) - 1] = '\0';
        if (argc > 2) {
            int parsed_port = atoi(argv[2]);
            if (parsed_port > 0 && parsed_port <= 65535) {
                server_port = parsed_port;
            }
        }

        printf("Running Fetch Relay Agent in Console Mode...\n");
        AgentThread(NULL);
        return 0;
    }

    SERVICE_TABLE_ENTRY ServiceTable[] =
    {
        {SERVICE_NAME, (LPSERVICE_MAIN_FUNCTION)ServiceMain},
        {NULL, NULL}
    };

    StartServiceCtrlDispatcher(ServiceTable);
    return 0;
}

VOID WINAPI ServiceMain(DWORD argc, LPTSTR *argv)
{
    (void)argc;
    (void)argv;

    g_StatusHandle = RegisterServiceCtrlHandler(SERVICE_NAME, ServiceCtrlHandler);
    if (g_StatusHandle == NULL) {
        return;
    }

    g_ServiceStatus.dwServiceType = SERVICE_WIN32_OWN_PROCESS;
    g_ServiceStatus.dwCurrentState = SERVICE_START_PENDING;
    g_ServiceStatus.dwControlsAccepted = SERVICE_ACCEPT_STOP | SERVICE_ACCEPT_SHUTDOWN;
    g_ServiceStatus.dwWin32ExitCode = 0;
    g_ServiceStatus.dwServiceSpecificExitCode = 0;
    g_ServiceStatus.dwCheckPoint = 0;
    g_ServiceStatus.dwWaitHint = 0;
    SetServiceStatus(g_StatusHandle, &g_ServiceStatus);

    g_ServiceStopEvent = CreateEvent(NULL, TRUE, FALSE, NULL);
    if (g_ServiceStopEvent == NULL) {
        g_ServiceStatus.dwCurrentState = SERVICE_STOPPED;
        g_ServiceStatus.dwWin32ExitCode = GetLastError();
        SetServiceStatus(g_StatusHandle, &g_ServiceStatus);
        return;
    }

    g_ServiceStatus.dwCurrentState = SERVICE_RUNNING;
    SetServiceStatus(g_StatusHandle, &g_ServiceStatus);

    HANDLE hThread = CreateThread(NULL, 0, AgentThread, NULL, 0, NULL);

    WaitForSingleObject(g_ServiceStopEvent, INFINITE);

    if (hThread != NULL) {
        WaitForSingleObject(hThread, 5000);
        CloseHandle(hThread);
    }

    CloseHandle(g_ServiceStopEvent);
    g_ServiceStopEvent = NULL;

    g_ServiceStatus.dwControlsAccepted = 0;
    g_ServiceStatus.dwCurrentState = SERVICE_STOPPED;
    g_ServiceStatus.dwWin32ExitCode = 0;
    SetServiceStatus(g_StatusHandle, &g_ServiceStatus);
}

VOID WINAPI ServiceCtrlHandler(DWORD request)
{
    switch (request) {
        case SERVICE_CONTROL_STOP:
        case SERVICE_CONTROL_SHUTDOWN:
            g_ServiceStatus.dwWin32ExitCode = 0;
            g_ServiceStatus.dwCurrentState = SERVICE_STOP_PENDING;
            SetServiceStatus(g_StatusHandle, &g_ServiceStatus);
            if (g_ServiceStopEvent != NULL) {
                SetEvent(g_ServiceStopEvent);
            }
            break;
        default:
            break;
    }
}

DWORD WINAPI AgentThread(LPVOID lpParam)
{
    (void)lpParam;

    WSADATA wsaData;
    if (WSAStartup(MAKEWORD(2, 2), &wsaData) != 0) {
        return 1;
    }

    char token[MAX_TOKEN_LEN] = {0};
    int has_token = 0;

    char app_data_dir[MAX_PATH];
    char key_filepath[MAX_PATH];
    if (GetEnvironmentVariable("ProgramData", app_data_dir, MAX_PATH) > 0) {
        snprintf(key_filepath, sizeof(key_filepath), "%s\\FetchRelay", app_data_dir);
        CreateDirectory(key_filepath, NULL);
        snprintf(key_filepath, sizeof(key_filepath), "%s\\FetchRelay\\%s", app_data_dir, AUTH_KEY_FILE);
    } else {
        snprintf(key_filepath, sizeof(key_filepath), "%s", AUTH_KEY_FILE);
    }

    FILE *token_file = fopen(key_filepath, "r");
    if (token_file) {
        if (fgets(token, sizeof(token), token_file)) {
            trim_newline(token);
            if (strlen(token) > 0) has_token = 1;
        }
        fclose(token_file);
    }

    AgentState state = AGENT_STATE_DISCONNECTED;

    while (!is_stopping()) {
        state = AGENT_STATE_DISCONNECTED;

        SOCKET sock = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
        if (sock == INVALID_SOCKET) { Sleep(5000); continue; }

        DWORD recv_timeout = 5000;
        setsockopt(sock, SOL_SOCKET, SO_RCVTIMEO, (const char *)&recv_timeout, sizeof(recv_timeout));

        struct addrinfo hints, *result = NULL;
        memset(&hints, 0, sizeof(hints));
        hints.ai_family = AF_INET;
        hints.ai_socktype = SOCK_STREAM;
        hints.ai_protocol = IPPROTO_TCP;

        char port_str[16];
        snprintf(port_str, sizeof(port_str), "%d", server_port);
        if (getaddrinfo(server_host, port_str, &hints, &result) != 0 || result == NULL) {
            closesocket(sock);
            Sleep(5000);
            continue;
        }

        if (connect(sock, result->ai_addr, (int)result->ai_addrlen) == SOCKET_ERROR) {
            freeaddrinfo(result);
            closesocket(sock);
            Sleep(5000);
            continue;
        }
        freeaddrinfo(result);

        char buffer[MAX_BUFFER_LEN] = {0};

        if (!has_token) {
            state = AGENT_STATE_PAIRING;
            srand((unsigned int)(time(NULL) ^ GetCurrentProcessId()));
            int pin = 100000 + rand() % 900000;

            char computer_name[MAX_COMPUTERNAME_LENGTH + 1];
            DWORD size = sizeof(computer_name);
            if (!GetComputerName(computer_name, &size)) {
                strcpy(computer_name, "WindowsDevice");
            }

            char pin_msg[512];
            snprintf(pin_msg, sizeof(pin_msg), "PIN:%d|NAME:%s", pin, computer_name);
            if (send(sock, pin_msg, (int)strlen(pin_msg), 0) == SOCKET_ERROR) {
                closesocket(sock);
                Sleep(2000);
                continue;
            }

            int bytes = recv(sock, buffer, sizeof(buffer) - 1, 0);
            if (bytes > 0) {
                buffer[bytes] = '\0';
                trim_newline(buffer);
                if (strncmp(buffer, "VERIFIED:", 9) == 0) {
                    size_t token_len = strlen(buffer + 9);
                    if (token_len > 0 && token_len < sizeof(token)) {
                        memcpy(token, buffer + 9, token_len);
                        token[token_len] = '\0';
                        FILE *new_file = fopen(key_filepath, "w");
                        if (new_file) { fprintf(new_file, "%s", token); fclose(new_file); }
                        has_token = 1;
                        state = AGENT_STATE_ACTIVE;
                    } else {
                        closesocket(sock);
                        Sleep(2000);
                        continue;
                    }
                } else {
                    closesocket(sock);
                    Sleep(2000);
                    continue;
                }
            } else {
                closesocket(sock);
                Sleep(2000);
                continue;
            }
        } else {
            state = AGENT_STATE_AUTHENTICATING;
            char auth_msg[256];
            snprintf(auth_msg, sizeof(auth_msg), "TOKEN:%s", token);
            if (send(sock, auth_msg, (int)strlen(auth_msg), 0) == SOCKET_ERROR) {
                closesocket(sock);
                Sleep(5000);
                continue;
            }
            state = AGENT_STATE_ACTIVE;
        }

        while (!is_stopping() && state == AGENT_STATE_ACTIVE) {
            memset(buffer, 0, sizeof(buffer));
            int bytes = recv(sock, buffer, sizeof(buffer) - 1, 0);
            if (bytes == SOCKET_ERROR && WSAGetLastError() == WSAETIMEDOUT) {
                continue;
            }
            if (bytes <= 0) break;
            buffer[bytes] = '\0';
            trim_newline(buffer);

            if (!is_valid_http_url(buffer)) {
                continue;
            }

            char filename[MAX_FILENAME_LEN];
            sanitize_filename(buffer, filename, sizeof(filename));

            char download_path[MAX_PATH];
            char user_profile[MAX_PATH];
            if (GetEnvironmentVariable("USERPROFILE", user_profile, MAX_PATH) > 0) {
                snprintf(download_path, sizeof(download_path), "%s\\Downloads\\%s", user_profile, filename);
            } else {
                snprintf(download_path, sizeof(download_path), "%s", filename);
            }

            CURL *curl = curl_easy_init();
            if (curl) {
                FILE *fp = fopen(download_path, "wb");
                if (fp) {
                    curl_easy_setopt(curl, CURLOPT_URL, buffer);
                    curl_easy_setopt(curl, CURLOPT_FOLLOWLOCATION, 1L);
                    curl_easy_setopt(curl, CURLOPT_MAXREDIRS, 5L);
                    curl_easy_setopt(curl, CURLOPT_CONNECTTIMEOUT, 30L);
                    curl_easy_setopt(curl, CURLOPT_TIMEOUT, 300L);
                    curl_easy_setopt(curl, CURLOPT_WRITEFUNCTION, write_chunk_to_disk);
                    curl_easy_setopt(curl, CURLOPT_WRITEDATA, fp);
                    if (curl_easy_perform(curl) == CURLE_OK) {
                        send_desktop_notification(filename);
                    }
                    fclose(fp);
                }
                curl_easy_cleanup(curl);
            }
        }
        closesocket(sock);
        if (!is_stopping()) Sleep(5000);
    }

    state = AGENT_STATE_STOPPING;
    (void)state;
    SecureZeroMemory(token, sizeof(token));
    WSACleanup();
    return 0;
}
