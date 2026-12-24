"""High-precision fallback for a *large* partially visible rim.
Geometric evidence: an enclosed center ellipse, a dark outer rim boundary,
a repeating bright/dark structure in between and support from a metal band.
Input in RGB, output is a matte for grading the rim surface, not the tire.
"""
import cv2 as cv
import numpy as np

def _smooth(v):
    a=np.clip(v,0.,1.)
    return a*a*(3.-2.*a)

def _hubs(g):
    h,w=g.shape
    size=min(w,h)
    hits=[]
    for edge in (cv.Canny(cv.GaussianBlur(g,(5,5),.95),32,70),cv.Canny(g,28,82)):
        contours,_=cv.findContours(edge,cv.RETR_LIST,cv.CHAIN_APPROX_NONE)
        for c in contours:
            if len(c)<max(18,size*.13):continue
            (x,y),(a,b),deg=cv.fitEllipse(c)
            if not (.026*size<a<=b<.36*size and a>.34*b and 0<x<w and 0<y<h):continue
            angle=np.radians(deg)
            co,si=np.cos(angle),np.sin(angle)
            p=c.reshape(-1,2)
            dx,dy=p[:,0]-x,p[:,1]-y
            u=2*(co*dx+si*dy)/a;v=2*(-si*dx+co*dy)/b
            err=np.abs(np.hypot(u,v)-1).mean()
            if not err<.056:continue
            coverage=np.unique(np.floor(np.arctan2(v,u)*(36/np.pi))).size/72
            if coverage<.84:continue
            hits.append((float(err+.08*(1-coverage)),x,y,a*.5,b*.5,deg))
    centers=[]
    for hit in sorted(hits):
        _,x,y,a,b,_=hit
        if any(np.hypot(x-i,y-j)<.16*a and abs(a-r)<.17*a for _,i,j,r,_,_ in centers):continue
        centers.append(hit)
        if len(centers)==10:break
    return centers

def _sample(rgb,el,radii,n=192):
    x,y,a,b,deg=el
    angle=np.radians(deg);cs,sn=np.cos(angle),np.sin(angle)
    t=(2*np.pi/n)*np.arange(n,dtype=np.float32)[:,None]
    u,v=np.cos(t)*a,np.sin(t)*b
    rx=np.asarray(x+(cs*u-sn*v)*radii,dtype=np.float32)
    ry=np.asarray(y+(sn*u+cs*v)*radii,dtype=np.float32)
    return cv.remap(rgb,rx,ry,cv.INTER_LINEAR,borderMode=cv.BORDER_CONSTANT,borderValue=-5000)

def _rim(g,hub):
    # Polar scan using the hub's own obliquity; no assumed wheel location.
    _,x,y,a,b,deg=hub
    h,w=g.shape
    lo=max(2.65,.265*min(h,w)/b);hi=min(14.,1.05*min(h,w)/b,.73*max(h,w)/b)
    if lo>=hi:return
    r=np.arange(max(0.,lo*.6),hi*1.19,.0125,dtype='f')
    q=_sample(g,hub[1:],r)
    diff=np.clip(q[:,:-6]-q[:,6:],0,110)
    diff[(q[:,:-6]<0)|(q[:,6:]<0)]=0
    r=r[3:-3]
    votes=cv.GaussianBlur(diff.mean(axis=0)[None,:],(29,1),6)[0]
    peaks=(votes>=cv.dilate(votes[None,:],np.ones((1,27),'u1'))[0])&(votes>6)&(r>lo)&(r<hi)
    for k in np.argsort(-votes*peaks)[:4]:
        if not peaks[k]:break
        scale=r[k]
        # Grab the strongest lip termination in each sector and fit a conic.
        idx=np.flatnonzero(abs(r-scale)<.158*scale)
        J=diff[:,idx]
        weights=J*np.exp(-10*(r[idx]/scale-1)**2)
        row=idx[weights.argmax(axis=1)]
        good=weights.max(axis=1)>35
        theta=2*np.pi*np.arange(len(good))/len(good)
        co,si=np.cos(np.radians(deg)),np.sin(np.radians(deg))
        u=np.cos(theta)*a*r[row];v=np.sin(theta)*b*r[row]
        p=np.column_stack((x+u*co-v*si,y+u*si+v*co)).astype('f')
        if np.count_nonzero(good)<.24*len(good):continue
        # A weak prior keeps the unobserved rim from wandering in clipped views.
        psi=np.arange(16)*2*np.pi/16
        su,sv=a*np.cos(psi)*scale,b*np.sin(psi)*scale
        border=np.column_stack((x+su*co-sv*si,y+su*si+sv*co)).astype('f')
        for it,limit in enumerate((.060,.037,.027,.018)):
            if np.count_nonzero(good)<.21*len(good):break
            fit=np.vstack((p[good],border[:16:1 if it<2 else 2]))
            (cx,cy),(aa,bb),da=cv.fitEllipse(fit)
            aa*=.5;bb*=.5
            if not (.77*a*scale<aa<1.23*a*scale and .77*b*scale<bb<1.23*b*scale):break
            co1,si1=np.cos(np.radians(da)),np.sin(np.radians(da))
            dx=p[:,0]-cx;dy=p[:,1]-cy
            dr=abs(np.hypot((dx*co1+dy*si1)/aa,(dy*co1-dx*si1)/bb)-1)
            good=(dr<limit)&(weights.max(axis=1)>35)
        else:
            if not np.hypot(cx-x,cy-y)<.21*bb:continue
            if np.mean(good)<.20:continue
            yield [cx,cy,aa,bb,da],float(good.mean()),float(scale)

