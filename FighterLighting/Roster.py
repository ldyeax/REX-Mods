"""Build native lighting for the active REX release and its stock disc costumes."""
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import json
import os
import re
import shutil
import msvcrt
import struct
import subprocess
from tempfile import TemporaryDirectory
from urllib.parse import quote

HERE = Path(__file__).resolve().parent
from GlobalBake import bake_global
from MakeSkin import compile_model

ALIASES = {"pokelizardon":"Charizard", "robot":"ROB", "marth":"Marth"}
SLOT = re.compile(r"(\d{2,3}|Dark)(?:_en)?$", re.I)


def run(*args):
    # BrawlLib can stall in Windows fault reporting. A single-resource
    # operation can be retried independently before the batch is published.
    command = [str(a) for a in args]
    single = Path(command[0]).name == "Model.exe" and command[1] != "global-unpack"
    for attempt in range(2):
        try:
            p = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                               stdin=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW,
                               timeout=120 if single else None)
        except subprocess.TimeoutExpired:
            if single and attempt == 0:
                continue
            raise RuntimeError(f"Timed out running {command[1]} on {command[2]}") from None
        if single and attempt == 0 and p.returncode and (
                p.returncode & 0x80000000 or b"AccessViolationException" in p.stdout):
            continue
        break
    if p.returncode:
        raise RuntimeError(p.stdout.decode(errors="replace")[-1600:] or f"{args[0]} exited {p.returncode}")


def bodies(folder):
    files = {}
    for p in folder.glob("*/*.pac"):
        stem = "Fit"+p.parent.name
        if p.stem.casefold().startswith(stem.casefold()) and SLOT.fullmatch(p.stem[len(stem):]):
            files[p.relative_to(folder).as_posix().casefold()] = p
    return files


def u32(b, p):
    return struct.unpack_from(">I",b,p)[0]


def dictionary(b, g):
    result = {}
    for i in range(u32(b,g+4)):
        p = g+u32(b,g+32+16*i)
        name = b[p:b.index(b"\0",p)].decode("cp932",errors="replace")
        result[name] = g+u32(b,g+36+16*i)
    return result


def resources(b):
    if b[:4]!=b"bres": return {}
    g = struct.unpack_from(">H",b,12)[0]+8
    return {name:dictionary(b,ptr) for name,ptr in dictionary(b,g).items()}


@dataclass
class Entry:
    header: bytes
    data: bytes

    @property
    def kind(self):
        typ, idx, _, group = struct.unpack_from(">HHIB",self.header)
        return typ,idx,group


def archive(b):
    if b[:4]!=b"ARC\0": raise ValueError("Expected a decompressed fighter ARC")
    p, entries = 64, []
    for _ in range(struct.unpack_from(">H",b,6)[0]):
        n = u32(b,p+4)
        if p+32+n>len(b): raise ValueError("Truncated fighter archive")
        entries.append(Entry(b[p:p+32],b[p+32:p+32+n]))
        p += 32+((n+31)&~31)
    return b[:64],entries


def assemble(header, entries):
    data=bytearray(header)
    for e in entries:
        h=bytearray(e.header)
        struct.pack_into(">I",h,4,len(e.data))
        data += h+e.data+bytes(-len(e.data)%32)
    return data


def model_entries(entries):
    # File 10 is the game's planar floor shadow. File 1 is the second body
    # in costumes such as Nana and Popo. Preserve attachments and articles.
    return [i for i,e in enumerate(entries) if e.kind in ((2,0,0),(2,1,0))
            and "3DModels(NW4R)" in resources(e.data)]


def verified_model(data):
    r=resources(data)
    if not r.get("3DModels(NW4R)"): return False
    t=r.get("Textures(NW4R)",{}).get("RexLightRig")
    return t is not None and data[t+u32(data,t+16):][:4] in (b"RXL2",b"RXL3",b"RXL4")


