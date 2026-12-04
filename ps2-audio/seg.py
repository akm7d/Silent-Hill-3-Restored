import numpy as np
F=[(0,0),(60/64,0),(115/64,-52/64),(98/64,-55/64),(122/64,-60/64)]
def frames_decode(b,s,e):
    out=[];h1=h2=0.0
    for p in range(s,e,16):
        pr=b[p]; sh=pr&15; fi=(pr>>4)&7
        f0,f1=F[fi] if fi<5 else (0,0)
        for byte in b[p+2:p+16]:
            for nib in (byte&15,byte>>4):
                v=nib-16 if nib>=8 else nib
                v=(v<<12)>>sh if sh<=12 else 0
                v=v+h1*f0+h2*f1; h2=h1; h1=v
                out.append(max(-32768,min(32767,int(round(v)))))
    return np.array(out,np.int16)
def segments(b,s,e):
    """split a BD region into samples: a sample ends at a frame with flag bit0 set (end/loop-end)."""
    segs=[]; start=None; p=s
    while p+16<=e:
        fl=b[p+1]; blank=b[p:p+16]==b'\0'*16 or b[p+2:p+16]==b'\x77'*14
        if start is None:
            if not blank: start=p
        if start is not None and fl&1:
            segs.append((start,p+16,fl)); start=None
        p+=16
    if start is not None: segs.append((start,e,0))
    return segs
