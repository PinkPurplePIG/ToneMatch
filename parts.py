"""ToneMatch 4 / automotive segmentation. The RF-DETR model is read from disk."""
import os, time
import numpy as np
import cv2 as cv
import onnxruntime as ort
from device import pick_device
from contours import refine,geometry,trim_pillars,guard_arch
ort.disable_telemetry_events()
cv.setNumThreads(min(6,os.cpu_count() or 4))
cv.ocl.setUseOpenCL(False)
MEAN=np.array([.485,.456,.406],np.float32)
STD=np.array([.229,.224,.225],np.float32)
NAMES=('car','plate','wheel','glass','glass','glass','door','glass','door','glass','door','glass','door')

def expand(rect,W,H,factor):
    x,y,r,b=rect
    w=r-x;h=b-y
    dx=max(6,w*factor);dy=max(6,h*factor)
    return max(0,int(x-dx)),max(0,int(y-dy)),min(W,int(r+dx+1)),min(H,int(b+dy+1))

def region(a,box):
    x,y,r,b=box
    return a[y:b,x:r]

def find_car(out,W,H):
    b,s,m=out
    ids=np.where((s.argmax(1)==0)&(s[:,0]>.21))[0]
    if not len(ids):return None
    # Use the largest confident real vehicle. Penalize reflections below the subject.
    k=max(ids,key=lambda j:float(s[j,0])**2*max(.0001,float(b[j,2]*b[j,3]))**.45*(1-.62*max(0,float(b[j,1])-.56)))
    x,y,w,h=b[k]
    if w<.025 or h<.025:return None
    return (max(0,int((x-w*.5)*W)),max(0,int((y-h*.5)*H)),min(W,int((x+w*.5)*W+1)),min(H,int((y+h*.5)*H+1))),float(s[k,0])

def smooth(x):
    y=np.clip(x,0,1)
    return y*y*(3-2*y)
def probs(out,frame,roi):
    # Pixel-centred aligned logits. Working priors need not exceed network
    # resolution by more than 6x. Final contours use the full RGB image.
    b,s,m=out
    x,y,r,h=frame; a,c,u,v=roi
    H,W=m.shape[1:]
    scale=min(1,1280/max(v-c,u-a))
    win=max(2,round((u-a)*scale));hin=max(2,round((v-c)*scale))
    mx=((np.arange(win,dtype='f')+.5)*(u-a)/win+a-x)*W/(r-x)-.5
    my=((np.arange(hin,dtype='f')+.5)*(v-c)/hin+c-y)*H/(h-y)-.5
    maps=cv.convertMaps(*np.meshgrid(mx,my),cv.CV_16SC2)
    ans={}
    for j,scores in enumerate(s):
        k=int(scores.argmax());p=float(scores[k])
        if p<.18:continue
        name=NAMES[k]
        bx,by,bw,bh=b[j];cx=x+(r-x)*bx;cy=y+(h-y)*by
        if not (a<=cx<u and c<=cy<v):continue
        if name=='car' and name in ans:continue
        if name!='car' and p<.23:continue
        if name=='wheel' and cy<c+.385*(v-c):continue
        if name=='door' and p<.45:continue
        if name=='glass':
            glass='front' if k==3 else 'rear' if k==4 else 'side'
            if glass in ans:np.maximum(ans[glass],m[j],out=ans[glass])
            else:ans[glass]=m[j].copy()
        if name in ans:np.maximum(ans[name],m[j],out=ans[name])
        else:ans[name]=m[j].copy()
    return {name:1/(1+np.exp(-np.clip(cv.remap(logits,*maps,cv.INTER_LINEAR,borderMode=cv.BORDER_REPLICATE),-20,20))) for name,logits in ans.items()}

