"""Create a per-user Windows desktop link on explicit request. No shell or admin required."""
from contextlib import contextmanager
import ctypes as c
from ctypes import wintypes as w
import os
from pathlib import Path
import sys
import tempfile
from uuid import UUID

ROOT = Path(__file__).resolve().parent
DESCRIPTION = 'ToneMatch 4.2.2 · 本地追色与布光'
APP_ID = 'ToneMatch.Desktop.Editor'  # must match the native editor's AppUserModelID
DESKTOP = 'B4BFCC3A-DB2C-424C-B029-7FE99A87C641'
CLSID_LINK = '00021401-0000-0000-C000-000000000046'
IID_LINK_W = '000214F9-0000-0000-C000-000000000046'
IID_FILE = '0000010B-0000-0000-C000-000000000046'
IID_STORE = '886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99'
APP_ID_FORMAT = '9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3'
VT_LPWSTR = 31
PTR = c.c_void_p


class PropertyKey(c.Structure):
    _fields_ = [('fmtid', c.c_ubyte * 16), ('pid', c.c_uint32)]


class StringVariant(c.Structure):
    # PROPVARIANT's string member is at offset 8. Reserve the whole union.
    _fields_ = [('vt', c.c_uint16), ('reserved', c.c_uint16 * 3),
                ('text', w.LPWSTR), ('padding', PTR)]


def guid(value):
    return c.create_string_buffer(UUID(value).bytes_le, 16)


def check(result):
    if result < 0:
        raise OSError('Windows Shell HRESULT 0x%08X' % (result & 0xffffffff))


def call(obj, index, types=(), *values):
    table = c.cast(obj, c.POINTER(c.POINTER(PTR))).contents
    method = c.WINFUNCTYPE(c.c_int32, PTR, *types)(table[index])
    check(method(obj, *values))


def set_identity(link):
    store = PTR()
    call(link, 0, (PTR, c.POINTER(PTR)), guid(IID_STORE), c.byref(store))
    try:
        key = PropertyKey((c.c_ubyte * 16).from_buffer_copy(UUID(APP_ID_FORMAT).bytes_le), 5)
        # This is a borrowed string. SetValue copies it into the link's property store.
        value = StringVariant(vt=VT_LPWSTR, text=APP_ID)
        call(store, 6, (PTR, PTR), c.byref(key), c.byref(value))
        call(store, 7)  # IPropertyStore::Commit
    finally:
        call(store, 2)


class Windows:
    def __init__(self):
        self.ole = c.WinDLL('ole32')
        self.shell = c.WinDLL('shell32')
        self.ole.CoInitializeEx.argtypes = [PTR, w.DWORD]
        self.ole.CoUninitialize.argtypes = []
        self.ole.CoUninitialize.restype = None
        self.ole.CoCreateInstance.argtypes = [PTR, PTR, w.DWORD, PTR, c.POINTER(PTR)]
        self.ole.CoTaskMemFree.argtypes = [PTR]
        self.ole.CoTaskMemFree.restype = None
        self.shell.SHGetKnownFolderPath.argtypes = [PTR, w.DWORD, PTR, c.POINTER(PTR)]
        self.shell.SHChangeNotify.argtypes = [w.LONG, w.UINT, w.LPCWSTR, PTR]
        self.shell.SHChangeNotify.restype = None

    def __enter__(self):
        check(self.ole.CoInitializeEx(None, 2))  # COINIT_APARTMENTTHREADED
        return self

    def __exit__(self, *exc):
        self.ole.CoUninitialize()

    def folder(self, key):
        addr = PTR()
        try:
            check(self.shell.SHGetKnownFolderPath(guid(key), 0, None, c.byref(addr)))
            return Path(c.wstring_at(addr))
        finally:
            self.ole.CoTaskMemFree(addr)

    @contextmanager
    def link(self):
        link, persist = PTR(), PTR()
        check(self.ole.CoCreateInstance(guid(CLSID_LINK), None, 1, guid(IID_LINK_W), c.byref(link)))
        try:
            call(link, 0, (PTR, c.POINTER(PTR)), guid(IID_FILE), c.byref(persist))
            try:
                yield link, persist
            finally:
                call(persist, 2)
        finally:
            call(link, 2)

    def read(self, path):
        with self.link() as (link, persist):
            call(persist, 5, (w.LPCWSTR, w.DWORD), str(path), 0)  # IPersistFile::Load
            buf = c.create_unicode_buffer(32768)
            call(link, 3, (w.LPWSTR, c.c_int, PTR, w.DWORD), buf, len(buf), None, 4)
            target = Path(os.path.expandvars(buf.value))
            call(link, 10, (w.LPWSTR, c.c_int), buf, len(buf))
            args = buf.value
            call(link, 6, (w.LPWSTR, c.c_int), buf, len(buf))
            return target, args, buf.value

    def write(self, path, root):
        with self.link() as (link, persist):
            exe = str(root / 'ToneMatch.exe')
            call(link, 20, (w.LPCWSTR,), exe)
            call(link, 9, (w.LPCWSTR,), str(root))
            call(link, 7, (w.LPCWSTR,), DESCRIPTION)
            call(link, 17, (w.LPCWSTR, c.c_int), exe, 0)  # IShellLinkW::SetIconLocation
            set_identity(link)
            call(persist, 6, (w.LPCWSTR, w.BOOL), str(path), True)

    def notify(self, path, updated):
        # SHCNE_UPDATEITEM or SHCNE_CREATE, SHCNF_PATHW
        self.shell.SHChangeNotify(0x2000 if updated else 2, 5, str(path), None)


def recognized(shell, path, root):
    if path.is_symlink() or not path.is_file():
        return False
    try:
        target, args, description = shell.read(path)
    except OSError:
        return False
    if args or not target.is_absolute():
        return False
    return target.name.lower() == 'tonematch.exe' and target.parent == root and description == DESCRIPTION


def choose(shell, desktop, root):
    for idx in range(1, 101):
        suffix = '' if idx == 1 else f' ({idx})'
        path = desktop / f'ToneMatch 4.2.2{suffix}.lnk'
        if not path.exists() and not path.is_symlink():
            return path, False
        if recognized(shell, path, root):
            return path, True
    raise FileExistsError('桌面上已有太多同名项目')


def install(shell, root):
    if not (root / 'ToneMatch.exe').is_file():
        raise FileNotFoundError('没有找到启动程序，请完整解压')
    desktop = shell.folder(DESKTOP)
    path, updated = choose(shell, desktop, root)
    # Stage on the same volume. On Windows os.rename refuses a name collision.
    with tempfile.TemporaryDirectory(prefix='.tm-link-', dir=desktop) as tmp:
        staged = Path(tmp) / 'ToneMatch.lnk'
        shell.write(staged, root)
        if shell.read(staged)[0] != root / 'ToneMatch.exe':
            raise OSError('快捷方式路径验证失败')
        if updated:
            if not recognized(shell, path, root):
                raise FileExistsError(str(path))
            os.replace(staged, path)
        else:
            os.rename(staged, path)
    shell.notify(path, updated)
    return path


def main():
    try:
        with Windows() as shell:
            path = install(shell, ROOT)
        if path:
            print('桌面快捷方式已更新：' + str(path))
        return 0
    except Exception as exc:
        print('没有更新桌面快捷方式。请检查桌面写入权限后运行 Desktop.cmd。', exc)
        return 1


if __name__ == '__main__':
    sys.exit(main())
