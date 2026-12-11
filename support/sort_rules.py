"""Validated declarative rules for Super Sort. No arbitrary scripts or templates."""
from dataclasses import dataclass, replace
from datetime import date, datetime
from fnmatch import fnmatchcase
import json
import math
import os
from pathlib import Path
import stat
import tempfile

import super_transfer as transfer

KINDS=("extension","filename","size_at_least","size_under","modified_before","modified_on_or_after","all")
KIND_LABELS=("File extension(s)","Filename pattern","Size at least (MB)","Size under (MB)",
             "Modified before (YYYY-MM-DD)","Modified on or after (YYYY-MM-DD)","All files")
EXCLUDED=("AppData","Windows","Program Files*","ProgramData","$RECYCLE.BIN","System Volume Information")
DEFAULT_RULES=(
    ("Documents","pdf,doc,docx,docm,odt,rtf,txt,wps,wpd,pages,md,xps,epub"),
    ("Spreadsheets","xls,xlsx,xlsm,xlsb,ods,csv,tsv,numbers"),
    ("Presentations","ppt,pptx,pptm,pps,ppsx,odp,key"),
    ("Pictures","jpg,jpeg,png,gif,bmp,tif,tiff,webp,heic,heif,raw,cr2,cr3,nef,arw,dng,svg,ico,psd"),
    ("Videos","mp4,mov,m4v,avi,mkv,wmv,mpeg,mpg,mts,m2ts,webm,3gp,flv"),
    ("Audio","mp3,wav,flac,m4a,aac,ogg,opus,wma,aiff,alac"),
    ("Archives","zip,rar,7z,tar,gz,bz2,xz,tgz"),
    ("Email","pst,ost,eml,msg,mbox"),
)


@dataclass(frozen=True)
class Rule:
    kind: str
    value: str
    folder: str


@dataclass(frozen=True)
class Profile:
    name: str
    rules: tuple
    exclude_system: bool=True
    extension_folders: bool=False


DEFAULT=Profile("Recovery categories",tuple(Rule("extension",value,folder) for folder,value in DEFAULT_RULES))

# Declarative, offline library. The default recovery profile remains unchanged.
EXTRA_LIBRARY=(
    ("RAW photography","cr2,cr3,nef,arw,dng,orf,rw2,raf"),
    ("Disk images","iso,img,vhd,vhdx,vmdk,qcow2"),
    ("3D models","stl,obj,step,stp,3mf,fbx"),
    ("Source code","py,js,ts,html,css,c,cpp,h,rs,go,java,sh"),
    ("CAD drawings","dwg,dxf,dwt"),
    ("Fonts","ttf,otf,woff,woff2"),
    ("Databases","db,sqlite,sqlite3,mdb,accdb"),
)
RULE_LIBRARY=(*DEFAULT.rules,
              *(Rule("extension",value,folder) for folder,value in EXTRA_LIBRARY),
              Rule("all","","Unsorted"))


def import_rules(existing,selected):
    """Append unique library rules before any existing catch-all."""
    result=list(existing)
    for rule in selected:
        if rule in result:
            continue
        if len(result)>=100:
            raise ValueError("A profile supports up to 100 rules.")
        if rule.kind=="all":
            if any(r.kind=="all" for r in result):
                continue
            result.append(rule)
        else:
            index=next((i for i,r in enumerate(result) if r.kind=="all"),len(result))
            result.insert(index,rule)
    return result


def rule_warnings(items):
    warnings=[]
    if any(r.kind=="all" for r in items[:-1]):
        warnings.append("An All files rule shadows every rule below it.")
    seen=set()
    for r in items:
        if r.kind=="extension":
            extensions=set(r.value.split(","))
            if extensions & seen:
                warnings.append("Overlapping extension rules: first match wins.")
                break
            seen.update(extensions)
    return warnings



