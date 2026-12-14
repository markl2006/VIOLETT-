#!/usr/bin/env python3
"""Dependency-free GLB structural smoke check, not a full glTF validator.
Checks container, basic view bounds, animation count/time consistency.
Does NOT certify topology, skin weights, rendering, collisions or artistic quality.
Usage: python audit_glb.py path/to/model.glb
"""
import json, math, struct, sys
from pathlib import Path

def audit(path):
    data = Path(path).read_bytes()
    assert len(data) >= 20, 'truncated GLB'
    magic, version, size = struct.unpack_from('<4sII', data)
    assert magic == b'glTF' and version == 2 and size == len(data), 'invalid GLB header'
    p = 12; chunks = {}
    while p < len(data):
        assert p+8 <= len(data), 'truncated chunk header'
        n, kind = struct.unpack_from('<I4s', data, p); p += 8
        assert n % 4 == 0 and p+n <= len(data), 'bad chunk length'
        assert kind not in chunks, 'duplicate chunk type'
        chunks[kind] = data[p:p+n]; p += n
    g = json.loads(chunks[b'JSON']); binary = chunks.get(b'BIN\0', b'')
    acc = g.get('accessors', []); views = g.get('bufferViews', []); errors=[]; notes=[]
    buffers = g.get('buffers', [])
    for i,b in enumerate(buffers):
        if 'uri' in b: notes.append(f'buffer {i}: external/data URI not inspected')
        elif i != 0 or b['byteLength'] > len(binary): errors.append(f'buffer {i}: binary missing/truncated')
    for i,v in enumerate(views):
        if not (0 <= v['buffer'] < len(buffers)) or v.get('byteOffset',0)<0 or v['byteLength']<0:
            errors.append(f'view {i}: invalid buffer/range'); continue
        if v.get('byteOffset',0)+v['byteLength'] > buffers[v['buffer']]['byteLength']:
            errors.append(f'view {i}: exceeds buffer')
    def times(a):
        if a.get('sparse') or 'bufferView' not in a: raise ValueError('sparse/missing time view unsupported')
        v=views[a['bufferView']]
        if v['buffer'] != 0 or buffers[0].get('uri'): raise ValueError('external time buffer unsupported')
        if a['type']!='SCALAR' or a['componentType']!=5126: raise ValueError('time must be FLOAT SCALAR')
        stride=v.get('byteStride',4); off=a.get('byteOffset',0); n=a['count']
        if n<1 or stride<4 or off<0 or off+(n-1)*stride+4>v['byteLength']: raise ValueError('time accessor out of view')
        base=v.get('byteOffset',0)+off
        return [struct.unpack_from('<f',binary,base+i*stride)[0] for i in range(n)]
    for ai,a in enumerate(g.get('animations', [])):
        for ci,ch in enumerate(a['channels']):
            label=f"{a.get('name',ai)} channel {ci}"
            try:
                s=a['samplers'][ch['sampler']]; src=acc[s['input']]; out=acc[s['output']]
                ts=times(src)
                if not all(math.isfinite(x) for x in ts) or ts[0]<0 or any(y<=x for x,y in zip(ts,ts[1:])): raise ValueError('invalid or non-increasing timestamps')
                interpolation=s.get('interpolation','LINEAR')
                if interpolation not in {'LINEAR','STEP','CUBICSPLINE'}: raise ValueError('unknown interpolation')
                factor=3 if interpolation=='CUBICSPLINE' else 1
                target=ch['target']; path=target['path']
                if path=='weights':
                    mesh=g['meshes'][g['nodes'][target['node']]['mesh']]
                    counts={len(pr.get('targets',[])) for pr in mesh['primitives']}
                    if len(counts)!=1 or not next(iter(counts)): raise ValueError('inconsistent/absent morph targets')
                    factor*=next(iter(counts)); expected_type='SCALAR'
                elif path=='rotation': expected_type='VEC4'
                elif path in {'translation','scale'}: expected_type='VEC3'
                else: raise ValueError('unsupported animation target path')
                if out['type']!=expected_type: raise ValueError(f'output type {out["type"]}, expected {expected_type}')
                if out['count']!=src['count']*factor: raise ValueError(f'output count {out["count"]}, expected {src["count"]*factor}')
            except (KeyError, IndexError, ValueError, struct.error, TypeError) as e: errors.append(f'{label}: {e}')
    return {'file':str(path),'meshes':len(g.get('meshes',[])),'skins':len(g.get('skins',[])), 'animations':len(g.get('animations',[])), 'errors':errors,'notes':notes,'passed':not errors}

if __name__=='__main__':
    if len(sys.argv)!=2: sys.exit('Usage: python audit_glb.py model.glb')
    try: result=audit(sys.argv[1])
    except Exception as exc: result={'file':sys.argv[1],'passed':False,'errors':[str(exc)]}
    print(json.dumps(result,indent=2)); sys.exit(0 if result['passed'] else 1)
