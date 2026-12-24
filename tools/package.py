"""Build ToneMatch from named files only. Python 3.12 and Zig 0.14.1."""
import argparse
from pathlib import Path, PurePosixPath
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
CODE = """start.py local_only.py device.py parts.py normals.py contours.py
materials42.py closewheel.py check_ai.py check_win.py shortcut.py editor.html
Check.cmd Start.cmd CPU.cmd Desktop.cmd Browser.cmd brand/ToneMatch.ico
native/webview2/LICENSE.txt native/webview2/NOTICE.txt README.txt LICENSE THIRD_PARTY_RUNTIME.md
runtime-sources.json requirements-win.txt models/NOTICE.txt models/Apache-2.0.txt""".split()
NOTICE = ['models/normal-NOTICE.txt', 'models/normal-MIT.txt']
SOURCE = [name for name in CODE if name != 'brand/ToneMatch.ico'] + NOTICE + """.gitignore README.md docs/BUILD.md native/build.py
brand/compile-icon.cjs native/EventToken.h
native/common.h native/launcher.c native/tmhost.c native/version.py
tools/package.py tools/runtime.sha256""".split()
PARTS = '7d4c950d9f4dcbe567344c15b92e4bdb28beb7d7bccd2f2235486bc567cfad24'
NORMALS = '7083bdb4eb860dec32e9c85185744784de5fbefea62e7000940307cdd8b22108'


def sha(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def copy_named(root, name, dest, expected=None):
    rel = PurePosixPath(name)
    if rel.is_absolute() or '..' in rel.parts or ':' in name or chr(92) in name:
        raise ValueError('Unsafe relative path: ' + name)
    src = root / rel
    if not src.is_file() or src.is_symlink() or not src.resolve().is_relative_to(root):
        raise ValueError('Missing file or link: ' + name)
    out = dest / rel
    out.parent.mkdir(exist_ok=True, parents=True)
    with src.open('rb') as f, out.open('xb') as target:
        shutil.copyfileobj(f, target, 1024 * 1024)
    if expected and sha(out) != expected:
        raise ValueError('Hash mismatch: ' + name)


def runtime_files():
    lines = (ROOT / 'tools/runtime.sha256').read_text(encoding='utf-8').splitlines()
    if len(lines) != 1311:
        raise ValueError('Runtime manifest is incomplete')
    for line in lines:
        digest, name = line.split('  ', 1)
        yield 'runtime/' + name, digest


def windows(base, dest, full, zig, sdk):
    for name in CODE + (NOTICE if full else []):
        if name == 'brand/ToneMatch.ico':
            artwork = ROOT if (ROOT / name).is_file() else base
            copy_named(artwork, name, dest, '31b003c8ed0334d9b94c660e73ad7f05e051bb506f8d9aa7a5ee5c7d7256bdef')
        else:
            copy_named(ROOT, name, dest)
    copy_named(base, 'models/parts.onnx', dest, PARTS)
    if full:
        copy_named(base, 'models/normals.onnx', dest, NORMALS)
    for name, digest in runtime_files():
        copy_named(base, name, dest, digest)
    msg = ('本地双模型包，含自动法线估计。仅供本机使用，请勿公开上传。' if full else
           'Windows 公开包，含本地车辆分割、曲线布光和玻璃渐变。可手动导入法线。')
    (dest / 'EDITION.txt').write_text('ToneMatch 4.2.2   /   '+msg+'\n官方版永久免费。请在帮助中的「作者与下载」核对官方下载地址。\n', encoding='utf-8-sig')
    subprocess.run([sys.executable, '-B', str(ROOT/'native/build.py'), str(dest),
                    '--zig', zig, '--sdk', str(sdk)], check=True)
    names = set(CODE + ['EDITION.txt', 'ToneMatch.exe', 'runtime/WebView2Loader.dll', 'runtime/tmhost.exe', 'models/parts.onnx'])
    names.update(name for name, _ in runtime_files())
    if full:
        names.update(NOTICE + ['models/normals.onnx'])
    return names


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output', type=Path, required=True, help='Output ZIP (must not exist)')
    p.add_argument('--base', type=Path, help='Extracted Windows release folder')
    p.add_argument('--sdk', type=Path, help='Original WebView2 1.0.3719.77 SDK .nupkg')
    p.add_argument('--zig', default=os.getenv('ZIG', 'zig'))
    mode = p.add_mutually_exclusive_group()
    mode.add_argument('--source', action='store_true')
    mode.add_argument('--full', action='store_true', help='Private local distribution only')
    args = p.parse_args()
    if not args.source and (not args.base or not args.sdk):
        p.error('--base and --sdk are required for a Windows distribution')
    output = args.output.resolve()
    if output.exists() or output.suffix.lower() != '.zip':
        p.error('Select a new .zip file')
    output.parent.mkdir(exist_ok=True, parents=True)
    label = 'ToneMatch-4.2.2' + ('-Source-Clean' if args.source else '-Full' if args.full else '')
    with tempfile.TemporaryDirectory(dir=output.parent) as temp:
        dest = Path(temp) / label
        if args.source:
            names = set(SOURCE)
            for name in sorted(names):
                copy_named(ROOT, name, dest)
        else:
            names = windows(args.base.resolve(), dest, args.full, args.zig, args.sdk.resolve())
        page = (dest/'editor.html').read_text(encoding='utf-8').lower()
        if any(x in page for x in ('data:'+'image/', 'base64'+',', '<'+'img ', 'const '+'demo=')):
            raise ValueError('Embedded image or example detected')
        sealed = 'const tmcreditpayload = {"sealed":' in page
        dev = 'const tmcreditpayload = {"sourceseal":' in page
        if dev != args.source or sealed == dev or page.count('const tmcreditpayload = ') != 1:
            raise ValueError('Wrong attribution format for this target')
        partial = Path(temp) / 'build.zip'
        with zipfile.ZipFile(partial, 'x', zipfile.ZIP_DEFLATED, compresslevel=3) as z:
            for name in sorted(names):
                z.write(dest/name, label+'/'+name)
        with zipfile.ZipFile(partial) as z:
            if z.testzip() is not None or len(z.infolist()) != len(names):
                raise ValueError('Corrupted ZIP')
        with partial.open('rb') as src, output.open('xb') as target:
            shutil.copyfileobj(src, target, 1024*1024)
    print(sha(output), output.name)


if __name__ == '__main__':
    main()