def clean_rule(kind,value,folder):
    if kind not in KINDS or not isinstance(value,str) or not isinstance(folder,str):
        raise ValueError("Invalid rule.")
    value=value.strip()
    folder=folder.strip()
    if len(value)>2048 or len(folder)>512 or "\0" in value or "\\" in folder:
        raise ValueError("Invalid rule value or destination folder.")
    if any(ord(c)<32 for c in folder):
        raise ValueError("Folder names cannot contain control characters.")
    parts=transfer.validate_relative(tuple(folder.split("/")))
    if any(len(os.fsencode(part))>255 for part in parts):
        raise ValueError("Destination folder component is too long.")
    if kind=="extension":
        ext=[x.strip().lstrip(".").casefold() for x in value.split(",")]
        if not ext or any(not x or "/" in x or "\\" in x or any(c.isspace() for c in x) for x in ext):
            raise ValueError("Enter comma-separated extensions, e.g. jpg,png,pdf.")
        value=",".join(ext)
    elif kind=="filename":
        if not value or "/" in value or "\\" in value:
            raise ValueError("Enter a filename glob such as invoice*.pdf.")
    elif kind.startswith("size_"):
        try:
            amount=float(value)
        except ValueError:
            raise ValueError("Enter a size in decimal MB.") from None
        if not math.isfinite(amount) or amount<0 or amount>1e12:
            raise ValueError("Size must be a finite non-negative number.")
    elif kind.startswith("modified_"):
        if len(value)!=10 or date.fromisoformat(value).isoformat()!=value:
            raise ValueError("Use YYYY-MM-DD.")
    else:
        value=""
    return Rule(kind,value,"/".join(parts))


def clean_profile(name,rules,exclude_system=True,extension_folders=False):
    if not isinstance(name,str):
        raise ValueError("Profile name must be text.")
    name=name.strip()
    if not name or len(name)>80 or any(ord(c)<32 for c in name):
        raise ValueError("Choose a profile name of 1–80 characters.")
    if not rules or len(rules)>100:
        raise ValueError("A profile needs between 1 and 100 rules.")
    if type(exclude_system) is not bool:
        raise ValueError("Invalid system-folder exclusion setting.")
    if type(extension_folders) is not bool:
        raise ValueError("Invalid extension folder setting.")
    return Profile(name,tuple(clean_rule(r.kind,r.value,r.folder) for r in rules),exclude_system,extension_folders)


def profile_dict(profile):
    return {"name":profile.name,"exclude_system":profile.exclude_system,"extension_folders":profile.extension_folders,
            "rules":[{"kind":r.kind,"value":r.value,"folder":r.folder} for r in profile.rules]}


def parse_profile(data):
    if not isinstance(data,dict) or not isinstance(data.get("rules"),list):
        raise ValueError("Invalid profile format.")
    rules=[]
    for row in data["rules"]:
        if not isinstance(row,dict) or not all(k in row for k in ("kind","value","folder")):
            raise ValueError("Invalid rule record.")
        rules.append(clean_rule(row["kind"],row["value"],row["folder"]))
    return clean_profile(data.get("name"),rules,data.get("exclude_system",True),data.get("extension_folders",False))


def config_file():
    base=Path(os.environ.get("XDG_CONFIG_HOME") or Path.home()/".config")
    return base/"linux-workshop-toolkit"/"super-sort-profiles.json"


def read_json(path):
    path=Path(path)
    fd=os.open(path,transfer.FILE_FLAGS)
    with os.fdopen(fd,"rb") as handle:
        if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
            raise ValueError("Choose a regular JSON file.")
        raw=handle.read(1024*1024+1)
    if len(raw)>1024*1024:
        raise ValueError("Profile file exceeds 1 MB.")
    return json.loads(raw)


def load_profiles(path=None):
    path=config_file() if path is None else Path(path)
    if not path.exists():
        return []
    data=read_json(path)
    if not isinstance(data,list) or len(data)>100:
        raise ValueError("Invalid profile collection.")
    profiles=[parse_profile(p) for p in data]
    names=[p.name.casefold() for p in profiles]
    if len(set(names))!=len(names) or DEFAULT.name.casefold() in names:
        raise ValueError("Duplicate or reserved profile name.")
    return profiles


