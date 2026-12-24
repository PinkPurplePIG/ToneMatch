"""Local, direct surface-normal inference. x right, y down, z towards camera.

The network predicts xyz and uncertainty together. Never derive geometry from a
single image's brightness gradient. Only allow high-res RGB to guide uncertain
positions of *existing* geometric boundaries when upsampling.
"""
from pathlib import Path
from threading import RLock
import os
import time

import cv2 as cv
import numpy as np
import onnxruntime as ort

from device import pick_device

ort.disable_telemetry_events()
IN_W, IN_H = 704, 384
ASPECT = IN_W / IN_H
MEAN = np.array([.485,.456,.406],dtype=np.float32)
STD = np.array([.229,.224,.225],dtype=np.float32)


def _unit(z):
    # A grazing or backfacing estimate cannot expose the hidden side in one image.
    np.maximum(z[...,2],.012,out=z[...,2])
    z /= np.sqrt(np.einsum('...i,...i->...',z,z))[...,None]
    return z


def _smooth(t):
    x = np.clip(t,0.,1.)
    return x*x*(3.-2.*x)


def _frame(cx,cy,width,height,W,H):
    # Preserve the original aspect, preferring surrounding photographic context.
    # Symmetric padding is needed only when a whole axis is shorter than a window.
    fw = max(32, int(round(max(width,height*ASPECT))))
    fh = max(16, int(round(fw/ASPECT)))
    x = min(max(int(round(cx-fw/2)),min(0,W-fw)),max(0,W-fw))
    y = min(max(int(round(cy-fh/2)),min(0,H-fh)),max(0,H-fh))
    return x,y,x+fw,y+fh


def _project(field,frame,roi,w,h):
    left,top,right,bottom=frame
    x,y,r,b=roi
    xx = (np.arange(w,dtype='f')+.5)*((r-x)/w) + (x-left)
    yy = (np.arange(h,dtype='f')+.5)*((b-y)/h) + (y-top)
    xx /= (right-left)
    yy /= (bottom-top)
    grid = np.meshgrid(xx*IN_W-.5,yy*IN_H-.5)
    res = cv.remap(field,*grid,interpolation=cv.INTER_LINEAR,borderMode=cv.BORDER_REPLICATE)
    return res,xx,yy


def _edge_resolve(rgb,normal):
    """Joint RGB-guided upsampling, stripe boundaries avoided with full-axis filters."""
    h,w = rgb.shape[:2]
    sh,sw = normal.shape[:2]
    # Limit guidance at paint stripes and text. Smooth variance is insufficient
    # on its own; the geometric field must vary in the same neighbourhood.
    guide = cv.cvtColor(rgb,cv.COLOR_RGB2GRAY).astype('f')*(1./255.)
    lo = cv.resize(guide,(sw,sh),interpolation=cv.INTER_AREA)
    rad = int(np.clip(round(max(sw,sh)/270),2,7))
    def filt(z):return cv.boxFilter(z,-1,(rad*2+1,rad*2+1),borderType=cv.BORDER_REFLECT101)
    mean = filt(lo)
    var = np.maximum(0.,filt(lo*lo)-mean*mean)
    out = np.empty((h,w,3),dtype='f')
    for k in range(3):
        val = normal[...,k]
        avg = filt(val)
        slope = (filt(val*lo)-avg*mean)/(var+.0029)
        slope = np.clip(slope,-.75,.75)
        bias = avg-slope*mean
        lin = cv.resize(val,(w,h),interpolation=cv.INTER_CUBIC)
        joint = cv.resize(filt(slope),(w,h))*guide
        joint += cv.resize(filt(bias),(w,h))
        # Cap correction where highlights are narrow and extremely bright.
        out[...,k] = lin + .48*np.clip(joint-lin,-.135,.135)
    return _unit(out)


