"""Offline loopback only. Never serve arbitrary paths or persist submitted pixels."""
import local_only  # activate the in-process network guard
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Lock, Thread
import json, os, sys, secrets, subprocess, time, webbrowser, zlib

ROOT = Path(__file__).resolve().parent
os.chdir(ROOT)
os.environ.setdefault("OPENCV_IO_ENABLE_OPENEXR","0")
os.environ["OPENCV_LOG_LEVEL"]="ERROR"
import numpy as np
from parts import Parts
from normals import Normals
TOKEN=secrets.token_hex(24)
LOCK=Lock()
driver=None
normals=None

def credit_key():
    """Use the two installed PE files as local data, without running extra code."""
    if os.name != 'nt':
        return b''
    import ctypes as c
    import hashlib
    import hmac
    try:
        kernel = c.WinDLL('kernel32.dll', use_last_error=True)
        ptr = c.c_void_p
        kernel.FindResourceW.argtypes, kernel.FindResourceW.restype = [ptr, ptr, ptr], ptr
        kernel.SizeofResource.argtypes, kernel.SizeofResource.restype = [ptr, ptr], c.c_uint32
        kernel.LoadResource.argtypes, kernel.LoadResource.restype = [ptr, ptr], ptr
        kernel.LockResource.argtypes, kernel.LockResource.restype = [ptr], ptr
        kernel.LoadLibraryExW.argtypes, kernel.LoadLibraryExW.restype = [c.c_wchar_p, ptr, c.c_uint32], ptr
        kernel.FreeLibrary.argtypes, kernel.FreeLibrary.restype = [ptr], c.c_int

        def resource(module, number, size):
            res = kernel.FindResourceW(module, number, 10)
            if not res or kernel.SizeofResource(module, res) != size:
                raise ValueError('Missing credit resource')
            buf = kernel.LoadResource(module, res)
            addr = kernel.LockResource(buf) if buf else None
            if not addr:
                raise ValueError('Invalid credit resource')
            return c.string_at(addr, size)

        host = resource(None, 422, 64)
        # LOAD_LIBRARY_AS_DATAFILE | LOAD_LIBRARY_AS_IMAGE_RESOURCE
        app = kernel.LoadLibraryExW(str(ROOT / 'ToneMatch.exe'), None, 0x02 | 0x20)
        if not app:
            return b''
        try:
            second = resource(app, 423, 32)
        finally:
            kernel.FreeLibrary(app)
        binding = b''.join(hashlib.sha256((ROOT / f).read_bytes()).digest()
                           for f in ('start.py', 'LICENSE'))
        third = hmac.new(host[32:], binding, hashlib.sha256).digest()
        return (host[:32] + second + third).hex().encode('ascii')
    except (OSError, AttributeError, ValueError):
        return b''