def _features(g,hub,el):
    r=np.linspace(.20,1.16,100,dtype='f')
    vals=_sample(g,el,r,256)
    # Need an inner metal lip with a darker neighboring tire, plus repeated
    # spokes. An isolated lamp or exhaust aperture rarely matches both.
    inside=vals[:,76:82];outside=vals[:,86:91]
    valid=(outside.min(1)>=0)&(inside.min(1)>=0)
    jump=inside.mean(1)-outside.mean(1)
    ring=valid&(jump>19)&(outside.mean(1)<161)
    # Radial consistency of ridges across neighboring rings (allow perspective).
    middle=vals[:,22:59]
    keep=(middle.min(1)>=0)
    avg=middle.mean(1)
    low=cv.GaussianBlur(np.tile(np.where(keep,avg,0),(3,1)).reshape(1,-1),(39,1),8).ravel()[256:512]
    ridge=(avg-low>13)&keep&(avg>64)
    peaks=np.sum(ridge&~np.roll(ridge,1))
    contrasted=np.mean((middle[:,3:13].mean(1)>low+8)&(middle[:,-13:-3].mean(1)>low+8)&keep)
    return float(ring.mean()),int(peaks),float(contrasted)

def _polar_color(rgb):
    a=np.asarray(rgb[:,:,0],dtype='f')-rgb[:,:,1]
    b=np.asarray(rgb[:,:,2],dtype='f')-rgb[:,:,1]
    return a-.5*b,.8660254*b