def fuse(rgb,roi,passes,quality='detail',deep=False):
    a,c,u,v=roi;crop=region(rgb,roi);H,W=crop.shape[:2]
    by={}
    for out,frame,weight in passes:
        for name,z in probs(out,frame,roi).items():
            if name not in by:by[name]=[z*weight,weight]
            else:by[name][0]+=z*weight;by[name][1]+=weight
    if 'car' not in by:return None
    priors={name:pair[0]/pair[1] for name,pair in by.items()}
    by.clear()
    guide=cv.cvtColor(crop,cv.COLOR_RGB2GRAY).astype(np.float32)/255
    cell=max(W,H)/passes[-1][0][2].shape[-1]
    def mask(name):return refine(crop,priors.get(name),name,quality,cell)
    car=mask('car')
    size=cv.countNonZero((car>.45).astype('uint8'))
    if size<W*H*.018:return None
    glass=mask('glass')*car
    trim=trim_pillars(guide,glass,passes,roi,priors)
    wheel=np.minimum(mask('wheel')*car,car-glass)
    plate=mask('plate')
    # Lamp cue only on vehicles with sparse red features.
    rad=max(1,min(18,int(max(W,H)/252)))
    red=crop[:,:,0].astype('f')-np.maximum(crop[:,:,1],crop[:,:,2])
    lamp=smooth((red-22)/35)*car
    if np.count_nonzero(lamp>.42)>.048*size:lamp.fill(0)
    else:
        kernel=cv.getStructuringElement(cv.MORPH_ELLIPSE,(rad*2+1,rad*2+1))
        lamp=cv.morphologyEx(lamp,cv.MORPH_CLOSE,kernel)
    arch=guard_arch(guide,wheel,car)
    paint=np.clip(car-trim-wheel,0,1)*(1-np.maximum(np.maximum(plate,lamp),arch))
    del red,plate,lamp,trim,arch
    shape=geometry(rgb.shape[:2],roi,guide,car,paint,glass,wheel,priors)
    light,side=lighting(guide,paint,car)
    maximum=65535 if deep else 255
    planes=np.zeros((5,*rgb.shape[:2]),dtype='<u2' if deep else 'u1')
    for i,z in enumerate((car,paint,wheel,glass,light)):
        planes[i,c:v,a:u]=np.clip(z*maximum+.5,0,maximum)
    return planes,side,shape

def lighting(Y,paint,car):
    # Differences within horizontal strips reduce confusion between a dark roof
    # and light doors on a two-tone car. No estimate of a 3D light vector.
    H,W=Y.shape;sw=240;sh=max(32,round(sw*H/W))
    S=cv.resize(Y,(sw,sh),interpolation=cv.INTER_AREA)
    M=cv.resize(paint,(sw,sh),interpolation=cv.INTER_AREA)
    P=S[M>.65]
    if P.size<25:return car,'弱'
    def avg(k):return cv.blur(S*M,k)/(cv.blur(M,k)+1e-5)
    fine=avg((13,9)); broad=avg((73,19))
    row=np.sum(S*M,axis=1,keepdims=True)/(M.sum(1,keepdims=True)+1e-5)
    sideScore=((fine-row)*M)
    delta=sideScore[:,120:].sum()/(M[:,120:].sum()+.01)-sideScore[:,:120].sum()/(M[:,:120].sum()+.01)
    side='右侧偏亮' if delta>.053 else '左侧偏亮' if delta<-.053 else '光照较均匀'
    base=cv.resize(.45*broad+.55*row,(W,H),interpolation=cv.INTER_LINEAR)
    sideLight=cv.resize(smooth((fine-row+.012)/.08),(W,H),interpolation=cv.INTER_LINEAR)
    mid,hi=np.quantile(P,[.34,.71])
    bright=smooth((Y-float(mid))/max(.055,float(hi-mid)))
    reflection=smooth((Y-base+.012)/.065)
    intensity=np.maximum(np.maximum(bright,reflection),sideLight)
    # Keep 100% of lit areas, and preserve most of the original shadow modelling.
    result=car*(.66+.34*intensity)
    return result.astype('f'),side

