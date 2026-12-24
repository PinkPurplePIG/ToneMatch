"""Offline view routing and adaptive material masks. No reference or grade involved."""
import numpy as np
import cv2 as cv
from closewheel import detect_wheel

def ramp(x,lo,hi):
    t=np.clip((x-lo)/(hi-lo),0,1)
    return t*t*(3-2*t)

def coords(rgb):
    r,g,b=rgb.astype('f').transpose(2,0,1)
    y=.27*r+.62*g+.11*b
    t=.5*(r-b)/(y+14.025)
    i=(.5*(r+b)-g)/(y+14.025)
    return y,t,i,cv.magnitude(t,i)

def axis(t,i,c,valid):
    # Circular kernel density mode, then an inlier mean direction.
    if valid.sum()<24:return None
    a,b=t[valid]/c[valid],i[valid]/c[valid]
    d=np.arange(36)*np.pi/18
    ind=(np.rint(np.arctan2(b,a)*18/np.pi).astype(int)%36)
    w=np.bincount(ind,weights=np.minimum(.4,c[valid]),minlength=36)
    j=np.argmax(sum(np.roll(w,m)*(5-abs(m)) for m in range(-4,5)))
    use=(a*np.cos(d[j])+b*np.sin(d[j])>.80)
    if use.mean()<.38:return None
    x,y=a[use].mean(),b[use].mean()
    s=np.hypot(x,y)
    return (float(x/s),float(y/s))

def metal(rgb,wheel):
    h,w=wheel.shape
    stride=max(1,max(h,w)//1100)
    m=wheel[::stride,::stride]>30000
    if m.sum()<60:return None
    y,t,i,c=coords(rgb[::stride,::stride])
    sel=m&(y>56)&(y<230)&(c>.078)
    a=axis(t,i,c,sel)
    if not a or sel.sum()<m.sum()*.108:return None
    center=(t*a[0]+i*a[1])/np.maximum(c,.0001)
    samples=c[sel&(center>.82)]
    if len(samples)<32:return None
    mid=float(np.percentile(samples,57))
    floor=np.clip(mid*.31,.046,.113)
    out=np.zeros_like(wheel)
    for row in range(0,h,320):
        j=slice(row,row+320)
        if not wheel[j].any():continue
        y,t,i,c=coords(rgb[j])
        along=t*a[0]+i*a[1]
        q=ramp(along/np.maximum(c,.0001),.55,.89)*ramp(c,floor*.52,floor*1.56)
        q*=ramp(y,19,59)*(1-ramp(y,222,254))
        out[j]=np.round(q*wheel[j])
    area=(out>32768).sum()
    if area<max(55,(wheel>30000).sum()*.054):return None
    return out

def fill_coat(rgb,p):
    # Only recover colours supported by paint seeds, bounded by the vehicle
    # silhouette. Avoid filling rubber, transparent panels and neutral trim.
    car,paint,wheel,glass,_=p
    h,w=car.shape
    s=max(1,max(h,w)//960)
    y,t,i,c=coords(rgb[::s,::s])
    sel=(paint[::s,::s]>44500)&(y>11)&(y<202)&(c>.15)
    a=axis(t,i,c,sel)
    if not a:return
    comps=cv.findContours((car>35500).astype('uint8'),cv.RETR_EXTERNAL,cv.CHAIN_APPROX_SIMPLE)[0]
    if not comps:return
    hull=cv.convexHull(max(comps,key=cv.contourArea))
    env=cv.fillConvexPoly(np.zeros_like(car,dtype='uint8'),hull,255,lineType=cv.LINE_AA)
    for row in range(0,h,320):
        j=slice(row,row+320)
        y,t,i,c=coords(rgb[j])
        q=ramp((t*a[0]+i*a[1])/np.maximum(c,.0001),.76,.94)*ramp(c,.105,.236)*ramp(y,4,12)
        q*=env[j]*(1./255)
        q*=1-np.maximum(wheel[j],glass[j]).astype('f')/65535
        # Retain the original anti-aliased fringe. Fill missing interior only.
        v=(q*65535+.5).astype('uint16')
        np.maximum(paint[j],v,out=paint[j])
        np.maximum(car[j],paint[j],out=car[j])

def refine(rgb,p,meta,manual=False):
    h,w=rgb.shape[:2]
    stride=max(1,max(h,w)//640)
    y=cv.cvtColor(rgb[::stride,::stride],cv.COLOR_RGB2GRAY)
    p50,p96=np.percentile(y,[50,96])
    box=meta.get('box',[0,0,1,1])
    borders=sum(v<.022 for v in (box[0],box[1],1-box[2],1-box[3]))
    frac=lambda k:float((p[k,::stride,::stride]>32767).mean()) if p is not None else 0.
    vehicle,wh=frac(0),frac(2)
    longshot=bool(p is not None and vehicle<.60 and not borders and (vehicle>.006 or wh>.0009))
    kind='whole' if longshot else 'detail'
    extra=None
    score=0.
    if not longshot and not manual:
        mask,score,geom=detect_wheel(rgb,None if p is None else p[2].astype('f')/65535,
                                  None if p is None else p[1].astype('f')/65535)
        if mask is not None:
            if p is None:
                p=np.zeros((5,h,w),'uint16')
                meta=dict(meta,box=[0.,0.,1.,1.],confidence=0.,passes=1)
            cx,cy,rx,ry,angle=geom['ellipse']
            guard=np.zeros_like(p[0],dtype='uint8')
            cv.ellipse(guard,(round(cx),round(cy)),(round(rx*1.03),round(ry*1.03)),angle,0,360,255,-1,cv.LINE_AA)
            for k in (1,3):p[k,guard>96]=0
            extra=np.rint(mask*65535).astype('uint16')
            np.maximum(p[2],extra,out=p[2])
            np.maximum(p[0],p[2],out=p[0])
            kind='rim'
    if p is None:return p,meta
    if kind=='detail':
        if wh>.084 and wh>vehicle*.142:
            kind='arch'
            fill_coat(rgb,p)
        elif wh<.008 and p50<61 and p96<146 and borders>=2:kind='lowkey'
        elif wh<.01 and frac(3)>.06:kind='trim'
    if kind in ('whole','arch'):extra=metal(rgb,p[2])
    if kind=='arch' and wh>.25 and extra is not None and frac(1)<.12:kind='rim'
    plan=dict(kind=kind,borders=int(borders),car=round(vehicle,4),wheel=round(wh,4),
              rim=round(score,3),metal=extra is not None,median=int(p50),bright=int(p96))
    if extra is not None:p=np.concatenate((p,extra[None,:,:]),axis=0)
    return p,dict(meta,plan42=plan,channels=len(p))