def _metal(rgb,el,hub):
    h,w=rgb.shape[:2]
    cx,cy,a,b,angle=el
    _,hx,hy,ha,hb,hd=hub
    pad=2+int(np.ceil(b))
    left,right=max(0,int(cx)-pad),min(w,int(cx)+pad+1)
    top,bottom=max(0,int(cy)-pad),min(h,int(cy)+pad+1)
    # Downsampled angular samples determine the material's chromaticity
    # per image. Neither a preferred hue nor any learned template is used.
    rs=np.linspace(.22,.98,68,dtype='f')
    probe=_sample(rgb,el,rs)
    u,v=_polar_color(probe)
    strength=np.hypot(u,v)
    mx=probe.max(axis=2)
    bright=(mx>70)
    annulus=np.broadcast_to((rs>.87)|(rs<.36),mx.shape)
    weight=np.minimum(strength,80)*_smooth((mx.astype('f')-45)/65)*(.3+.7*annulus)
    direction=np.array([np.sum(u*weight/(strength+1)),np.sum(v*weight/(strength+1))])
    coherence=np.linalg.norm(direction)/(float(weight.sum())+1)
    hue=coherence>.62 and np.sum(bright&(strength>11))>.07*strength.size
    if hue:
        uu,vv=direction/np.linalg.norm(direction)
        matches=bright & (strength>9) & ((u*uu+v*vv)>strength*.78)
        if not matches.any():return None
        avg=float(np.percentile(strength[matches],70));fade=float(np.clip(avg*.26,7,26));base=float(np.clip(avg*.20,7,18))
        if np.count_nonzero(matches & annulus)<.04*np.count_nonzero(annulus):return None
    else:
        # For neutral metal insist on a luminous rim, not mere saturation.
        neutral=bright & (strength<14)
        if np.sum(neutral&annulus)<.20*np.sum(annulus):return None
        cutoff=float(np.clip(np.percentile(mx[neutral],43),77,165))
    out=np.zeros((h,w),'f')
    xx=np.arange(left,right,dtype='f')[None,:]
    co,si=map(float,(np.cos(np.radians(angle)),np.sin(np.radians(angle))))
    ch,sh=map(float,(np.cos(np.radians(hd)),np.sin(np.radians(hd))))
    area=0
    for y in range(top,bottom,256):
        end=min(y+256,bottom)
        yy=np.arange(y,end,dtype='f')[:,None]
        radius=np.hypot((co*(xx-cx)+si*(yy-cy))/a,(co*(yy-cy)-si*(xx-cx))/b)
        cap=np.hypot((ch*(xx-hx)+sh*(yy-hy))/ha,(ch*(yy-hy)-sh*(xx-hx))/hb)
        section=rgb[y:end,left:right]
        u,v=_polar_color(section);magnitude=np.hypot(u,v)
        light=section.max(axis=2).astype('f')
        if hue:
            agreement=(u*uu+v*vv)/(magnitude+1e-6)
            matte=_smooth((agreement-.42)/.48)*_smooth((magnitude-base)/fade)*_smooth((light-19)/28)
        else:
            matte=_smooth((18-magnitude)/10)*_smooth((light-cutoff+18)/45)
        if hue:
            # The fitted hub follows a strong circular highlight. Follow
            # coherent paint up to its inner edge, avoiding a tinted halo.
            matte*=_smooth((1.036-radius)*min(a*.25,66))*_smooth((cap-.782)*min(ha*.30,16))
        else:
            matte*=_smooth((1.005-radius)*min(a*.45,85))*_smooth((cap-.95)*min(ha*.4,19))
        out[y:end,left:right]=matte
        area+=np.count_nonzero(radius<1)
    visible=float(np.sum(out))/max(area,1)
    if visible<.043 or visible>.82:return None
    return out,{'material':'chromatic' if hue else 'neutral','metal_fraction':float(visible)}

def detect_wheel(rgb,wheel=None,paint=None):
    """Return full-resolution rim-grade float matte, confidence and metadata.

    'ellipse' is (cx, cy, semi-minor, semi-major, clockwise minor-axis
    direction in degrees) in source pixel coordinates. The ellipse guards
    the surrounding paint; only the returned soft matte is a grading mask.
    """
    miss=(None,0.,{})
    if not isinstance(rgb,np.ndarray) or rgb.ndim!=3 or rgb.shape[2]!=3 or rgb.dtype!=np.uint8:return miss
    h,w=rgb.shape[:2]
    if min(h,w)<156:return miss
    f=min(1.,860/max(h,w))
    thumb=cv.resize(rgb,None,fx=f,fy=f,interpolation=cv.INTER_AREA) if f<1 else rgb
    g=cv.cvtColor(thumb,cv.COLOR_RGB2GRAY)
    fg=g.astype('f')
    candidates=[]
    for hub in _hubs(g):
        for el,support,scale in _rim(fg,hub):
            ring,peaks,repeated=_features(fg,hub,el)
            if ring<.21 or not 4<=peaks<=26 or repeated<.024:continue
            if support<.23 or el[3]<.264*min(g.shape):continue
            confidence=min(.97,.41+.57*ring+.45*support+1.20*min(.1,repeated))
            if confidence<.72:continue
            candidates.append((confidence,el,hub,support,ring,peaks))
    for conf,el,hub,support,ring,peaks in sorted(candidates,reverse=True):
        el=[(float(v)+.5)/f-.5 if j<2 else float(v)/f if j<4 else float(v) for j,v in enumerate(el)]
        hub=[float(v)/f if 1<=j<=4 else float(v) for j,v in enumerate(hub)]
        mask=_metal(rgb,el,hub)
        if mask is None:continue
        matte,info=mask
        if wheel is not None and wheel.shape==matte.shape:
            overlap=float(np.sum(matte*(wheel>.5))/max(1,float(matte.sum())))
            info['network_overlap']=overlap
            if overlap>.74:continue
        if paint is not None and paint.shape==matte.shape:
            info['paint_overlap']=float(np.sum(matte*(paint>.5))/max(1,float(matte.sum())))
        info.update(ellipse=el,arc=support,lip=ring,ridges=peaks)
        return matte,float(conf),info
    return miss