def finalize_groups(data):
    # The MDL0 exporter merges shared white Color0 arrays and renumbers the
    # resources. Resolve our Color1 entries against the serialized dictionary.
    r=resources(data)
    m=next(iter(r["3DModels(NW4R)"].values()))
    t=r["Textures(NW4R)"]["RexLightRig"]
    start=t+u32(data,t+16)
    count=struct.unpack_from(">H",data,start+4)[0]
    colors={name:(i,c) for i,(name,c) in enumerate(dictionary(data,m+u32(data,m+32)).items())}
    result=bytearray(data)
    for i in range(count):
        p=start+40+i*16
        idx,c=colors[f"RXL_{i}"]
        if u32(data,c+24)!=5 or data[c+30:c+32]!=data[p+4:p+6]:
            raise ValueError(f"Invalid baked vertex color array RXL_{i}")
        struct.pack_into(">H",result,p,idx)
    return bytes(result)


def matrix_weights(data, model):
    bones=dictionary(data,model+u32(data,model+20))
    by_id={u32(data,b+16):name for name,b in bones.items()}
    by_bone={u32(data,b+12):name for name,b in bones.items()}
    weights={i:((name,1.0),) for i,name in by_id.items()}
    p=dictionary(data,model+u32(data,model+16)).get("NodeMix")
    while p and data[p]!=1:
        if data[p]==5:
            index,bone=struct.unpack_from(">2H",data,p+1)
            by_id[index]=by_bone.get(bone,f"\0EVP{bone}")
            p+=5
            continue
        if data[p]!=3: raise ValueError("Unknown NodeMix command")
        idx,n=struct.unpack_from(">HB",data,p+1)
        rows=[struct.unpack_from(">Hf",data,p+4+6*j) for j in range(n)]
        weights[idx]=tuple(sorted((by_id[node],weight) for node,weight in rows if weight))
        p+=4+6*n
    return weights


def finalize_nodes(original, cooked):
    # Saving an MDL0 can coalesce duplicate skin envelopes. The receiver and
    # caster records must reference the same posed matrices as the new shapes.
    before=resources(original)
    after=resources(cooked)
    om=next(iter(before["3DModels(NW4R)"].values()))
    m=next(iter(after["3DModels(NW4R)"].values()))
    src=matrix_weights(original,om); dst=matrix_weights(cooked,m)
    if src==dst:return cooked
    exact={w:i for i,w in dst.items()}
    by_bones={}
    for w,i in exact.items():by_bones.setdefault(tuple(n for n,_ in w),[]).append((w,i))
    mapping={}
    def remap(index):
        if index in mapping:return mapping[index]
        weights=src[index]
        if dst.get(index)==weights: return index
        if weights in exact: value=exact[weights]
        else:
            candidates=by_bones.get(tuple(n for n,_ in weights),[])
            if not candidates:raise ValueError(f"Missing skin envelope {weights}")
            err,value=min((max(abs(a[1]-b[1]) for a,b in zip(w,weights)),i) for w,i in candidates)
            if err>.001:raise ValueError(f"Skin envelope changed by {err:g}")
        mapping[index]=value
        return value
    t=after["Textures(NW4R)"]["RexLightRig"];start=t+u32(cooked,t+16)
    groups,verts=struct.unpack_from(">2H",cooked,start+4)
    result=bytearray(cooked)
    def rewrite(p):
        index=struct.unpack_from(">H",cooked,p)[0]
        struct.pack_into(">H",result,p,remap(index))
    for j in range(groups):
        p=start+40+16*j
        count=struct.unpack_from(">H",cooked,p+4)[0]; off=start+u32(cooked,p+8)
        for i in range(count):rewrite(off+i*16)
    off=start+u32(cooked,start+12)
    for i in range(verts):rewrite(off+i*8)
    return bytes(result)
def paired_costume(key):
    # Loading Bowser also loads his Giga Bowser costume into the same fighter heap.
    return key.split("/", 1)[0] in {"koopa", "gkoopa"}


def geometry_folder(work, key, data):
    prefix = "paired-" if paired_costume(key) else ""
    return work/"geometry"/(prefix + sha256(data).hexdigest())