def save_profiles(profiles,path=None):
    path=config_file() if path is None else Path(path)
    data=[profile_dict(p) for p in profiles]
    if len(data)>100:
        raise ValueError("Maximum of 100 custom profiles.")
    names=[p.name.casefold() for p in profiles]
    if len(set(names))!=len(names) or DEFAULT.name.casefold() in names:
        raise ValueError("Profile names must be unique; the built-in profile is reserved.")
    for p in data:
        parse_profile(p)
    path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError("Profile storage must be a regular file.")
    fd,temp=tempfile.mkstemp(prefix=".super-sort-",dir=path.parent)
    try:
        with os.fdopen(fd,"w",encoding="utf-8") as out:
            json.dump(data,out,ensure_ascii=True,indent=2)
        os.replace(temp,path)
    finally:
        Path(temp).unlink(missing_ok=True)


def matches(rule,item):
    name=item.source.name.casefold()
    if rule.kind=="all":
        return True
    if rule.kind=="extension":
        return any(name.endswith("."+suffix) for suffix in rule.value.split(","))
    if rule.kind=="filename":
        return fnmatchcase(name,rule.value.casefold())
    if rule.kind=="size_at_least":
        return item.size>=float(rule.value)*1e6
    if rule.kind=="size_under":
        return item.size<float(rule.value)*1e6
    actual=datetime.fromtimestamp(item.mtime_ns/1e9).date()
    threshold=date.fromisoformat(rule.value)
    return actual<threshold if rule.kind=="modified_before" else actual>=threshold


def sort_plan(profile,recursive,sources,destination,checkpoint=lambda:None,on_scan=lambda n,b:None,move=False):
    profile=clean_profile(profile.name,profile.rules,profile.exclude_system,profile.extension_folders)
    exclude=lambda name:profile.exclude_system and any(fnmatchcase(name.casefold(),p.casefold()) for p in EXCLUDED)
    plan=transfer.build_plan(sources,destination,checkpoint,on_scan,move=move,
                             recursive=recursive,exclude_dir=exclude)
    chosen=[]
    dirs=set()
    unmatched=0
    for item in sorted(plan.files,key=lambda i:os.fsencode(str(i.source))):
        checkpoint()
        rule=next((r for r in profile.rules if matches(r,item)),None)
        if rule is None:
            unmatched+=1
            continue
        folder=rule.folder.split("/")
        if profile.extension_folders:
            # Use the longest matched extension for extension rules; otherwise
            # use the final suffix. Unsafe/empty suffixes use a fixed bucket.
            suffixes=(rule.value.split(",") if rule.kind=="extension" else
                      [item.source.suffix.lstrip(".")])
            suffix=next((s for s in sorted(suffixes,key=len,reverse=True)
                         if s and item.source.name.casefold().endswith("."+s.casefold())), "")
            suffix=suffix.upper()
            if (not suffix or len(os.fsencode(suffix))>255 or suffix in (".","..")
                    or any(ord(c)<32 or c in '/\\:*?"<>|' for c in suffix)):
                suffix="NO_EXTENSION"
            folder.append(suffix)
        parts=transfer.validate_relative((*folder,item.source.name))
        chosen.append(replace(item,parts=parts))
        for i in range(1,len(parts)):
            dirs.add(parts[:i])
    # Sort only matched files; do not remove or mirror the source folders.
    plan.files=chosen
    plan.dirs=sorted(dirs,key=lambda p:(len(p),p))
    plan.total=sum(item.size for item in chosen)
    plan.unmatched=unmatched
    plan.source_folders=[]
    return plan


def preview_signature(plan):
    return (tuple((str(i.source),i.parts,i.expected,i.parent_identity) for i in plan.files),
            tuple(plan.dirs),frozenset(plan.source_dirs),tuple(sorted(plan.excluded)),plan.unmatched)


def checked_planner(profile,recursive,preview,dest_identity):
    expected=preview_signature(preview)
    def planner(sources,destination,checkpoint,on_scan,move=False):
        if transfer.identity(Path(destination).stat())!=dest_identity:
            raise ValueError("Destination changed since preview. Generate a new preview.")
        fresh=sort_plan(profile,recursive,sources,destination,checkpoint,on_scan,move)
        if preview_signature(fresh)!=expected:
            raise ValueError("Source files or sorting plan changed since preview. Generate a new preview.")
        return fresh
    return planner
