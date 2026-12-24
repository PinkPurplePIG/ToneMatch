/* Shared Windows helpers. Use the module location rather than the caller's CWD. */
#ifndef TM_COMMON_H
#define TM_COMMON_H
#define WIN32_LEAN_AND_MEAN
#ifndef _WIN32_WINNT
#define _WIN32_WINNT 0x0A00
#endif
#include <windows.h>
#include <bcrypt.h>
#define CAPTION L"ToneMatch 4.2.2   ·   官方版永久免费"
#define TM_CHECK_NOTICE L"未能验证程序文件，可能是解压不完整或混用了不同版本。\r\n" \
    L"请将完整安装包重新解压到一个新文件夹后再启动。\r\n\r\n" \
    L"ToneMatch 官方版永久免费，无需购买激活码。"
#ifdef _WIN32
#include <shellapi.h>
#define wcslen(s) ((size_t)lstrlenW(s))
#define wcscmp(a,b) lstrcmpW(a,b)
static wchar_t *tm_rchr(wchar_t *s, wchar_t c) {
    wchar_t *last = NULL;
    for (; *s; ++s) if (*s == c) last = s;
    return last;
}
#define wcschr(s,c) tm_rchr((wchar_t *)(s),(c))
static void tm_copy(wchar_t *d, const wchar_t *s, size_t count) {
    while (count--) *d++ = *s++;
}
static int wmain(int argc, wchar_t **argv);
__declspec(noreturn) void wWinMainCRTStartup(void) {
    int argc = 0;
    wchar_t **argv = CommandLineToArgvW(GetCommandLineW(), &argc);
    if (!argv) ExitProcess(1);
    int code = wmain(argc, argv);
    LocalFree(argv);
    ExitProcess((UINT)code);
}
static void write_error(const wchar_t *message) {
    HANDLE err = GetStdHandle(STD_ERROR_HANDLE);
    DWORD done = 0;
    if (!WriteConsoleW(err, message, (DWORD)wcslen(message), &done, NULL)) {
        static char text[1024];
        int bytes = WideCharToMultiByte(CP_UTF8,0,message,-1,text,sizeof(text),NULL,NULL);
        if (bytes > 0) WriteFile(err,text,(DWORD)bytes - 1,&done,NULL);
    }
    WriteFile(err,"\r\n",2,&done,NULL);
}
#else
#define tm_copy wmemcpy
#define tm_rchr wcsrchr
#include <wchar.h>
#include <stdio.h>
static void write_error(const wchar_t *message) {fwprintf(stderr,L"%ls\n",message);}
#endif

enum { TM_MAX = 32768 };

static int append(wchar_t *buf, const wchar_t *suffix) {
    size_t len = wcslen(buf);
    size_t n = wcslen(suffix);
    if (n >= TM_MAX - len) return 0;
    tm_copy(buf + len, suffix, n + 1);
    return 1;
}

static int locate(wchar_t *folder) {
    DWORD n = GetModuleFileNameW(NULL, folder, TM_MAX);
    if (!n || n >= TM_MAX) return 0;
    wchar_t *last = tm_rchr(folder, L'\\');
    if (!last) return 0;
    last[1] = L'\0';  /* Keep the separator, including for a drive root. */
    return 1;
}

static int sibling(wchar_t *out, const wchar_t *folder, const wchar_t *file) {
    out[0] = L'\0';
    if (!append(out, folder) || !append(out, file)) return 0;
    DWORD attrs = GetFileAttributesW(out);
    return attrs != INVALID_FILE_ATTRIBUTES && !(attrs & FILE_ATTRIBUTE_DIRECTORY);
}

/* Only the staged application files listed at build time are read. */
struct tm_pin { const wchar_t *name; BYTE digest[32]; };
#include <tm_integrity.h>

static int tm_verify_file(BCRYPT_ALG_HANDLE algorithm, const wchar_t *folder,
                          const struct tm_pin *pin) {
    static wchar_t path[TM_MAX];
    static BYTE block[65536];
    BYTE digest[32];
    BCRYPT_HASH_HANDLE hash = NULL;
    int valid = 0;
    if (!sibling(path, folder, pin->name)) return 0;
    HANDLE file = CreateFileW(path, GENERIC_READ, FILE_SHARE_READ, NULL, OPEN_EXISTING,
                              FILE_FLAG_SEQUENTIAL_SCAN, NULL);
    if (file == INVALID_HANDLE_VALUE) return 0;
    if (BCryptCreateHash(algorithm, &hash, NULL, 0, NULL, 0, 0) < 0) goto done;
    for (;;) {
        DWORD count;
        if (!ReadFile(file, block, sizeof(block), &count, NULL)) goto done;
        if (!count) break;
        if (BCryptHashData(hash, block, count, 0) < 0) goto done;
    }
    if (BCryptFinishHash(hash, digest, sizeof(digest), 0) < 0) goto done;
    for (size_t i = 0; i < sizeof(digest); ++i)
        if (digest[i] != pin->digest[i]) goto done;
    valid = 1;
done:
    if (hash) BCryptDestroyHash(hash);
    CloseHandle(file);
    return valid;
}

static int tm_verify(const wchar_t *folder) {
    BCRYPT_ALG_HANDLE algorithm = NULL;
    if (BCryptOpenAlgorithmProvider(&algorithm, BCRYPT_SHA256_ALGORITHM, NULL, 0) < 0)
        return 0;
    int valid = 1;
    for (size_t i = 0; i < sizeof(tm_pins) / sizeof(tm_pins[0]); ++i) {
        if (!tm_verify_file(algorithm, folder, &tm_pins[i])) {
            valid = 0;
            break;
        }
    }
    BCryptCloseAlgorithmProvider(algorithm, 0);
    return valid;
}
#endif
