"""ToneMatch 4. Original-resolution contour fitting and view-relative placement.
The network provides semantic priors. The image is sampled at full size only
in narrow ribbons along those priors. All x/y coordinates are pixel centres.
"""
import math
import cv2 as cv
import numpy as np

F=np.float32

def _blur_xy(a, sx, sy):
    return cv.GaussianBlur(a,(0,0),max(sx,.01),sigmaY=max(sy,.01),borderType=cv.BORDER_REPLICATE)

def _smooth(v,sig):
    # The seam of a closed contour must agree from both sides.
    pad=min(len(v),int(3*sig+2))
    x=np.concatenate((v[-pad:],v,v[:pad]))
    z=_blur_xy(x.reshape((len(x),-1)),0,sig)
    return z[pad:-pad].reshape(v.shape)

def _profiles(im,x,y):
    return cv.remap(im,x.astype('f',copy=False),y.astype('f',copy=False),cv.INTER_LINEAR,borderMode=cv.BORDER_REPLICATE)

def _coverage(result,p,samples=32):
    # Integrate exact x coverage over sub-pixel scanlines. Only edges are
    # oversampled, not the full frame. Winding also accounts for holes.
    H,W=result.shape
    x=p[:,0].astype('d')+.5
    y=p[:,1].astype('d')+.5
    x1=np.roll(x,-1); y1=np.roll(y,-1)
    lo=np.ceil(np.minimum(y,y1)*samples-.5).astype('i').clip(0,H*samples)
    hi=np.ceil(np.maximum(y,y1)*samples-.5).astype('i').clip(0,H*samples)
    n=hi-lo
    idx=np.repeat(np.arange(len(n)),n)
    if len(idx)==0:return
    row=(np.arange(len(idx))-(np.cumsum(n)-n-lo)[idx])
    sign=np.sign((y1-y)[idx])/samples
    at=(x[idx]+((row+.5)/samples-y[idx])*(x1-x)[idx]/(y1-y)[idx]).clip(0,W-1e-7)
    j=at.astype('i')
    flat=result.ravel()
    k=(row//samples)*W+j
    np.add.at(flat,k,sign*(1+j-at))
    ok=j<W-1
    np.add.at(flat,k[ok]+1,sign[ok]*(at-j)[ok])

def _fit(im,prior,contour,radius,channel,quality):
    H,W=im.shape[:2]
    p=contour[:,0,:].astype('f')
    # Resample the pixel-chain by arc length; a 45° edge must not be filtered
    # differently from an axis-aligned one.
    d=np.diff(np.vstack((p,p[0])),axis=0)
    dist=np.sqrt(np.sum(d*d,axis=1)).clip(1e-4)
    end=np.cumsum(dist)
    step=max(1.,radius/12)
    t=np.linspace(0,end[-1],max(12,round(end[-1]/step)),endpoint=False,dtype='f')
    idx=np.searchsorted(end,t,side='left').clip(0,len(d)-1)
    p=p[idx]+d[idx]*((t-end[idx]+dist[idx])/dist[idx])[:,None]
    smin=max(.85,radius*.115/step)
    points=_smooth(p,smin)
    wide=_smooth(points,max(1.,radius*.32/step))
    u=np.roll(wide,-1,axis=0)-np.roll(wide,1,axis=0)
    norm=np.stack([-u[:,1],u[:,0]],axis=1)/np.hypot(u[:,0],u[:,1]).clip(.0001)[:,None]
    # Recover the p=0.5 isocontour before following individual source edges.
    q=points+norm*.42
    pp=_profiles(prior,(q[:,0,None]+.5)*prior.shape[1]/W-.5,
                       (q[:,1,None]+.5)*prior.shape[0]/H-.5)
    q+=norm*np.clip((pp-.5)*min(radius*.5,3),-.82,.82)
    if quality=='fast':radius=max(2,radius*.7)
    R=math.ceil(radius)
    gap=max(2,min(8,int(round(R*.26))))
    pad=gap+2
    offsets=np.arange(-R-pad,R+pad+1,dtype='f')[None,:]
    col=_profiles(im,q[:,0,None]+offsets*norm[:,0,None],
                     q[:,1,None]+offsets*norm[:,1,None]).astype('f')
    # Contrast at two scales, scored on the RGB profile, with support from
    # adjacent edge normals. Thus a single glint cannot drag an entire edge.
    width=2*R+1
    def strip(z):
        return col[:,pad+z:pad+z+width,:]
    d=strip(1)-strip(-1)
    b=strip(gap)-strip(-gap)
    dot=np.sum(d*b,axis=-1)
    narrow=np.sqrt(np.maximum(0,np.sum(d*d,axis=-1)/3))
    broad=np.sqrt(np.maximum(0,np.sum(b*b,axis=-1)/3))
    power=.6*narrow+.4*broad
    agreement=np.maximum(0,dot/(3*narrow*broad+1))
    contrast=power/(power+12)*(.52+.48*agreement)
    # Prefer a sustained surface change to a one-pixel specular line.
    ref=(col[:,-2:,:].mean(axis=1)-col[:,:2,:].mean(axis=1))[:,None,:]
    orient=np.sum(b*ref,axis=-1)/(1+np.linalg.norm(ref,axis=2)*np.linalg.norm(b,axis=2))
    contrast*=.86+.14*orient
    if channel=='glass':
        # Window boundaries usually run from the dark glass toward brighter
        # surrounds. Avoid selecting the far edge of a bordering chrome strip.
        contrast*=np.where(b.mean(axis=2)>7,1.08,.98)
    if channel=='wheel':
        # Retain the dark opening above a tyre rather than its internal spokes.
        contrast*=np.where(b.mean(axis=2)>12,1.1,.94)
    pooled=_smooth(contrast,max(1.5,R*.45/step))
    coherent=_smooth(contrast,max(2.,R*1.2/step))
    offset=np.arange(-R,R+1,dtype='f')
    score=(.23*contrast+.46*pooled+.31*coherent)
    score-=.43*(offset/R)**2+.022*np.abs(offset)/R
    peak=np.argmax(score,axis=1)
    row=np.arange(len(peak));pi=peak.clip(1,2*R-1)
    a=score[row,pi-1];b=score[row,pi];c=score[row,pi+1]
    shift=((c-a)*.5/np.maximum(2*b-c-a,.00001)).clip(-.5,.5)
    s=(peak-R).astype('f')+shift
    reliability=np.clip((score[row,peak]-.06)/.28,0.,1.)
    guide=_smooth(s,max(2.,.47*R/step))
    diff=np.abs(guide-s)
    wt=(reliability*np.exp(-.6*(diff/max(1.2,R*.25))**2)).astype('f')
    blur=max(.8,R*.125/step)
    s=_smooth(s*wt,blur)/np.maximum(.35,_smooth(wt,blur))
    # On a shallow arc two parallel ridges (chrome and glass) can swap
    # ranking. Spread that transition along the tangent instead of leaving
    # a small step. Real corners and isolated fine details keep their turns.
    if len(s)>14*R/step:
        qspan=max(1,round(.62*R/step))
        cos=np.sum(np.roll(norm,-qspan,axis=0)*np.roll(norm,qspan,axis=0),axis=1)
        jump=np.abs(np.roll(s,-qspan)-np.roll(s,qspan))/R
        abrupt=(jump>.37)&(cos>.90)
        if abrupt.any():
            width=round((2.9 if channel=='glass' else 1.6)*R/step)
            spread=cv.dilate(np.pad(abrupt.astype('uint8'),width,mode='wrap')[:,None],
                             np.ones((2*width+1,1),'uint8'))[width:-width,0]
            blend=_smooth(spread.astype('f'),.56*width)
            blend*=np.clip((cos-.55)/.35,0,1)
            s+=blend*(_smooth(s,.73*width)-s)
    fitted=q+norm*s[:,None]
    # Fair the path with stronger smoothing along long edges. For a corner
    # the short and long estimates are blended according to its turning angle.
    sig=max(1.1,R*.44/step)
    smooth=_smooth(fitted,sig)
    near=np.roll(norm,round(sig*1.7),axis=0)
    far=np.roll(norm,-round(sig*1.7),axis=0)
    weight=(np.clip((np.sum(near*far,axis=1)+.09)*1.1,.23,1.))[:,None]
    fitted+=weight*(smooth-fitted)
    # Constrain points where the object meets an image border.
    for dim,sz in enumerate([W,H]):
        lo=p[:,dim]<.1
        hi=p[:,dim]>sz-1.1
        fitted[lo,dim]=-.5
        fitted[hi,dim]=sz-.5
    return fitted

def refine(im,prior,name,quality,cell):
    H,W=im.shape[:2]
    if prior is None:return np.zeros((H,W),'f')
    # The starting outline is defined by logits, without full-frame blurring.
    code=(cv.resize(prior,(W,H),interpolation=cv.INTER_LINEAR)>.50).astype('uint8')
    contours,hier=cv.findContours(code,cv.RETR_CCOMP,cv.CHAIN_APPROX_NONE)
    result=np.zeros((H,W),'f')
    if not contours:return result
    areas=[float(abs(cv.contourArea(p))) for p in contours]
    mx=max(areas)
    minimum={'car':.012,'wheel':.012,'glass':.003,'plate':.02}.get(name,.01)*mx
    radius=np.clip(cell*({'car':1.3,'wheel':1.5,'glass':1.07}.get(name,1.)),2.6,36.)
    for i,p in enumerate(contours):
        hole=hier[0,i,3]
        if len(p)<10 or areas[i]<max(6,minimum*(.02 if hole>=0 else 1)):continue
        if hole>=0 and areas[hole]<minimum:continue
        # Ignore disconnected very small islands; limit displacement on fine parts.
        r=min(radius,max(2.,.10*math.sqrt(areas[i])))
        line=_fit(im,prior,p,r,name,quality)
        _coverage(result,line,16 if quality=='fast' else 48)
    np.cumsum(result,axis=1,out=result)
    np.clip(result,0,1,out=result)
    # Very small deviations are roundoff in scan-line accumulation.
    result[result<2.e-5]=0
    result[result>.99998]=1
    return result

def _boxes(a,threshold=.5,minimum=0):
    cnt,_=cv.findContours((a>threshold).astype('uint8'),cv.RETR_EXTERNAL,cv.CHAIN_APPROX_SIMPLE)
    return sorted([(cv.boundingRect(p),p,cv.contourArea(p)) for p in cnt if cv.contourArea(p)>=minimum],
                  key=lambda e:e[2],reverse=True)

def _extent(a):
    rows=np.where((a>.5).any(axis=1))[0]
    cols=np.where((a>.5).any(axis=0))[0]
    if not len(rows) or not len(cols):return None
    return (float(cols[0]),float(rows[0]),float(cols[-1]+1),float(rows[-1]+1))

def _line(x,y):
    # Robust window sill, insensitive to a single low mirror or rounded corner.
    if len(x)<4:return 0.,float(np.median(y)) if len(y) else 0.
    x=x.astype('d');y=y.astype('d')
    use=np.ones(len(x),bool)
    for _ in range(4):
        xx=x[use];yy=y[use]
        m=xx.mean()
        slope=float(np.clip(np.sum((xx-m)*(yy-yy.mean()))/max(1,((xx-m)**2).sum()),-.8,.8))
        intercept=float(np.median(yy-slope*xx))
        residual=np.abs(y-(slope*x+intercept))
        use=residual<=max(1,2.4*np.median(residual))
        if use.sum()<5:break
    return slope,intercept

def _side_curve(gray,paint,side,door,wheel,carbox,allglass):
    H,W=side.shape
    l,t,r,b=carbox
    w,h=r-l,b-t
    sidebox=_extent(side)
    doorbox=_extent(door) if door is not None else None
    if doorbox and doorbox[2]-doorbox[0]<w*.08:doorbox=None
    valid=sidebox and (sidebox[2]-sidebox[0])>.085*w and (sidebox[3]-sidebox[1])>.045*h
    sidebox=sidebox if valid else None
    area=_boxes(wheel,.5,w*h*.0015)
    wheels=[]
    for (x,y,wx,wy),p,a in area:
        if wy<.145*h or wx<.04*w or wx>max(.40*w,.60*h) or y+wy<t+.53*h:continue
        if wy<.72*wx or a<.36*wx*wy:continue
        if wheels and wy<.49*2*wheels[0][3]:continue
        # Use the tyre's upper/middle chords. A low contact patch may be
        # joined to a far wheel behind this one in a grazing view.
        rows=wheel[y+round(.30*wy):y+max(1,round(.63*wy)),x:x+wx]>.50
        rows=rows[rows.any(axis=1)]
        if not len(rows):continue
        a=float(np.median(np.argmax(rows,axis=1)))
        z=float(wx-np.median(np.argmax(rows[:,::-1],axis=1)))
        if z-a<wx*.4:continue
        wheels.append([x+(a+z)*.5,y+wy*.5,(z-a)*.52,wy*.5])
        if len(wheels)==2:break
    wheels.sort()
    if sidebox is not None:
        x0,y0,x1,y1=sidebox
        s=side>.5
        xx=np.nonzero((s.sum(axis=0)>max(2,.28*(y1-y0))))[0]
        yy=H-.5-np.argmax(s[::-1,xx],axis=0)
        slope,intercept=_line(xx,yy)
        if len(xx)<4:slope=0.;intercept=y1
        conf=.77 if doorbox else .61
    elif doorbox is not None:
        x0,y0,x1,_=doorbox
        xx=np.where((door>.5).sum(axis=0)>h*.15)[0]
        yy=np.argmax(door[:,xx]>.5,axis=0)+.5
        slope,intercept=_line(xx,yy)
        if len(xx)<4:slope=0.;intercept=y0
        conf=.47
    else:
        # Never claim side geometry for a head-on/rear-on view.
        x0,x1=l+.1*w,r-.1*w
        g=_extent(allglass)
        y1=g[3] if g else t+.34*h
        slope,intercept=0.,float(np.clip(y1,t+.23*h,t+.48*h))
        conf=.19
        if w<1.56*h:wheels=[]
    if doorbox:
        x0=min(x0,doorbox[0]);x1=max(x1,doorbox[2])
    if wheels and (doorbox or sidebox):
        # Only extend toward a wheel on this side of the visible vehicle.
        for cx,cy,rx,ry in wheels:
            if x0-.31*w<=cx<=x1+.31*w:
                x0=min(x0,cx-.48*rx);x1=max(x1,cx+.48*rx)
        conf=min(.97,conf+.09*len(wheels))
    x0=max(l+.022*w,x0-.026*w)
    x1=min(r-.022*w,x1+.026*w)
    if x1-x0<=.07*w:x0,x1=l+.12*w,r-.12*w;conf=.2
    xs=np.linspace(x0,x1,7)
    perspective=np.ones(7)
    if len(wheels)==2:
        zs=np.array([a[3] for a in wheels])
        perspective=np.interp(xs,[a[0] for a in wheels],zs/zs.mean()).clip(.72,1.27)
    if abs(slope)>.35:
        slope=float(np.clip(slope,-.35,.35))
        intercept=(sidebox[3] if sidebox else t+.35*h)-slope*(x0+x1)*.5
        conf*=.65
    initial=np.clip(slope*xs+intercept+perspective*h*.104,t+.27*h,t+.605*h)
    # Search for a broad luminance ridge, excluding the trim immediately below
    # the window and averaging across door seams. Keep a geometric regularizer.
    radius=max(2,int(round((x1-x0)*.066)))
    depth=max(2,int(round(h*.052)))
    ys=initial.copy()
    for i,(x,y) in enumerate(zip(xs,initial)):
        xx=np.arange(max(0,int(x)-radius),min(W,int(x)+radius+1))
        if not len(xx):continue
        rows=np.arange(-depth,depth+1)
        yy=np.rint(y+rows[:,None]+slope*(xx-x)).astype('i').clip(0,H-1)
        valid=paint[yy,xx]>.85
        weights=valid.sum(axis=1)
        if weights.max()<max(3,len(xx)*.16):continue
        lum=(gray[yy,xx]*valid).sum(axis=1)/weights.clip(1)
        good=weights>max(3,.5*weights.max())
        lum[~good]=np.mean(lum[good])
        sh=rows/depth
        heat=(_blur_xy(lum.astype('f')[None,:],max(.8,.28*depth),0).ravel()-np.mean(lum))
        scores=heat/max(.035,np.std(heat))-.95*sh*sh
        prob=np.exp(scores.clip(-4,4))
        ys[i]+=(prob*rows).sum()/prob.sum()*.7
    ys=np.convolve(np.pad(ys,(1,1),'edge'),[.16,.68,.16],'valid')
    return list(zip(xs,ys)),wheels,sidebox,float(conf),float(math.degrees(math.atan(slope)))

def geometry(rgb_size,roi,gray,car,paint,glass,wheel,priors):
    H0,W0=rgb_size
    H,W=gray.shape
    left,top,_,_=roi
    def xy(x,y):
        return [round(float(np.clip((x+left)/W0,0,1)),7),round(float(np.clip((y+top)/H0,0,1)),7)]
    def rect(box):
        if box is None:return None
        return xy(box[0],box[1])+xy(box[2],box[3])
    def resized(k):
        return cv.resize(priors[k],(W,H),interpolation=cv.INTER_LINEAR) if k in priors else None
    carbox=_extent(car) or (0,0,W,H)
    l,t,r,b=carbox
    minarea=(r-l)*(b-t)*.00065
    # Keep different glass surfaces separate for perspective-aware gradients.
    panes=[]
    side=np.zeros((H,W),'f')
    for tag in ('side','front','rear'):
        raw=resized(tag)
        if raw is None:continue
        layer=glass*(raw>.25)
        for (x,y,w,h),poly,area in _boxes(layer,.50,minarea)[:8]:
            pts=cv.approxPolyDP(poly,max(.65,.0028*max(w,h)),True)
            if len(pts)<3:continue
            panes.append(dict(kind=tag,box=rect((x,y,x+w,y+h)),poly=[xy(i+.5,j+.5) for i,j in pts[:,0]]))
        if tag=='side':side=layer
    curves,wheels,sbox,conf,angle=_side_curve(gray,paint,side,resized('door'),wheel,carbox,glass)
    gbox=_extent(glass) or (l+.15*(r-l),t+.09*(b-t),r-.15*(r-l),t+.35*(b-t))
    return dict(curve=[xy(i,j) for i,j in curves], wheels=[xy(cx,cy)+[round(rx/W0,7),round(ry/H0,7)] for cx,cy,rx,ry in wheels],
                sideBox=rect(sbox),glassBox=rect(gbox),carBox=rect(carbox),
                glassPanes=panes,confidence=round(conf,4),angle=round(angle,4))

def pillar_seeds(passes,roi):
    """Adjacent, high-confidence instances define a narrow pillar search.
    Avoid interpreting tiny seams and arbitrary tree reflections as pillars."""
    whole=next((entry for entry in sorted(passes,key=lambda e:-e[2]) if entry[2]>.45),passes[0])
    (boxes,probs,logits),frame,_=whole
    left,top,_,_=roi
    x,y,r,b=frame
    H,W=logits.shape[-2:]
    panes=[]
    for mask,score in zip(logits,probs):
        if score.argmax() not in (5,7,9,11) or score.max()<.52:continue
        p=mask>.05
        xx=_extent(p)
        if xx is None:continue
        l,t,rr,bb=xx
        if bb-t<6 or rr-l<4:continue
        if any((min(rr,q[2])-max(l,q[0]))>.45*min(rr-l,q[2]-q[0]) for q,_ in panes):continue
        panes.append((xx,p))
    panes.sort(key=lambda pair: pair[0][0])
    seeds=[]
    for (box0,m0),(box1,m1) in zip(panes,panes[1:]):
        common=np.where(m0.any(1)&m1.any(1))[0]
        if len(common)<6:continue
        yy=common[1:-1]
        x0=W-np.argmax(m0[yy,::-1],axis=1)
        x1=np.argmax(m1[yy],axis=1)
        if np.median(x1-x0)<-.4 or np.median(x1-x0)>W*.052:continue
        cs=[]
        for X in [x0,x1]:
            fit=np.polyfit(yy+.5,X,1)
            at=np.polyval(fit,[yy[0],yy[-1]+1])*(r-x)/W+x-left
            cs.append(at)
        y0,y1=(np.array([yy[0],yy[-1]+1])*(b-y)/H+y-top)
        seeds.append((cs,y0,y1))
    return seeds

def _line_peak(gray,y0,y1,at,limit=None):
    # Scan a set of *lines*, not individual pixels, at native resolution.
    # A pillar must have sustained contrast over most of its vertical length.
    H,W=gray.shape
    span=y1-y0
    n=min(72,int(span))
    mx=max(3,min(65,span*.155))
    N=min(75,math.ceil(mx)*2+1)
    delta=np.linspace(-mx,mx,N,dtype='f')
    x0,x1=np.meshgrid(delta,delta)
    t=np.linspace(.05,.95,n,dtype='f')[None,:]
    x=(at[0]+x0.reshape(-1,1))*(1-t)+(at[1]+x1.reshape(-1,1))*t
    y=np.broadcast_to(y0+t*span,x.shape)
    jump=max(.8,min(2.,span*.011))
    l=_profiles(gray,x-jump,y)
    m=_profiles(gray,x,y)
    r=_profiles(gray,x+jump,y)
    edge=np.maximum(np.abs(l-r),.85*(np.abs(m-l)+np.abs(m-r)))
    score=(edge/(edge+.027)).mean(axis=1).reshape(N,N)
    score-=.16*(x0*x0+x1*x1)/(2*mx*mx)+.025*((x0-x1)/mx)**2
    if limit is not None:
        score[(at[0]+x0<limit[0])|(at[1]+x1<limit[1])]=-2
    i,j=np.unravel_index(np.argmax(score),score.shape)
    def adjust(s,k):
        if k==0 or k==N-1:return 0.
        return float(np.clip((s[k+1]-s[k-1])*.5/max(.001,2*s[k]-s[k-1]-s[k+1]),-.5,.5))*(delta[1]-delta[0])
    return float(score[i,j]),np.array([at[0]+delta[j]+adjust(score[i],j),at[1]+delta[i]+adjust(score[:,j],i)])

def trim_pillars(gray,glass,passes,roi,priors):
    H,W=gray.shape
    if 'side' not in priors:return glass.copy()
    s=cv.resize(priors['side'],(W,H),interpolation=cv.INTER_LINEAR)
    ext=_extent(s)
    if ext is None:return glass.copy()
    l,t,r,b=ext
    height=b-t
    # Fill only short gaps running between panes to keep painted bodywork
    # away from black B/C posts. Never extend the outer window perimeter.
    half=max(1,round(.39*height))
    win=cv.morphologyEx(glass*(s>.16),cv.MORPH_CLOSE,np.ones((1,half*2+1),'uint8'),borderType=cv.BORDER_CONSTANT,borderValue=0)
    trim=np.maximum(win,glass)
    for (left,right),y0,y1 in pillar_seeds(passes,roi):
        span=y1-y0
        if span<18 or not (0<y0<y1<H):continue
        if min(left)<2 or max(right)>W-2:continue
        a,left1=_line_peak(gray,y0,y1,left);b,right1=_line_peak(gray,y0,y1,right)
        gap=right1-left1
        if a>.36 and (min(gap)<.02*span or abs(gap[1]-gap[0])>.19*span):
            # Both searches can converge on the same edge. Search the opposing
            # side again, restricting it to a plausible, roughly parallel band.
            expected=np.clip(np.max(right-left),.05*span,.25*span)
            b,right1=_line_peak(gray,y0,y1,left1+expected,left1+.048*span)
            gap=right1-left1
        if min(a,b)<.225 or max(a,b)<.31:continue
        if min(gap)<max(1,.02*span) or max(gap)>.40*span:continue
        if abs(gap[1]-gap[0])>.19*span:continue
        # Sub-pixel line coverage. Extend through the two end caps, intersect
        # with original glass silhouette and never reach outside this envelope.
        x0=max(0,int(min(min(left),min(left1))-.22*span))
        x1=min(W,int(max(max(right),max(right1))+.22*span))
        top=max(0,int(y0-span*.20));bottom=min(H,int(y1+span*.20))
        if x1<=x0:continue
        sl=np.s_[top:bottom,x0:x1]
        u=(np.arange(top,bottom,dtype='f')[:,None]+.5-y0)/span
        x=np.arange(x0,x1,dtype='f')[None,:]+.5
        xl=left1[0]*(1-u)+left1[1]*u
        xr=right1[0]*(1-u)+right1[1]*u
        cut=np.minimum(x-xl+.5,xr-x+.5).clip(0,1)
        # Reconstruct only in the supported middle section. Preserve rounded
        # corners and small triangular front-glass occlusions near the ends.
        gain=(np.minimum((u+.06)*12,(1.06-u)*12)).clip(0,1)
        base=glass[sl]
        glass[sl]=np.maximum(base,win[sl]*gain)*(1-cut)
    return trim

def guard_arch(gray,wheel,car):
    # The space between the tyre and the painted arch is not wheel metal or
    # bodywork. Exclude a contiguous, strongly darker pocket from the paint.
    H,W=gray.shape
    guard=np.zeros_like(gray)
    for (x,y,w,h),p,a in _boxes(wheel,.50,H*W*.0008):
        if h<H*.15 or h<.7*w:continue
        pad=max(3,int(.25*h))
        sl=np.s_[max(0,y-pad):min(H,y+int(.78*h)),max(0,x-pad):min(W,x+w+pad)]
        mask=wheel[sl]
        lum=gray[sl]
        dist=cv.distanceTransform((mask<.5).astype('uint8'),cv.DIST_L2,3)
        exterior=(dist>.08*h)&(dist<.26*h)&(car[sl]>.96)
        if exterior.sum()<10:continue
        shade,base=map(float,np.quantile(lum[exterior],[.25,.72]))
        if base<.15:continue
        threshold=min(.195,base*.59)
        # When dark paint and bright reflected sky share the surround, only
        # the crown is a reliable dark cavity. Taper the shadow threshold
        # smoothly toward the flanks so the adjacent doors remain paint.
        flank=min(threshold,max(.064,shade*.56))
        if flank<threshold:
            yy=(np.arange(lum.shape[0],dtype='f')[:,None]+sl[0].start-y)/h
            xx=(np.arange(lum.shape[1],dtype='f')[None,:]+sl[1].start-x)/w-.5
            crown=np.clip((0.33-yy-1.1*xx*xx)/0.26,0,1)
            threshold=flank+(threshold-flank)*crown*crown*(3-2*crown)
        # Reject isolated dark features unconnected to the wheel.
        dark=np.clip((threshold-lum)/np.maximum(.023,.4*threshold),0,1)
        extend=np.clip((.23*h-dist)/max(1.,.05*h),0,1)
        inside=((dark>.35)&(extend>0))|(mask>.55)
        _,labels=cv.connectedComponents(inside.astype('uint8'))
        ok=np.isin(labels,np.unique(labels[mask>.55]))
        guard[sl]=np.maximum(guard[sl],(dark*dark*(3-2*dark))*extend*ok)
    return guard