def prepare_geometry(helper, jobs, workers):
    def process(folder):
        if (folder/"lit.brres").is_file(): return
        run(helper,"global-extract",folder/"source.brres",folder)
        bake_global(folder, paired=folder.name.startswith("paired-"))
        run(helper,"global-build",folder/"source.brres",folder)
        out=folder/"lit.brres"; data=out.read_bytes()
        if not verified_model(data): raise ValueError("Missing cooked geometry")
        out.write_bytes(finalize_nodes((folder/"source.brres").read_bytes(),data))
    failures={}
    with ThreadPoolExecutor(workers) as pool:
        futures={pool.submit(process,f):f for f in jobs}
        for i,task in enumerate(as_completed(futures),1):
            folder=futures[task]
            try: task.result()
            except Exception as e:
                failures[folder.name]=str(e)
                (folder/"error.txt").write_text(str(e),encoding="utf8")
            if i%100==0: print(f"Prepared {i:,} of {len(jobs):,} model resources",flush=True)
    return failures


def geometry_catalog(raw, work):
    models=work/"geometry"; models.mkdir(exist_ok=True)
    jobs=set()
    for path in raw.glob("*/*.pac"):
        _,entries=archive(path.read_bytes())
        for idx in model_entries(entries):
            data=entries[idx].data
            if verified_model(data): continue
            f=geometry_folder(work,path.relative_to(raw).as_posix(),data)
            if f not in jobs:
                f.mkdir(exist_ok=True)
                if not (f/"source.brres").exists(): (f/"source.brres").write_bytes(data)
                jobs.add(f)
    return sorted(jobs)


def normal_names(data):
    names=set()
    for m in resources(data).get("3DModels(NW4R)",{}).values():
        tex=u32(data,m+52)
        if tex: names.update(t[4:] for t in dictionary(data,m+tex) if t.startswith("RXN_"))
    return names


def map_dir(key, root):
    fighter,filename=key.split("/")
    slot=Path(filename).stem[3+len(fighter):]
    return root/ALIASES.get(fighter,fighter)/(slot.replace("dark","Dark"))


def map_file(folder, name):
    return folder/(quote(name,safe=" -_.()")+".png")


def texture_targets(entries, names):
    available = [(i,resources(e.data).get("Textures(NW4R)",{})) for i,e in enumerate(entries)
                 if e.kind[2]==0 and e.kind[0] in (2,3) and e.data[:4]==b"bres"]
    available.sort(key=lambda x: entries[x[0]].kind[0]!=3)
    targets={}
    for name in names:
        # Keep the normal in the archive the game actually binds for this texture.
        matches=[i for i,tex in available if "RXN_"+name in tex]
        if not matches: matches=[i for i,tex in available if name in tex]
        if not matches: matches=[available[0][0]]
        for i in matches: targets.setdefault(i,[]).append(name)
    return targets


