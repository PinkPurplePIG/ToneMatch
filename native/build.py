"""Build the Windows desktop app and its Python host. Requires Zig 0.14.1 only when packaging."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from version import version_info, icon_resources
import hashlib, zipfile

HERE = Path(__file__).resolve().parent


def integrity_header(files):
    pins = []
    for filename, digest in files.items():
        path = filename.replace('/', '\\\\')
        pins.append('    {L"%s", {%s}},' % (path, ','.join(map(str, digest))))
    return 'static const struct tm_pin tm_pins[] = {\n' + '\n'.join(pins) + '\n};\n'


def build(output, zig, sdk):
    # Zig 0.14.1 from the official binary archive or the ziglang package.
    headers = zig.parent / 'lib/libc/include/any-windows-any'
    if not (headers / 'windows.h').is_file():
        raise SystemExit('Point --zig to the real Zig 0.14.1 executable next to lib/.')
    with TemporaryDirectory() as tmp:
        if hashlib.sha256(sdk.read_bytes()).hexdigest() != '2f6be3a10a1a8d6d1fde986af4131dab344f8181fffe75590824e0f4b037ed73':
            raise SystemExit('Expected the original Microsoft.Web.WebView2 1.0.3719.77 NuGet package.')
        from version import seal_credit
        credit_key = seal_credit(output / 'editor.html')
        (output / 'runtime').mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(sdk) as z:
            (Path(tmp)/'WebView2.h').write_bytes(z.read('build/native/include/WebView2.h'))
            (output/'runtime/WebView2Loader.dll').write_bytes(z.read('build/native/x64/WebView2Loader.dll'))
        # Use the final staged bytes, including their line endings. Build the
        # console host first so its complete PE resources are pinned as well.
        pins = {name: hashlib.sha256((output / name).read_bytes()).digest()
                for name in ('editor.html', 'start.py', 'LICENSE')}
        for source, name in [('tmhost.c', 'runtime/tmhost.exe'),
                             ('launcher.c', 'ToneMatch.exe')]:
            target = output / name
            target.parent.mkdir(parents=True, exist_ok=True)
            res = Path(tmp) / (target.stem + '.res')
            app = target.stem == 'ToneMatch'
            if app:
                pins['runtime/tmhost.exe'] = hashlib.sha256((output / 'runtime/tmhost.exe').read_bytes()).digest()
            (Path(tmp) / 'tm_integrity.h').write_text(integrity_header(pins), encoding='ascii')
            rc = version_info(target.stem, credit_key)
            if app:
                icon = output / 'brand/ToneMatch.ico'
                if not icon.is_file():
                    icon = HERE.parent / 'brand/ToneMatch.ico'
                rc += icon_resources(icon.read_bytes())
            res.write_bytes(rc)
            cmd = [str(zig), 'cc', '-target', 'x86_64-windows-gnu',
                   '-fno-stack-protector', '-nostdlib', '-Os', '-s',
                   '-Wl,--subsystem,'+('windows' if app else 'console'), '-I', tmp, '-I', str(HERE), '-Wall', '-Wextra',
                   '-isystem', str(headers), source, str(res), '-o', str(target),
                   '-lkernel32', '-luser32', '-lshell32', '-lole32', '-lgdi32', '-ldwmapi', '-lbcrypt']
            subprocess.run(cmd, cwd=HERE, check=True)
            print(target, flush=True)
        for filename, expected in pins.items():
            if hashlib.sha256((output / filename).read_bytes()).digest() != expected:
                raise RuntimeError(f'{filename} changed during the native build.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path, help='Windows application directory')
    parser.add_argument('--zig', default=os.getenv('ZIG', 'zig'), help='Zig 0.14.1 executable')
    parser.add_argument('--sdk', type=Path, required=True, help='Path to Microsoft.Web.WebView2.1.0.3719.77.nupkg')
    args = parser.parse_args()
    zig = shutil.which(args.zig)
    if not zig:
        parser.error('Add Zig 0.14.1 to PATH or pass --zig PATH.')
    build(args.output.resolve(), Path(zig).resolve(), args.sdk.resolve())