class Parts:
    def __init__(self,path):
        self.path=path
        self.index,self.name=pick_device()
        self.session=None;self.mode='未加载';self.error=''
    def info(self):
        return {'adapter':self.name if self.mode!='CPU' else 'CPU','mode':self.mode,'error':self.error}
    def load(self,cpu=False):
        if self.session is not None and not cpu:return
        opts=ort.SessionOptions()
        opts.execution_mode=ort.ExecutionMode.ORT_SEQUENTIAL
        opts.enable_mem_pattern=False
        opts.inter_op_num_threads=1
        opts.intra_op_num_threads=min(6,os.cpu_count() or 4)
        opts.add_session_config_entry('session.intra_op.allow_spinning','0')
        opts.graph_optimization_level=ort.GraphOptimizationLevel.ORT_ENABLE_EXTENDED
        if not cpu and self.index is not None and 'DmlExecutionProvider' in ort.get_available_providers():
            try:
                self.session=ort.InferenceSession(str(self.path),sess_options=opts,providers=[('DmlExecutionProvider',{'device_id':str(self.index)}),'CPUExecutionProvider'])
                if self.session.get_providers()[0]=='DmlExecutionProvider':
                    self.mode='DirectML';print(self.mode,self.name,flush=True);return
            except Exception as e:self.error=str(e)[:160];print('DirectML:',self.error,flush=True)
        self.session=ort.InferenceSession(str(self.path),sess_options=opts,providers=['CPUExecutionProvider'])
        self.mode='CPU';print('ONNX Runtime CPU',flush=True)
    def predict(self,rgb,flip=False):
        self.load()
        im=cv.resize(rgb,(768,768),interpolation=cv.INTER_AREA if max(rgb.shape[:2])>768 else cv.INTER_LINEAR)
        if flip:im=im[:,::-1]
        data=((im.astype('f')/255-MEAN)/STD).transpose(2,0,1)[None].copy()
        try:b,s,m=self.session.run(None,{'image':data})
        except Exception as e:
            if self.mode=='CPU':raise
            self.error=str(e)[:160];self.load(cpu=True)
            b,s,m=self.session.run(None,{'image':data})
        if self.mode=='DirectML' and 'DmlExecutionProvider' not in self.session.get_providers():
            self.mode='CPU'
            self.error='DirectML 执行中回退，当前使用 CPU。'
        if flip:b[:,0]=1-b[:,0];m=m[:,:,::-1]
        return b,s,m
    def segment(self,rgb,box=None,quality='detail',deep=False):
        start=time.perf_counter()
        H,W=rgb.shape[:2]
        passes=[]
        if box is None:
            first=self.predict(rgb)
            hit=find_car(first,W,H)
            if not hit:return None,{}
            rect,conf=hit;passes.append((first,(0,0,W,H),.34))
        else:
            rect=tuple(round(v*(W if i%2==0 else H)) for i,v in enumerate(box))
            conf=0
        roi=expand(rect,W,H,.10)
        if quality!='fast' or box is not None:
            frame=expand(rect,W,H,.15)
            local=self.predict(region(rgb,frame))
            hit=find_car(local,frame[2]-frame[0],frame[3]-frame[1])
            if hit:
                conf=max(conf,hit[1])
                passes.append((local,frame,1.0))
            if quality=='max':
                frame=expand(rect,W,H,.24)
                other=self.predict(region(rgb,frame),True)
                if find_car(other,frame[2]-frame[0],frame[3]-frame[1]):passes.append((other,frame,.78))
        if not passes:return None,{}
        result=fuse(rgb,roi,passes,quality,deep)
        if result is None:return None,{}
        planes,side,shape=result
        return planes,dict(self.info(),shape=shape,side=side,box=[float(x)/v for x,v in zip(rect,(W,H,W,H))],confidence=conf,passes=len(passes),ms=round((time.perf_counter()-start)*1000))
