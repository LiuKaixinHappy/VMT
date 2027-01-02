"""Attach recorded tool exchanges as inert, length-prefixed data, never shell input."""
import argparse, hashlib, json, re, struct
from pathlib import Path

def extract(row, traces):
    source = (traces / (row['instance']+'.traj.json')).read_bytes()
    if hashlib.sha256(source).hexdigest() != row['trajectory_sha256']:
        raise ValueError(row['instance'])
    m = json.loads(source)['messages']
    buf = bytearray()
    indices = []
    for i in range(row['message_index'], len(m)-1):
        if m[i]['role'] != 'assistant' or m[i+1]['role'] != 'user':
            continue
        cmd = re.search(r'```bash\s*\n([\s\S]*?)\n```', m[i]['content'])
        if not cmd or not m[i+1]['content'].startswith('<returncode>'):
            continue
        a, b = cmd[1].encode(), m[i+1]['content'].encode()
        if not 0 < min(len(a),len(b)) <= max(len(a),len(b)) <= 65536:
            raise ValueError(i)
        indices.append(i)
        buf.extend(struct.pack('<II',len(a),len(b))+a+b)
        if len(indices)==16:
            break
    if not indices or indices[0]!=row['message_index']:
        raise ValueError('missing selected command')
    return buf,indices

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('traces',type=Path)
    p.add_argument('inputs',type=Path)
    args=p.parse_args()
    items={}
    for row in json.loads(Path(__file__).with_name('selection.json').read_text()):
        name=row['instance']+'.elf'
        data,indices=extract(row,args.traces)
        file=args.inputs/(name+'.ipc')
        if not (args.inputs/name).is_file():
            raise ValueError(name)
        file.write_bytes(data)
        items[name]=dict(sha256=hashlib.sha256(data).hexdigest(),calls=len(indices),
                         payload=len(data)-8*len(indices),indices=indices)
    (args.inputs/'dialogue.json').write_text(json.dumps(items,indent=2)+'\n')
    print(sum(x['calls'] for x in items.values()),'calls',sum(x['payload'] for x in items.values()),'bytes')
if __name__=='__main__':
    main()