def prepare_costume(raw, key, helper, work, normals, output, seed=False, store_plain=False):
    header,entries=archive(raw)
    indices=model_entries(entries)
    if not indices:
        # Some special PACs contain moveset data or redirect to a body in another archive.
        return False
    names=set()
    for i in indices:
        data=entries[i].data
        if not verified_model(data):
            folder=geometry_folder(work,key,data)
            data=(folder/"lit.brres").read_bytes()
            entries[i].data=data
        names.update(normal_names(data))
    edits=map_dir(key,normals)
    if seed: edits.mkdir(parents=True,exist_ok=True)
    valid={map_file(edits,n).name.casefold() for n in names}
    unknown=[p.name for p in edits.glob("*.png") if p.name.casefold() not in valid]
    if unknown: raise ValueError(f"Unknown normal map in {edits}: {unknown}")
    with TemporaryDirectory(dir=work) as tmp:
        tmp=Path(tmp)
        for i,refs in texture_targets(entries,names).items():
            data=entries[i].data
            refs=sorted(refs)
            if seed:
                refs=[name for name in refs if not map_file(edits,name).exists()]
                if not refs:continue
            req=tmp/"maps.tsv"
            req.write_text("".join(f"{n}\t{map_file(edits,n).resolve()}\n" for n in refs),encoding="utf-8")
            src=tmp/"source.brres"; src.write_bytes(data)
            if seed: run(helper,"global-seed",src,req)
            else:
                dest=tmp/"lit.brres"
                run(helper,"global-textures",src,req,dest,32 if paired_costume(key) else 64)
                entries[i].data=dest.read_bytes()
                textures=resources(entries[i].data)["Textures(NW4R)"]
                for n in refs:
                    t=textures["RXN_"+n]
                    if u32(entries[i].data,t+32)!=4: raise ValueError("Expected GX RGB565 for "+n)
        if seed: return True
        for i in indices: entries[i].data=finalize_groups(entries[i].data)
        dest=Path(output); dest.parent.mkdir(parents=True,exist_ok=True)
        record=assemble(header,entries)
        if store_plain or paired_costume(key):
            # A compressed PAC needs both input and output allocations on Wii.
            # Paired forms leave enough contiguous room for their motion archive
            # when the game can load the ARC directly.
            dest.write_bytes(record)
        else:
            plain=tmp/"body.arc"; plain.write_bytes(record)
            run(helper,"global-pack",plain,dest)
        return True


def digest(path):
    with path.open("rb") as stream: return sha256(stream.read()).hexdigest()


def art_digest(key, normals):
    h=sha256()
    for png in sorted(map_dir(key,normals).glob("*.png")):
        h.update(png.name.casefold().encode("utf8")+b"\0"+bytes.fromhex(digest(png)))
    return h.hexdigest()


def stock_sources(cache, existing, disc, dolphin):
    text=subprocess.check_output([dolphin,"extract","-i",disc,"-p","DATA","-s","fighter","-l"]).decode("utf8")
    missing={}
    for line in text.splitlines():
        p=Path(line)
        if len(p.parts)!=3 or p.suffix.lower()!=".pac" or p.parts[0].lower()!="fighter": continue
        prefix="fit"+p.parent.name.lower()
        if not p.stem.lower().startswith(prefix) or not SLOT.fullmatch(p.stem[len(prefix):]):continue
        key="/".join(p.parts[1:]).casefold()
        if key not in existing: missing[key]=p
    if not missing: return {}
    # Keep extracted PACs tied to the disc revision that supplied them.
    with disc.open("rb") as stream:
        disc_id = stream.read(8).hex()
    target=cache/"disc"/disc_id
    # Publish a fighter directory only when DolphinTool has finished extracting it.
    for folder in sorted({p.parent for p in missing.values() if not (target/p).is_file()}):
        with TemporaryDirectory(dir=cache) as tmp:
            run(dolphin,"extract","-q","-i",disc,"-p","DATA","-s",folder.as_posix(),"-o",tmp)
            for p in missing.values():
                if p.parent == folder:
                    (target/folder).mkdir(parents=True,exist_ok=True)
                    os.replace(Path(tmp)/"DATA/files"/p,target/p)
    return {k:target/p for k,p in missing.items()}


def install(files, backup):
    """Install a verified batch or put the previous batch back on failure."""
    changed=[]
    try:
        for i,(source,dest) in enumerate(files):
            dest.parent.mkdir(parents=True,exist_ok=True)
            saved=backup/str(i) if dest.exists() else None
            if saved is not None: shutil.copy2(dest,saved)
            if source is None: dest.unlink()
            else: os.replace(source,dest)
            changed.append((dest,saved))
    except BaseException:
        for dest,saved in reversed(changed):
            if saved is not None: os.replace(saved,dest)
            else: dest.unlink()
        raise


def builder_signature():
    files=("Model.cs","Global.cs","Bake.py","GlobalBake.py","MakeSkin.py","Roster.py")
    return sha256(b"".join((HERE/name).read_bytes() for name in files)).hexdigest()