def _tiles(box,W,H,quality):
    x0,y0,x1,y1=box
    w,h=x1-x0,y1-y0
    # Heavy overlaps including both fenders. Tall images use row pairs.
    n = 2 if quality=='detail' else 3
    if w>=ASPECT*h*.82:
        tw = (.69 if n==2 else .52)*w
        th = tw/ASPECT
        for t in np.linspace(.27 if n==2 else .18,.73 if n==2 else .82,n):
            yield _frame(x0+w*t,y0+h*.455,tw,th,W,H)
    else:
        th = h*(.70 if n==2 else .53)
        tw = th*ASPECT
        for t in np.linspace(.29 if n==2 else .20,.71 if n==2 else .8,n):
            yield _frame(x0+w*.5,y0+h*t,tw,th,W,H)


class Normals:
    def __init__(self,path_to_models_dir):
        self.path=Path(path_to_models_dir)/'normals.onnx'
        self.index,self.device=pick_device()
        self.mode='未加载'
        self.error=''
        self.ms=0
        self.passes=0
        self.quality=''
        self.session=None
        self.lock=RLock()

    def info(self):
        return {'model':'NormalBae','adapter':self.device if self.mode!='CPU' else 'CPU',
                'mode':self.mode,'error':self.error,'input':[IN_W,IN_H],
                'quality':self.quality,'passes':self.passes,'ms':self.ms}

    def load(self,cpu=False):
        if self.session is not None and not cpu:return
        opts=ort.SessionOptions()
        opts.execution_mode=ort.ExecutionMode.ORT_SEQUENTIAL
        opts.inter_op_num_threads=1
        opts.intra_op_num_threads=min(6,os.cpu_count() or 4)
        opts.enable_mem_pattern=False
        opts.add_session_config_entry('session.intra_op.allow_spinning','0')
        opts.graph_optimization_level=ort.GraphOptimizationLevel.ORT_ENABLE_EXTENDED
        self.session=None
        if not cpu and self.index is not None:
            if 'DmlExecutionProvider' in ort.get_available_providers():
                try:
                    providers=[('DmlExecutionProvider',{'device_id':str(self.index)}),'CPUExecutionProvider']
                    self.session=ort.InferenceSession(str(self.path),sess_options=opts,providers=providers)
                    if self.session.get_providers()[0]=='DmlExecutionProvider':
                        self.mode='DirectML'
                        return
                    self.error='DirectML 会话不可用，已切换至 CPU。'
                except Exception as e:self.error=str(e)[:170]
                self.session=None
            else:self.error='未找到 DirectML 执行提供程序，使用 CPU。'
        self.session=ort.InferenceSession(str(self.path),sess_options=opts,providers=['CPUExecutionProvider'])
        self.mode='CPU'

    def _predict(self,img,rect,flip=False):
        x,y,r,b=rect;H,W=img.shape[:2]
        crop=img[max(0,y):min(b,H),max(0,x):min(r,W)]
        if x<0 or y<0 or r>W or b>H:
            crop=cv.copyMakeBorder(crop,max(-y,0),max(b-H,0),max(-x,0),max(r-W,0),cv.BORDER_REPLICATE)
        interp=cv.INTER_AREA if r-x>IN_W else cv.INTER_CUBIC
        a=cv.resize(crop,(IN_W,IN_H),interpolation=interp)
        if flip:a=a[:,::-1]
        data=((a.astype('f')*(1./255.)-MEAN)/STD).transpose(2,0,1)[None].copy()
        def run():
            z = self.session.run(['normal'],{'image':data})[0]
            # ONNX Runtime can transparently recreate the session after an EP
            # failure. Report the effective provider rather than the requested one.
            if self.mode=='DirectML' and 'DmlExecutionProvider' not in self.session.get_providers():
                self.mode='CPU'
                self.error='DirectML 执行中回退，当前使用 CPU。'
            if z.shape!=(1,4,IN_H,IN_W) or not np.isfinite(z).all() or np.abs(z[0,:3]).max()<.1:
                raise FloatingPointError('法线推理结果异常。')
            return z[0].transpose(1,2,0).copy()
        try:n=run()
        except Exception as e:
            if self.mode=='CPU':raise
            self.error=str(e)[:170]
            self.load(cpu=True)
            n=run()
        self.passes+=1
        # Bae / ScanNet convention has +X left, +Y up, +Z towards the camera.
        if flip:n=n[:,::-1].copy()
        else:n[...,0]*=-1
        n[...,1]*=-1
        _unit(n[...,:3])
        return n

    def estimate(self,rgb,box=None,quality='detail'):
        """Return float32 Hcrop x Wcrop x 3 unit vectors and full-image pixel ROI."""
        with self.lock:
            return self._estimate(rgb,box,quality)

    def _estimate(self,rgb,box,quality):
        if quality not in ('fast','detail','max'):raise ValueError('法线精度无效')
        if rgb.ndim!=3 or rgb.shape[2]!=3 or rgb.dtype!=np.uint8:raise ValueError('法线模型需要 RGB8 输入')
        H,W=rgb.shape[:2]
        if min(H,W)<16:raise ValueError('图片尺寸太小')
        a,c,u,v=box if box is not None else (0,0,1,1)
        if not(0<=a<u<=1 and 0<=c<v<=1):raise ValueError('法线取景框无效')
        t0=time.perf_counter()
        self.quality=quality;self.passes=0;self.ms=0
        self.load()
        a,c,u,v=a*W,c*H,u*W,v*H
        w0,h0=max(u-a,12.),max(v-c,12.)
        roi=[max(0,int(a-w0*.075)),max(0,int(c-h0*.09)),min(W,int(u+w0*.075)+1),min(H,int(v+h0*.09)+1)]
        x,y,r,b=roi
        f=min(1.,{'fast':704,'detail':1190,'max':1720}[quality]/max(b-y,r-x))
        w,h=max(2,round((r-x)*f)),max(2,round((b-y)*f))
        frame=_frame((x+r)*.5,(y+b)*.5,r-x,b-y,W,H)
        base,_,_=_project(self._predict(rgb,frame),frame,roi,w,h)
        if quality=='max':
            second=_frame((x+r)*.5,(y+b)*.5,(r-x)*1.09,(b-y)*1.09,W,H)
            alt,_,_=_project(self._predict(rgb,second,True),second,roi,w,h)
            ratio=np.clip(alt[...,3]/(alt[...,3]+base[...,3]+1e-3),.28,.64)
            base[...,:3]+=(alt[...,:3]-base[...,:3])*ratio[...,None]
            del alt,ratio
        z=_unit(base[...,:3].copy())
        del base
        if quality!='fast':
            accum=np.zeros_like(z)
            weights=np.zeros((h,w),dtype='f')
            for tile in dict.fromkeys(_tiles((a,c,u,v),W,H,quality)):
                result=self._predict(rgb,tile)
                fine,xx,yy=_project(result,tile,roi,w,h)
                def window(t):return _smooth((np.minimum(t,1.-t)-.015)/.17)
                conf=window(yy)[:,None]*window(xx)[None,:]
                conf*=.26+.74*_smooth(fine[...,3]/6.)
                patch=_unit(fine[...,:3])
                dot=np.einsum('...i,...i->...',patch,z)
                conf*=_smooth((dot-.36)/.55)
                # Local crop orientation can be biased by apparent viewing angle.
                # Remove low frequencies of the *difference*, not the base normal.
                d=patch-z
                rr=max(4,round(min(h,w)*.024))
                k=(rr*2+1,rr*2+1)
                low=cv.blur(cv.blur(d,k),k)
                d-=.88*low
                # Mix only bounded, mutually trusted changes in the tangent plane.
                d-=np.einsum('...i,...i->...',d,z)[...,None]*z
                d*=np.minimum(1.,.265/np.sqrt(1.e-8+np.einsum('...i,...i->...',d,d)))[...,None]
                accum+=conf[...,None]*d
                weights+=conf
                del result,fine,patch,d,conf,dot,low
            z+=accum*(.83/np.maximum(1.,weights))[...,None]
            del accum,weights
            _unit(z)
        z=_edge_resolve(rgb[y:b,x:r],z)
        self.ms=round((time.perf_counter()-t0)*1000)
        return z,roi
