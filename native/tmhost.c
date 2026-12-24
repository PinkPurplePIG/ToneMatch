/* A console entry point for the app-local, unmodified Python 3.12 runtime.
   Py_Main and its Unicode argv are part of the public CPython C API. */
#include "common.h"


typedef int (__cdecl *PythonMain)(int, wchar_t **);

static int wmain(int argc, wchar_t **argv) {
    static wchar_t folder[TM_MAX], path[TM_MAX], root[TM_MAX];
    /* Browser.cmd starts this host directly. Derive the application root
       from runtime\tmhost.exe even when invoked from another directory. */
    if (!locate(folder) || !append(root, folder)) {
        write_error(TM_CHECK_NOTICE);
        return 5;
    }
    root[wcslen(root) - 1] = 0;
    wchar_t *last = tm_rchr(root, L'\\');
    if (last) last[1] = 0;
    if (!last || !tm_verify(root) || !SetCurrentDirectoryW(root)) {
        write_error(TM_CHECK_NOTICE);
        return 5;
    }
    if (!sibling(path, folder, L"python312._pth") ||
        !sibling(path, folder, L"python312.dll")) {
        write_error(L"Missing local Python runtime or python312._pth. Extract the full archive.");
        return 2;
    }
    HMODULE lib = LoadLibraryExW(path, NULL,
        LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_SYSTEM32);
    if (!lib) {
        write_error(L"Cannot load python312.dll. Check the runtime and x64 Windows dependencies.");
        return 3;
    }
    PythonMain run = (PythonMain)(void *)GetProcAddress(lib, "Py_Main");
    if (!run) {
        write_error(L"The supplied python312.dll does not export Py_Main.");
        return 4;
    }
    /* Keep the runtime loaded through process exit, including native module cleanup. */
    return run(argc, argv);
}