class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args): pass
    def respond(self,status,data,ctype='application/json; charset=utf-8'):
        if isinstance(data,dict):data=json.dumps(data,ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type",ctype)
        self.send_header("Cache-Control","no-store")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("X-Frame-Options","DENY")
        self.send_header("Cross-Origin-Resource-Policy","same-origin")
        self.send_header("Referrer-Policy","no-referrer")
        self.send_header("Content-Length",str(len(data)))
        self.end_headers()
        try:self.wfile.write(data)
        except (BrokenPipeError,ConnectionError):pass
    def local(self):
        return self.headers.get('Host')==self.server.host
    def do_GET(self):
        if not self.local():return self.respond(403,{})
        if self.path in ('/favicon.ico','/brand/ToneMatch.ico'):
            icon=ROOT/'brand'/'ToneMatch.ico'
            if not icon.is_file():return self.respond(204,b'')
            return self.respond(200,icon.read_bytes(),'image/x-icon')
        if self.path=='/':
            page=(ROOT/'editor.html').read_bytes().replace(b'__AI_SECRET__',TOKEN.encode())
            page=page.replace(b'__HAS_NORMALS__',b'yes' if normals.path.is_file() else b'no')
            key = credit_key() if b'const tmCreditPayload = {"sealed":' in page else b''
            page = page.replace(b'__TM_CREDIT_KEY__', key)
            return self.respond(200,page,'text/html; charset=utf-8')
        if self.path=='/info' and self.headers.get('X-ToneMatch')==TOKEN:
            return self.respond(200,dict(driver.info(),normal=normals.info(),hasNormals=normals.path.is_file()))
        return self.respond(404,{})
    def do_POST(self):
        if not self.local() or self.headers.get('Origin')!='http://'+self.server.host or self.headers.get('X-ToneMatch')!=TOKEN:
            return self.respond(403,{})
        if self.path not in ('/segment','/normals'):return self.respond(404,{})
        if self.path=='/normals' and not normals.path.is_file():
            return self.respond(409,{'error':'此版本可导入相机空间法线 PNG，未安装可选法线模型。'})
        try:
            w,h=int(self.headers['X-Width']),int(self.headers['X-Height'])
            n=int(self.headers['Content-Length'])
            if min(w,h)<16 or max(w,h)>8192 or w*h>36000000 or n!=3*w*h:
                raise ValueError('分割输入尺寸不符')
            box=json.loads(self.headers.get('X-Box','null'))
            if box is not None:
                if len(box)!=4 or not all(isinstance(v,(float,int)) and 0<=v<=1 for v in box) or box[2]<=box[0] or box[3]<=box[1]:
                    raise ValueError('无效的取景框')
            quality=self.headers.get('X-Mode','detail')
            if quality not in ('fast','detail','max'):raise ValueError('未知精度')
        except Exception as exc:return self.respond(400,{'error':str(exc)})
        try:
            with LOCK:
                buf=self.rfile.read(n)
                if len(buf)!=n:raise ValueError("图像数据不完整")
                rgb=np.frombuffer(buf,dtype=np.uint8).reshape(h,w,3)
                if self.path=='/normals':
                    vec,rect=normals.estimate(rgb,box or [0,0,1,1],quality)
                    x0,y0,x1,y1=map(int,rect)
                    if not (0<=x0<x1<=w and 0<=y0<y1<=h and vec.ndim==3 and vec.shape[2]==3 and np.isfinite(vec).all()): raise ValueError('法线结果无效')
                    meta=dict(normals.info(),width=int(vec.shape[1]),height=int(vec.shape[0]),rect=[x0/w,y0/h,x1/w,y1/h])
                    packed=np.ascontiguousarray(np.clip(vec*32767.5+32768,0,65535),dtype='<u2')
                    raw=json.dumps(meta,ensure_ascii=False,separators=(',',':')).encode()+b'\n'+zlib.compress(memoryview(packed),1)
                    return self.respond(200,raw,'application/octet-stream')
                planes,meta=driver.segment(rgb,box,quality,deep=True)
                if self.headers.get('X-Materials')=='1':
                    from materials42 import refine
                    planes,meta=refine(rgb,planes,dict(driver.info(),**{k:v for k,v in meta.items()}),box is not None)
                meta=dict(meta,bits=16)
                if planes is None:return self.respond(422,{'error':'没有可靠识别到车。用「框定车」框住完整车身后再试。'})
                raw=json.dumps(meta,ensure_ascii=False,separators=(',',':')).encode()+b'\n'
                raw+=zlib.compress(memoryview(planes),1)
            self.respond(200,raw,'application/octet-stream')
        except Exception as exc:
            print(self.path, str(exc)[:320],flush=True)
            if self.path=='/normals':return self.respond(500,{'error':'法线推理失败，请运行 Check.cmd 或用 CPU.cmd 重试。'})
            self.respond(500,{'error':'本机分割失败。请检查启动窗口，或尝试 CPU 启动。'+str(exc)[:120]})
def window(url):
    if os.name=='nt':
        for root in ['ProgramFiles(x86)','ProgramFiles','LOCALAPPDATA']:
            for tail in ['Microsoft/Edge/Application/msedge.exe','Google/Chrome/Application/chrome.exe']:
                prog=Path(os.environ.get(root,'C:/'))/tail
                if prog.is_file():
                    try:
                        subprocess.Popen([str(prog),'--app='+url,'--start-maximized','--disable-background-networking','--disable-sync','--disable-extensions'])
                        return
                    except OSError:pass
    webbrowser.open(url)
def run():
    global driver,normals
    if os.name=="nt":
        try:
            import ctypes
            ctypes.windll.kernel32.SetConsoleTitleW("ToneMatch 4.2.2  |  Local AI")
        except OSError:pass
    if not (ROOT/'models'/'parts.onnx').is_file():
        raise SystemExit('Missing models/parts.onnx. Use the Windows build from Releases.')
    normals=Normals(ROOT/'models')
    driver=Parts(ROOT/'models'/'parts.onnx')
    srv=ThreadingHTTPServer(('127.0.0.1',0),Handler)
    srv.host='127.0.0.1:'+str(srv.server_port)
    url='http://'+srv.host+'/'
    if '--desktop' in sys.argv:
        print('TM_PORT=' + str(srv.server_port),flush=True)
    print('ToneMatch 4.2.2   |   Local AI   |   '+url,flush=True)
    if not normals.path.is_file():
        print('车漆与轮毂自动分区已启用。可从布光菜单导入法线 PNG。',flush=True)
    print('启动后请保留本窗口。关闭此窗口或按 Ctrl+C 可停止服务。\n模型首次分区时加载。',flush=True)
    if '--no-browser' not in sys.argv:
        Thread(target=window,args=(url,),daemon=True).start()
    try:srv.serve_forever()
    except KeyboardInterrupt:pass
    finally:srv.server_close()
if __name__=='__main__':run()
