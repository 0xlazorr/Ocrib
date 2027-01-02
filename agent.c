#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <ctype.h>
#include <unistd.h>
#include <fcntl.h>
#include <signal.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <arpa/inet.h>
#include <curl/curl.h>
#include <time.h>
#include <netdb.h>
#include <pwd.h>

#define DEFAULT_PORT 8080
#define DEFAULT_HOST "127.0.0.1"
#define AUTH_KEY_FILE "auth.key"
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

static volatile sig_atomic_t g_running = 1;

static void handle_signal(int sig)
{
    (void)sig;
    g_running = 0;
}

static void secure_zero(void *ptr, size_t len)
{
    volatile unsigned char *p = (volatile unsigned char *)ptr;
    while (len--) {
        *p++ = 0;
    }
}

static size_t write_chunk_to_disk(void *ptr, size_t size, size_t nmemb, FILE *stream)
{
    return fwrite(ptr, size, nmemb, stream);
}

static int generate_secure_pin(void)
{
    unsigned int val = 0;
    int fd = open("/dev/urandom", O_RDONLY);
    if (fd >= 0) {
        ssize_t n = read(fd, &val, sizeof(val));
        close(fd);
        if (n == (ssize_t)sizeof(val)) {
            return (int)(100000U + (val % 900000U));
        }
    }
    srand((unsigned int)(time(NULL) ^ (unsigned int)getpid()));
    return 100000 + (rand() % 900000);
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

static void send_desktop_notification(const char *filename)
{
    char message[256];
    snprintf(message, sizeof(message), "Download Complete: %s", filename);

    pid_t pid = fork();
    if (pid == 0) {
#ifdef __APPLE__
        char *args[] = {
            "osascript",
            "-e", "on run argv",
            "-e", "display notification (item 1 of argv) with title \"Fetch Relay Agent\"",
            "-e", "end run",
            "--",
            message,
            NULL
        };
        execvp("osascript", args);
#else
        char *args[] = {
            "notify-send",
            "--",
            "Fetch Relay Agent",
            message,
            NULL
        };
        execvp("notify-send", args);
#endif
        _exit(127);
    } else if (pid > 0) {
        int status = 0;
        waitpid(pid, &status, 0);
    }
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

static int save_auth_token(const char *token)
{
    int fd = open(AUTH_KEY_FILE, O_WRONLY | O_CREAT | O_TRUNC, 0600);
    if (fd < 0) return -1;
    FILE *f = fdopen(fd, "w");
    if (!f) {
        close(fd);
        return -1;
    }
    fprintf(f, "%s", token);
    fclose(f);
    return 0;
}

int main(int argc, char *argv[])
{
    signal(SIGINT, handle_signal);
    signal(SIGTERM, handle_signal);

    const char *server_host = DEFAULT_HOST;
    int server_port = DEFAULT_PORT;

    if (argc > 1) server_host = argv[1];
    if (argc > 2) {
        int parsed_port = atoi(argv[2]);
        if (parsed_port > 0 && parsed_port <= 65535) {
            server_port = parsed_port;
        }
    }

    char token[MAX_TOKEN_LEN] = {0};
    int has_token = 0;

    FILE *token_file = fopen(AUTH_KEY_FILE, "r");
    if (token_file) {
        if (fgets(token, sizeof(token), token_file)) {
            trim_newline(token);
            if (strlen(token) > 0) has_token = 1;
        }
        fclose(token_file);
    }

    printf("Fetch Relay Agent Starting...\n");
    printf("Connecting to %s:%d\n", server_host, server_port);

    AgentState state = AGENT_STATE_DISCONNECTED;

    while (g_running) {
        state = AGENT_STATE_DISCONNECTED;

        struct addrinfo hints;
        struct addrinfo *res = NULL;
        memset(&hints, 0, sizeof(hints));
        hints.ai_family = AF_UNSPEC;
        hints.ai_socktype = SOCK_STREAM;

        char port_str[16];
        snprintf(port_str, sizeof(port_str), "%d", server_port);
        if (getaddrinfo(server_host, port_str, &hints, &res) != 0 || !res) {
            sleep(5);
            continue;
        }

        int sock = socket(res->ai_family, res->ai_socktype, res->ai_protocol);
        if (sock < 0) {
            freeaddrinfo(res);
            sleep(5);
            continue;
        }

        if (connect(sock, res->ai_addr, res->ai_addrlen) < 0) {
            freeaddrinfo(res);
            close(sock);
            sleep(5);
            continue;
        }
        freeaddrinfo(res);

        char buffer[MAX_BUFFER_LEN] = {0};
        struct passwd *pw = getpwuid(getuid());
        const char *account_name = (pw && pw->pw_name) ? pw->pw_name : "Unknown User";

        if (!has_token) {
            state = AGENT_STATE_PAIRING;
            int pin = generate_secure_pin();

            printf("\n========================================\n");
            printf(" NEW DEVICE DETECTED (Account: %s)\n", account_name);
            printf(" Enter this PIN on your web dashboard:\n");
            printf(" ---> %d <--- \n", pin);
            printf("========================================\n\n");

            char pin_msg[512];
            snprintf(pin_msg, sizeof(pin_msg), "PIN:%d|NAME:%s", pin, account_name);
            if (send(sock, pin_msg, strlen(pin_msg), 0) < 0) {
                close(sock);
                sleep(2);
                continue;
            }

            ssize_t bytes = read(sock, buffer, sizeof(buffer) - 1);
            if (bytes > 0) {
                buffer[bytes] = '\0';
                trim_newline(buffer);
                if (strncmp(buffer, "VERIFIED:", 9) == 0) {
                    size_t token_len = strlen(buffer + 9);
                    if (token_len > 0 && token_len < sizeof(token)) {
                        memcpy(token, buffer + 9, token_len);
                        token[token_len] = '\0';
                        save_auth_token(token);
                        has_token = 1;
                        state = AGENT_STATE_ACTIVE;
                        printf("Pairing successful!\n");
                    } else {
                        close(sock);
                        sleep(2);
                        continue;
                    }
                } else {
                    close(sock);
                    sleep(2);
                    continue;
                }
            } else {
                close(sock);
                sleep(2);
                continue;
            }
        } else {
            state = AGENT_STATE_AUTHENTICATING;
            char auth_msg[256];
            snprintf(auth_msg, sizeof(auth_msg), "TOKEN:%s", token);
            if (send(sock, auth_msg, strlen(auth_msg), 0) < 0) {
                close(sock);
                sleep(5);
                continue;
            }
            state = AGENT_STATE_ACTIVE;
            printf("Fetch Relay Active. Account: %s\n", account_name);
        }

        while (g_running && state == AGENT_STATE_ACTIVE) {
            memset(buffer, 0, sizeof(buffer));
            ssize_t bytes = read(sock, buffer, sizeof(buffer) - 1);
            if (bytes <= 0) break;
            buffer[bytes] = '\0';
            trim_newline(buffer);

            if (!is_valid_http_url(buffer)) {
                fprintf(stderr, "Rejected invalid download URL.\n");
                continue;
            }

            printf("\nIncoming task: %s\n", buffer);
            char filename[MAX_FILENAME_LEN];
            sanitize_filename(buffer, filename, sizeof(filename));

            CURL *curl = curl_easy_init();
            if (curl) {
                FILE *fp = fopen(filename, "wb");
                if (fp) {
                    curl_easy_setopt(curl, CURLOPT_URL, buffer);
                    curl_easy_setopt(curl, CURLOPT_FOLLOWLOCATION, 1L);
                    curl_easy_setopt(curl, CURLOPT_MAXREDIRS, 5L);
                    curl_easy_setopt(curl, CURLOPT_CONNECTTIMEOUT, 30L);
                    curl_easy_setopt(curl, CURLOPT_TIMEOUT, 300L);
                    curl_easy_setopt(curl, CURLOPT_WRITEFUNCTION, write_chunk_to_disk);
                    curl_easy_setopt(curl, CURLOPT_WRITEDATA, fp);
                    if (curl_easy_perform(curl) == CURLE_OK) {
                        printf("Saved: %s\n", filename);
                        send_desktop_notification(filename);
                    }
                    fclose(fp);
                }
                curl_easy_cleanup(curl);
            }
        }
        close(sock);
        if (g_running) sleep(5);
    }

    state = AGENT_STATE_STOPPING;
    (void)state;
    secure_zero(token, sizeof(token));
    return 0;
}