def build_roster(release, enhanced, cache, normals, disc, dolphin, seed_fighter=None, workers=6):
    pf=release/"rex_/pf/Fighter"
    cache.mkdir(parents=True,exist_ok=True)
    manifest=cache/"optional.json"
    with (cache/"build.lock").open("a+b") as lock:
        lock.seek(0)
        try: msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
        except OSError as e: raise RuntimeError("Another fighter lighting build is running") from e
        found=bodies(pf)
        found=stock_sources(cache,found,disc,dolphin)|found
        stored=json.loads(manifest.read_bytes()) if manifest.exists() else {}
        previous=stored.get("files",{})
        signature=builder_signature()
        if seed_fighter:
            allowed={n.casefold() for n in seed_fighter}
            found={k:p for k,p in found.items() if k.split("/")[0] in allowed or
                   map_dir(k,normals).parent.name.casefold() in allowed}
            if not found: raise ValueError("No costumes matched the requested fighter")
        outputs=bodies(enhanced)
        current={k:[digest(p),art_digest(k,normals),digest(outputs[k]) if k in outputs else None]
                 for k,p in found.items()}
        todo={k:p for k,p in found.items() if seed_fighter or signature!=stored.get("builder")
              or current[k]!=previous.get(k)}
        stale=[outputs[k] for k in previous.keys()-found.keys() if k in outputs
               and digest(outputs[k])==previous[k][2]]
        if not todo and not stale:
            print(f"Optional fighter lighting is current for {len(outputs):,} costumes.",flush=True)
            return
        with TemporaryDirectory(prefix="build-",dir=cache) as temp:
            work=Path(temp)
            helper=compile_model(work,release)
            raw=work/"raw"
            batch=work/"inputs.tsv"
            inputs=dict(todo)
            for k,p in todo.items():
                prior=previous.get(k)
                if (prior and prior[0]==current[k][0] and prior[2]==current[k][2]
                        and k in outputs and signature==stored.get("builder")):
                    inputs[k]=outputs[k]
            batch.write_text("".join(f"{p.resolve()}\t{raw/k}\n" for k,p in inputs.items()),encoding="utf8")
            if inputs: run(helper,"global-unpack",batch)
            jobs=geometry_catalog(raw,work)
            failures=prepare_geometry(helper,jobs,workers)
            if failures: raise ValueError(f"Could not prepare {len(failures)} models: {next(iter(failures.values()))}")
            def cook(key):
                data=(raw/key).read_bytes()
                with todo[key].open("rb") as stream:
                    store_plain=stream.read(4)==b"ARC\0"
                return prepare_costume(data,key,helper,work,normals,work/"out"/key,bool(seed_fighter),store_plain)
            with ThreadPoolExecutor(workers) as pool:
                futures={pool.submit(cook,k):k for k in todo}
                ready=[]
                for index,task in enumerate(as_completed(futures),1):
                    k=futures[task]
                    try: changed=task.result()
                    except Exception as ex: raise RuntimeError(f"{k}: {ex}") from ex
                    if changed: ready.append(k)
                    if index%250==0:print(f"Built {index:,} of {len(todo):,} costumes",flush=True)
            if seed_fighter:
                print(f"Editable normal maps prepared for {len(ready)} costumes.",flush=True)
                return
            files=[(None,p) for p in stale]
            for k in todo.keys()-set(ready):
                if k in outputs: files.append((None,outputs[k]))
                current[k][2]=None
            for k in ready:
                src=todo[k]; result=work/"out"/k
                dest=enhanced/src.parent.name/src.name
                if [digest(src),art_digest(k,normals)]!=current[k][:2]:
                    raise RuntimeError(f"Source or normal map changed during build: {k}")
                value=digest(result)
                if value!=current[k][2]:files.append((result,dest))
                current[k][2]=value
            record=work/"manifest.json"
            record.write_text(json.dumps({"builder":signature,"files":current},separators=(",",":")),encoding="utf8")
            backup=work/"rollback"; backup.mkdir()
            install(files+[(record,manifest)],backup)
            print(f"Built lighting for {len(ready):,} costumes.",flush=True)
